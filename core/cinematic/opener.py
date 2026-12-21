"""Produce only silent picture frames using the local GL pipeline."""

import hashlib
import subprocess

from lyrics_aligner import get_ffmpeg_exe

from .graphics import create_renderer
from .jobs import pick_images
from .prelude import image_limit, timing

ORIGINAL_ID = "a1f8bad3caf931bffa9a4a30e4c6e986f69b8a7f1c466b251499760c4ac95982"


def opener(selected, name, out, count, fps, report, cancel=None, size=(1920, 1080)):
    clock = timing(count, fps)
    # Short sequences use fewer pages, always keeping the opening and closing images.
    selected = pick_images(selected, image_limit(count, fps))
    original = (
        name == "榜首"
        and len(selected) == 20
        and hashlib.sha256(
            b"".join(hashlib.sha256(p.read_bytes()).digest() for p in selected)
        ).hexdigest()
        == ORIGINAL_ID
    )
    report(0, "建立前奏立體字與分鏡")
    render, ctx = create_renderer(selected, name, 1920, original)
    w, h = size
    # No audio input, no synthesized sounds. Only the master renderer owns the song.
    filters = "scale=out_color_matrix=bt709,format=yuv420p"
    if w * 9 != h * 16:
        filters += f",split=2[bg][fg];[bg]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},gblur=sigma=45,eq=brightness=-0.19[b];[fg]scale={w}:{h}:force_original_aspect_ratio=decrease[a];[b][a]overlay=(W-w)/2:(H-h)/2"
    elif w != 1920:
        filters += f",scale={w}:{h}"
    cmd = [
        get_ffmpeg_exe(),
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        "1920x1080",
        "-framerate",
        str(fps),
        "-i",
        "-",
        "-an",
        "-vf",
        filters,
        "-colorspace",
        "bt709",
        "-color_trc",
        "bt709",
        "-color_primaries",
        "bt709",
        "-c:v",
        "libx264",
        "-crf",
        "15",
        "-preset",
        "veryfast",
        "-movflags",
        "+faststart",
        str(out),
    ]
    try:
        with subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ) as p:
            broken_pipe = False
            for j in range(count):
                if cancel and cancel.is_set():
                    try:
                        p.kill()
                    except OSError:
                        pass
                    raise InterruptedError("使用者已取消前奏")
                try:
                    p.stdin.write(render(clock[j]))
                except BrokenPipeError:
                    broken_pipe = True
                    break
                if j % max(1, fps // 2) == 0:
                    report(100 * j / count, "前奏動畫 · 漫畫翻頁與金屬歌名")
            try:
                p.stdin.close()
            except OSError:
                pass
            err_msg = (p.stderr.read() if p.stderr else b"").decode("utf-8", "replace").strip()
            if p.wait() or broken_pipe:
                detail = f"（{err_msg[-300:]}）" if err_msg else ""
                raise RuntimeError(f"前奏動畫編碼失敗，請確認 FFmpeg 及可用空間{detail}")
        if ctx.error != "GL_NO_ERROR":
            raise RuntimeError("前奏動畫 GPU 渲染出錯")
    finally:
        ctx.release()
    return selected
