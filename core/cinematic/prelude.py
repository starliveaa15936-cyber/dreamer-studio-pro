"""Visual-only prelude. All positions are relative to the original song clock."""

import itertools
import math
import os
import subprocess
import tempfile
import threading
from collections import deque
from pathlib import Path

from .jobs import IMAGES, natural, pick_images


def first_lyric_time(subtitles):
    return min(
        (float(row[0]) for row in (subtitles or []) if str(row[2]).strip()),
        default=None,
    )


def frames_before_lyrics(subtitles, gap=1.0, fps=30, start=0.0, end=None):
    # An excerpt starting inside or after a vocal never gains a new intro.
    first = first_lyric_time(subtitles)
    if first is None or (end is not None and first > float(end)):
        return 0
    seconds = first - float(start or 0) - max(0.0, float(gap))
    return max(0, math.floor(seconds * fps + 1e-7))


def _stage_frames(count, fps):
    if count < 4:
        return 0, 0, count, 0
    length = count / fps
    fade = min(round(0.65 * fps), round(count * 0.05)) if length >= 1 else 0
    # Fully framed lettering is visible from template seconds 11.35 to 14.24.
    hold = min(
        count - 2, max(2, round(max(0.20 * count, min(1.6 * fps, 0.40 * count))))
    )
    pull = min(count - hold - fade - 1, max(1, round(0.21 * count)))
    comic = count - pull - hold - fade
    return comic, pull, hold, fade


def image_limit(count, fps):
    # Keep the renderer and recommendation in sync, including low frame rates.
    comic = _stage_frames(count, fps)[0]
    return min(20, max(2, comic // 3))


def recommended_images(count, fps=30):
    """Suggest a paced image count without changing the user's selection."""
    if count <= 0:
        return 0
    # Duration and number of stills. Interpolate between the suggested ranges.
    anchors = (
        (0, 1),
        (2, 4),
        (4, 6),
        (5, 8),
        (7, 12),
        (8, 12),
        (12, 16),
        (13, 16),
        (18, 20),
    )
    seconds = count / fps
    for (a, low), (b, high) in itertools.pairwise(anchors):
        if seconds <= b:
            n = math.floor(low + (seconds - a) * (high - low) / (b - a) + 0.5)
            return min(n, image_limit(count, fps))
    return 20


def timing(count, fps):
    """Retarget all key poses, reserving readable title frames before fade-out.

    The artist's 15-second clock is independent of song time. Never trim the
    end of that clock to fit a shorter intro. Return one pose per output frame.
    """
    if count < 1:
        return []
    if count < 4:
        return [13.9] * count
    comic, pull, hold, fade = _stage_frames(count, fps)
    return (
        [8.36 * (j + 0.5) / comic for j in range(comic)]
        + [8.36 + 2.99 * (j + 0.5) / pull for j in range(pull)]
        + [11.35 + 2.89 * j / (hold - 1) for j in range(hold)]
        + [14.24 + 0.76 * (j + 1) / fade for j in range(fade)]
    )


def images_for(cfg, audio, visual):
    folder = str(cfg.get("prelude_dir") or "").strip()
    if folder:
        root = Path(folder)
        if not root.is_dir():
            raise ValueError("找不到前奏圖片資料夾，請在「視覺」重新選擇。")
        paths = sorted(
            (
                p
                for p in root.iterdir()
                if p.is_file()
                and p.suffix.lower() in IMAGES
                and not p.name.startswith(".")
            ),
            key=natural,
        )
    else:
        source = Path(audio)
        for name in (source.stem + "_圖片", source.stem, "圖片", "images"):
            d = source.parent / name
            if d.is_dir():
                paths = sorted(
                    (
                        p
                        for p in d.iterdir()
                        if p.is_file()
                        and p.suffix.lower() in IMAGES
                        and not p.name.startswith(".")
                    ),
                    key=natural,
                )
                if paths:
                    return pick_images(paths)
        storyboard = [
            row.get("path")
            for row in cfg.get("storyboard_items", [])
            if isinstance(row, dict)
        ]
        paths = list(
            dict.fromkeys(
                Path(p)
                for p in (storyboard or [visual, *(cfg.get("storyboard_paths") or [])])
                if p and Path(p).suffix.lower() in IMAGES and Path(p).is_file()
            )
        )
    if not paths:
        raise ValueError("沒有可用的前奏圖片，請在「視覺」選擇圖片資料夾。")
    return pick_images(paths)


def prepare(cfg, audio, visual, title, subs, start, end, directory, report, cancel):
    fps = int(cfg.get("fps") or 30)
    n = frames_before_lyrics(subs, cfg.get("prelude_gap", 1.0), fps, start, end)
    if not n:
        report(0, "沒有可用前奏，保留原本 MV")
        return None, 0
    from core.render_engine import get_canvas_size

    from .opener import opener

    source = cfg.get("prelude_source") or audio
    paths = images_for(cfg, source, visual)
    path = Path(directory) / "prelude.mp4"
    w_cfg = int(cfg.get("width") or 0)
    h_cfg = int(cfg.get("height") or 0)
    size = (w_cfg, h_cfg) if (w_cfg > 0 and h_cfg > 0) else get_canvas_size(cfg.get("aspect_ratio", "16:9"))
    opener(paths, title or Path(source).stem, path, n, fps, report, cancel, size)
    return str(path), n


def apply_external(output, cfg, audio, visual, title, subs, start, end, report, cancel):
    """For renderers without a Python frame callback, retain the rendered audio stream."""
    if not cfg.get("enable_prelude"):
        return
    from core.render_engine import probe_media_info, verify_rendered_mp4
    from lyrics_aligner import get_ffmpeg_exe

    with tempfile.TemporaryDirectory(dir=Path(output).parent) as scratch:
        path, n = prepare(
            cfg, audio, visual, title, subs, start, end, scratch, report, cancel
        )
        if not n:
            return
        temp = Path(scratch) / "merged.mp4"
        cmd = [
            get_ffmpeg_exe(),
            "-v",
            "error",
            "-y",
            "-i",
            str(output),
            "-i",
            path,
            "-filter_complex",
            f"[1:v][0:v]scale2ref[pre][base];[base][pre]overlay=enable='lt(n,{n})':eof_action=pass:repeatlast=0[v]",
            "-map",
            "[v]",
            "-map",
            "0:a:0",
            "-c:a",
            "copy",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "15",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            str(temp),
        ]
        with subprocess.Popen(
            cmd,
            stderr=subprocess.PIPE,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ) as p:
            stderr_tail = deque(maxlen=64)

            def _drain_stderr():
                if not p.stderr:
                    return
                try:
                    while True:
                        chunk = p.stderr.read(4096)
                        if not chunk:
                            break
                        stderr_tail.append(chunk)
                except OSError:
                    pass

            err_thread = threading.Thread(target=_drain_stderr, daemon=True)
            err_thread.start()
            while p.poll() is None:
                try:
                    p.wait(0.3)
                except subprocess.TimeoutExpired:
                    if cancel and cancel.is_set():
                        p.kill()
                        p.wait()
                        err_thread.join(timeout=2.0)
                        raise InterruptedError("取消合成")
            err_thread.join(timeout=5.0)
            err_msg = b"".join(stderr_tail).decode("utf-8", "replace").strip()
            if p.returncode:
                detail = f"：{err_msg[-300:]}" if err_msg else ""
                raise RuntimeError(f"無法合成前奏畫面{detail}")
        verify_rendered_mp4(
            str(temp),
            expected_duration=probe_media_info(str(output))["duration"],
            require_audio=True,
        )
        os.replace(temp, output)
