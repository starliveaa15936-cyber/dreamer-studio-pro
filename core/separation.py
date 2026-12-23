"""Vocal separation in its own process, so it can be cancelled and works in the packaged app.

The parent starts `app.py --separate` (or the packaged program itself) and reads its
progress from a small status file: a windowed program has no usable standard output.
"""

import atexit
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

STATUS = "status.json"
STALLED_SECONDS = 15 * 60  # Without any progress. A long song may take as long as it needs.
_running = set()


def _command():
    if getattr(sys, "frozen", False):
        return [sys.executable]
    return [sys.executable, str(Path(__file__).resolve().parents[1] / "app.py")]


def _kill(process):
    try:
        process.kill()
        process.wait(10)
    except (OSError, subprocess.TimeoutExpired):
        pass


@atexit.register
def _stop_all():
    for process in list(_running):
        _kill(process)


def separate(audio_path, vocals_path, rest_path, model="htdemucs", cancel_event=None, progress=None):
    """Write both stems. progress(percent). Raises InterruptedError when cancelled."""
    with tempfile.TemporaryDirectory(prefix="dreamer_separate_", ignore_cleanup_errors=True) as folder:
        status, seen, changed = Path(folder, STATUS), {}, time.monotonic()
        process = subprocess.Popen(
            [*_command(), "--separate", audio_path, vocals_path, rest_path, model, folder],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            env=dict(os.environ, PYTHONUTF8="1"), creationflags=0x08000000 if os.name == "nt" else 0)
        _running.add(process)
        try:
            while True:
                try:
                    process.wait(0.25)
                except subprocess.TimeoutExpired:
                    pass
                if cancel_event is not None and cancel_event.is_set():
                    raise InterruptedError("已取消人聲分離")
                try:
                    now = json.loads(status.read_text("utf-8"))
                except (OSError, ValueError):
                    now = seen
                if now != seen:
                    seen, changed = now, time.monotonic()
                    if progress and "percent" in now:
                        progress(now["percent"])
                if process.returncode is not None:
                    break
                if time.monotonic() - changed > STALLED_SECONDS:
                    raise RuntimeError("人聲分離超過 15 分鐘沒有進展，已停止")
            if process.returncode or not (os.path.isfile(vocals_path) and os.path.isfile(rest_path)):
                raise RuntimeError(f"人聲分離失敗：{seen.get('error') or f'程序結束代碼 {process.returncode}'}")
        finally:
            _kill(process)
            _running.discard(process)


def _report(folder, **values):
    part = Path(folder, STATUS + ".part")
    part.write_text(json.dumps(values), "utf-8")
    for _ in range(20):
        try:
            os.replace(part, Path(folder, STATUS))
            return
        except PermissionError:  # The parent is reading it.
            time.sleep(0.02)


def main(arguments):
    """The separate process."""
    audio, vocals_path, rest_path, name, folder = arguments
    try:
        _separate(audio, vocals_path, rest_path, name, lambda percent: _report(folder, percent=percent))
        return 0
    except BaseException as exc:  # noqa: BLE001 - the parent shows it
        _report(folder, error=f"{type(exc).__name__}: {exc}"[:600])
        return 1


def _separate(audio, vocals_path, rest_path, name, report):
    from lyrics_aligner import _set_hf_offline_mode, is_demucs_model_cached

    _set_hf_offline_mode(is_demucs_model_cached())  # Before demucs reads the setting.
    import torch
    from demucs.apply import apply_model
    from demucs.pretrained import get_model

    from core.audio_io import load_audio_stereo_ffmpeg
    from core.audio_mixer import write_wav_pcm16

    report(0)
    model = get_model(name).eval()
    # The packaged FFmpeg decodes, so neither ffprobe nor torchcodec has to be installed.
    sound, _ = load_audio_stereo_ffmpeg(audio, sr=model.samplerate)
    if not len(sound):
        raise ValueError("音檔沒有聲音內容")
    mix = torch.from_numpy(sound.T)
    middle, spread = mix.mean(), mix.mean(0).std() + 1e-8
    total = mix.shape[1]

    def done(state):
        if state.get("state") == "end":
            report(min(99, round(100 * state.get("segment_offset", 0) / total)))

    options = dict(shifts=1, split=True, overlap=0.25, callback=done)
    data = ((mix - middle) / spread)[None]
    device = "cuda" if torch.cuda.is_available() else "cpu"
    try:
        found = apply_model(model, data, device=device, **options)
    except RuntimeError:
        if device == "cpu":
            raise
        found = apply_model(model, data, device="cpu", **options)
    found = found[0] * spread + middle
    index = model.sources.index("vocals")
    vocals = found[index]
    rest = found.sum(0) - vocals
    for stem, path in ((vocals, vocals_path), (rest, rest_path)):
        stem = stem / max(1.0, 1.01 * float(stem.abs().max()))  # Never clip.
        part = path + ".part.wav"
        write_wav_pcm16(stem.T.numpy(), model.samplerate, part)
        os.replace(part, path)
    report(100)
