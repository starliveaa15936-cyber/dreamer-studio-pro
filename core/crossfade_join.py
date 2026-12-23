"""Join many videos with crossfades, encoding every picture exactly once.

Each clip is cut into a body and the parts it shares with its neighbours. All parts are made
straight from the source files and joined without re-encoding. The sound is mixed as PCM and
encoded once. Positions come from the whole timeline, so rounding never adds up.
"""

import os
import subprocess
import threading
from fractions import Fraction

import numpy as np

from core.bt709 import TAG_BT709, TO_BT709
from core.logging_utils import get_logger

logger = get_logger("crossfade_join")

RATE = 48000
BLOCK = RATE * 4


def exact_rate(fps):
    """29.97 means 30000/1001."""
    for base in (24, 30, 48, 60):
        if abs(fps - base / 1.001) < 0.006:
            return Fraction(base * 1000, 1001)
    return Fraction(fps).limit_denominator(1000)


def timeline(starts, lengths, unit):
    """[(first, last, shared with the previous one)] for each clip, in frames or samples."""
    rows = []
    for start, length in zip(starts, lengths):
        a, b = round(start * unit), round((start + length) * unit)
        rows.append((a, max(a + 1, b), max(0, rows[-1][1] - a) if rows else 0))
    return rows


class Joiner:
    def __init__(self, clips, order, starts, size, fps, folder, use_gpu, loudnorm, cancel_event, report):
        self.clips, self.order, self.folder = clips, order, folder
        self.size, self.rate = size, exact_rate(fps)
        self.use_gpu, self.loudnorm = use_gpu, loudnorm
        self.cancel_event, self.report = cancel_event, report
        lengths = [max(0.2, float(clips[i].get("duration") or 0)) for i in order]
        self.frames = timeline(starts, lengths, self.rate)
        self.samples = timeline(starts, lengths, RATE)

    # -- picture ---------------------------------------------------------------------------
    def parts(self):
        """Every part in order: (clip, first frame, count) or (clip, first, next clip, count)."""
        rows, out = self.frames, []
        for n, (a, b, shared) in enumerate(rows):
            if shared:
                previous = rows[n - 1]
                out.append((self.order[n - 1], previous[1] - previous[0] - shared, self.order[n], shared))
            after = rows[n + 1][2] if n + 1 < len(rows) else 0
            if b - a - shared - after > 0:
                out.append((self.order[n], shared, b - a - shared - after))
        return out

    def source(self, label, first, count):
        """A filter that yields exactly these frames of one input which was opened at `first` or before."""
        w, h = self.size
        return (f"[{label}:v:0]scale={w}:{h}:force_original_aspect_ratio=decrease,"
                f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:black,setsar=1,fps={self.rate}:start_time=0,{TO_BT709},"
                f"tpad=stop=-1:stop_mode=clone,trim=start_frame={first}:end_frame={first + count},"
                f"setpts=PTS-STARTPTS[v{label}]")

    def make(self, part, path, seek=True):
        from core.compilation import _build_video_encode_args, _run_ffmpeg_cancellable
        from lyrics_aligner import get_ffmpeg_exe

        inputs, chains, count = [], [], part[-1]
        for label, (clip, first) in enumerate([part[:2]] if len(part) == 3 else [part[:2], (part[2], 0)]):
            skip = max(0, first - int(3 * self.rate)) if seek else 0
            if skip:  # A whole number of frames keeps the frame grid of the full clip.
                inputs += ["-ss", f"{float(skip / self.rate):.6f}"]
            inputs += ["-i", self.clips[clip]["path"]]
            chains.append(self.source(label, first - skip, count))
        if len(part) == 4:
            chains.append(f"[v0][v1]xfade=transition=fade:duration={float(count / self.rate):.6f}:offset=0,"
                          f"format=yuv420p,{TAG_BT709}[out]")
        else:
            chains.append("[v0]null[out]")
        code, error = _run_ffmpeg_cancellable(
            [get_ffmpeg_exe(), "-y", "-hide_banner", "-loglevel", "error", *inputs,
             "-filter_complex", ";".join(chains), "-map", "[out]", "-frames:v", str(count), "-an",
             *_build_video_encode_args(self.use_gpu), "-pix_fmt", "yuv420p", "-video_track_timescale", "90000", path],
            cancel_event=self.cancel_event, timeout_sec=24 * 3600)
        found = _frame_count(path) if code == 0 else 0
        if found != count:
            if seek:  # The picture may end long before the sound does: read from the beginning.
                return self.make(part, path, seek=False)
            raise RuntimeError(f"合輯片段輸出失敗（{found}/{count} 格）：{error.strip()[-400:]}")

    def pictures(self):
        """Encode every different part once, all with the same encoder."""
        parts = self.parts()
        total = sum(part[-1] for part in dict.fromkeys(parts))
        while True:
            made, done = {}, 0
            try:
                for part in parts:
                    if part in made:
                        continue
                    self.report(done / total, self.clips[part[0]]["title"] if len(part) == 3 else "轉場")
                    path = os.path.join(self.folder, f"part_{len(made):04d}.mp4")
                    self.make(part, path)
                    made[part] = path
                    done += part[-1]
                return [made[part] for part in parts]
            except RuntimeError:
                if not self.use_gpu:
                    raise
                # Parts from different encoders cannot be joined without re-encoding.
                logger.warning("NVENC 合輯編碼失敗，全部改用 libx264 重做", exc_info=True)
                self.use_gpu = False

    # -- sound -----------------------------------------------------------------------------
    def sounds(self):
        """The decoded sound of every clip used, as files of 16-bit stereo samples."""
        from core.compilation import _run_ffmpeg_cancellable
        from lyrics_aligner import get_ffmpeg_exe

        out = {}
        for i in dict.fromkeys(self.order):
            if not self.clips[i].get("has_audio"):
                out[i] = None
                continue
            path = os.path.join(self.folder, f"sound_{i:04d}.pcm")
            chain = ("loudnorm=I=-14:TP=-1.5:LRA=11," if self.loudnorm else "") + (
                f"aresample={RATE}:async=1:first_pts=0,aformat=sample_fmts=s16:channel_layouts=stereo")
            code, error = _run_ffmpeg_cancellable(
                [get_ffmpeg_exe(), "-y", "-hide_banner", "-loglevel", "error", "-i", self.clips[i]["path"],
                 "-map", "0:a:0", "-af", chain, "-f", "s16le", path], cancel_event=self.cancel_event)
            if code or not os.path.isfile(path):
                raise RuntimeError(f"合輯音訊解碼失敗（{self.clips[i]['title']}）：{error.strip()[-400:]}")
            out[i] = path
        return out

    def mixed(self, sounds):
        """The finished sound in blocks. Linear fades, which add up to one."""
        def read(clip, first, count):
            block = np.zeros((count, 2), np.int16)
            if sounds[clip] is not None:
                found = np.fromfile(sounds[clip], "<i2", count * 2, offset=first * 4).reshape(-1, 2)
                block[:len(found)] = found
            return block

        rows = self.samples
        for n, (a, b, shared) in enumerate(rows):
            if shared:
                previous = rows[n - 1]
                before = read(self.order[n - 1], previous[1] - previous[0] - shared, shared)
                rise = (np.arange(shared, dtype=np.float32)[:, None] + 0.5) / shared
                yield np.rint(before * (1 - rise) + read(self.order[n], 0, shared) * rise).astype("<i2")
            at, end = shared, b - a - (rows[n + 1][2] if n + 1 < len(rows) else 0)
            while at < end:
                count = min(BLOCK, end - at)
                yield read(self.order[n], at, count)
                at += count

    def write(self, output):
        """Copy the finished pictures and encode the sound beside them."""
        from core.compilation import _escape_concat_path
        from lyrics_aligner import get_ffmpeg_exe

        paths = self.pictures()
        self.report(1.0, "音訊")
        sounds = self.sounds()
        listing = os.path.join(self.folder, "parts.txt")
        with open(listing, "w", encoding="utf-8") as f:
            f.writelines(f"file '{_escape_concat_path(path)}'\n" for path in paths)
        process = subprocess.Popen(
            [get_ffmpeg_exe(), "-y", "-hide_banner", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", listing,
             "-f", "s16le", "-ar", str(RATE), "-ac", "2", "-i", "pipe:0", "-map", "0:v:0", "-map", "1:a:0",
             "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", output],
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
            creationflags=0x08000000 if os.name == "nt" else 0)
        errors = []
        reader = threading.Thread(target=lambda: errors.append(process.stderr.read()), daemon=True)
        reader.start()
        finished = threading.Event()

        def watch():  # A blocked pipe must not delay the cancel button.
            while not finished.wait(0.2):
                if self.cancel_event is not None and self.cancel_event.is_set():
                    process.kill()
                    return

        threading.Thread(target=watch, daemon=True).start()
        try:
            try:
                for block in self.mixed(sounds):
                    process.stdin.write(block.tobytes())
                process.stdin.close()
            except OSError:
                pass  # FFmpeg ended early; its message follows.
            process.wait()
        finally:
            finished.set()
            if process.poll() is None:
                process.kill()
                process.wait()
            reader.join(5)
            process.stderr.close()
        if self.cancel_event is not None and self.cancel_event.is_set():
            raise InterruptedError("使用者已取消合輯合成")
        if process.returncode:
            raise RuntimeError(f"合輯封裝失敗：{b''.join(errors).decode('utf-8', 'replace').strip()[-400:]}")


def _frame_count(path):
    import av

    try:
        with av.open(path) as file:
            return file.streams.video[0].frames
    except (av.error.FFmpegError, IndexError, OSError):
        return 0
