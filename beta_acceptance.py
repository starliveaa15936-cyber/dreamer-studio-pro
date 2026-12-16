"""Local release exercise. Supply two images and a fresh output directory."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import wave


def run(first, second, dest):
    import numpy as np
    import imageio_ffmpeg as ff
    from PyQt6 import sip
    from PyQt6.QtWidgets import QApplication
    from PyQt6.QtCore import Qt
    from studio_app import DreamerStudioWindow, STUDIO_QSS, StudioProxyStyle
    from core.projects import export_project_bundle_zip, import_project_bundle_zip
    from core.thumbnail import generate_youtube_thumbnail
    from core.render_engine import render_mv_video
    from cli import build_default_style_cfg, write_srt_file
    from PIL import Image

    out = Path(dest).resolve()
    out.mkdir(parents=True, exist_ok=False)
    a, b = map(os.path.abspath, (first, second))
    for path in (a, b):
        with Image.open(path) as im:
            im.verify()
    audio = str(out / "海岸.wav")
    video = str(out / "motion.mp4")
    title = "雨後的月台"
    rate = 48000
    t = np.arange(rate * 24) / rate
    signal = np.zeros_like(t)
    for i, note in enumerate(
        [57, 64, 69, 71, 72, 67, 64, 60, 53, 60, 65, 69, 55, 62, 67, 71] * 3
    ):
        start = i * rate // 2
        x = t[: min(rate * 2, len(t) - start)]
        f = 440 * 2 ** ((note - 69) / 12)
        signal[start : start + len(x)] += (
            np.sin(2 * np.pi * f * x) * np.exp(-3 * x) * np.minimum(1, x * 80)
        )
    with wave.open(audio, "wb") as file:
        file.setparams((1, 2, rate, 0, "NONE", ""))
        file.writeframes((signal * 9500).astype("<i2").tobytes())
    exe = ff.get_ffmpeg_exe()
    subprocess.run(
        [
            exe,
            "-v",
            "error",
            "-i",
            b,
            "-vf",
            "scale=1920:1080,zoompan=z='1+on/600':x='iw/2-iw/zoom/2':y='ih/2-ih/zoom/2':d=48:s=960x540:fps=24",
            "-pix_fmt",
            "yuv420p",
            video,
        ],
        check=True,
    )
    cues = [
        (4 * i, 4 * i + 3.8, line)
        for i, line in enumerate(
            [
                "雨停在最後一班車",
                "海風穿過空月台",
                "一盞燈沿著岸邊走",
                "照亮玻璃上的海",
                "如果你還記得",
                "就讓浪聲帶我回來",
            ]
        )
    ]
    lrc = "\n".join(f"[00:{start:05.2f}]{line}" for start, _, line in cues)
    app = QApplication.instance() or QApplication([])
    app.setStyle(StudioProxyStyle("Fusion"))
    app.setStyleSheet(STUDIO_QSS)
    win = DreamerStudioWindow(prompt_session=False)
    win.save_last_config = win.save_session_state = lambda: None
    try:
        win.start_new_workspace(confirm=False, persist=False)
        win.ent_audio.setText(audio)
        win.audio_duration = 24
        win.ent_song_title.setText(title)
        win.txt_lyrics.setPlainText(lrc)
        win.media_bin.import_paths([a, b, video, audio])
        shots = [
            dict(
                path=p,
                start_sec=i * 4,
                loop_mode=mode,
                reverse=i == 3,
                mirror_x=i == 4,
                zoom=1.05,
                camera="right" if i % 2 == 0 else "left",
                speed=0.75 if i == 3 else 1.0,
            )
            for i, (p, mode) in enumerate(
                zip(
                    [a, video, b, video, a, video],
                    ["loop", "pingpong", "loop", "loop", "loop", "freeze"],
                )
            )
        ]
        if not win.apply_shots(shots, "Beta"):
            raise RuntimeError("shot decode")
        win.perform_undo()
        assert not win.storyboard_items
        win.perform_redo()
        archive = str(out / "project.zip")
        export_project_bundle_zip(
            {"session": win._build_session_snapshot_dict()}, archive
        )
        doc = import_project_bundle_zip(archive, str(out / "restored"))
        win.load_session_state(doc["session"])
        app.processEvents()
        assert win.txt_lyrics.toPlainText() == lrc and len(win.storyboard_items) == 6
        assert len(win.media_bin.paths) == 4 and all(
            Path(p).is_relative_to(out / "restored") for p in win.media_bin.paths
        )
        shots = [dict(s) for s in win.storyboard_items]
        audio = win.ent_audio.text()
        assert (
            shots[1]["path"] == shots[3]["path"] == shots[5]["path"]
            and shots[3]["reverse"]
        )
        win.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        win.show()
        for width, height in [(1600, 960), (1120, 740), (1366, 768)]:
            win.resize(width, height)
            app.processEvents()
            win.grab()
            win.media_bin.pool.waitForDone()
            app.processEvents()
            assert win.width() == width and win.height() == height
            assert win.grab().save(str(out / f"editor-{width}.png"))
    finally:
        win.close()
        sip.delete(win)
    for name, aspect, start, end, size in [
        ("main", "16:9", 0, 24, (1920, 1080)),
        ("short", "9:16", 6, 14, (1080, 1920)),
    ]:
        print("Rendering", name, flush=True)
        cfg = build_default_style_cfg(
            aspect_ratio=aspect,
            fps=24,
            quality_mode="fast",
            enable_gpu=True,
            enable_subtitles=True,
        )
        cfg.update(storyboard_items=shots, enable_intro_card=False, enable_cd=False)
        movie = str(out / (name + ".mp4"))
        render_mv_video(
            audio,
            shots[0]["path"],
            "",
            title,
            movie,
            cues,
            cfg,
            start_sec=start,
            end_sec=end,
            enable_parallel=False,
        )
        write_srt_file(
            [
                (max(0, s - start), min(e, end) - start, line)
                for s, e, line in cues
                if s < end and e > start
            ],
            str(out / (name + ".srt")),
        )
        generate_youtube_thumbnail(
            a, str(out / (name + ".png")), title, width=size[0], height=size[1]
        )
        meta = json.loads(
            subprocess.check_output(
                ["ffprobe", "-v", "error", "-show_streams", "-of", "json", movie]
            )
        )
        v = next(it for it in meta["streams"] if it["codec_type"] == "video")
        sound = next(it for it in meta["streams"] if it["codec_type"] == "audio")
        print(
            v["width"],
            v["height"],
            v["nb_frames"],
            v["duration"],
            sound["duration"],
            flush=True,
        )
        assert (v["width"], v["height"]) == size and abs(
            int(v["nb_frames"]) - (end - start) * 24
        ) <= 1
        assert abs(float(sound["duration"]) - (end - start)) < 0.1
        subprocess.run(
            [exe, "-v", "error", "-xerror", "-i", movie, "-f", "null", "-"], check=True
        )


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as temp:
        os.environ.update(DREAMER_CONFIG_DIR=temp, DREAMER_LOG_DIR=temp)
        try:
            run(*sys.argv[1:])
        finally:
            from core.logging_utils import reset_logging

            reset_logging()
