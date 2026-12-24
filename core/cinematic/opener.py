"""Produce only silent picture frames using the local GL pipeline."""

import hashlib

from lyrics_aligner import get_ffmpeg_exe

from . import palette
from .graphics import create_renderer
from .encoder import run_encoder
from .jobs import STYLES, pick_images
from .weather import WEATHER, bars, layer

ORIGINAL_ID = "a1f8bad3caf931bffa9a4a30e4c6e986f69b8a7f1c466b251499760c4ac95982"


def opener(selected, name, out, count, fps, report, cancel=None, size=(1920, 1080),
           style="classic", *, audio=None, start=0, width=1920, gop=None, marks=None, credit="",
           colour="style", weather="none"):
    if style not in STYLES:
        raise ValueError("未知的前奏風格")
    if colour not in palette.COLOURS or weather not in WEATHER:
        raise ValueError("未知的前奏配色或天氣效果")
    shade = palette.accent(selected) if colour == "picture" else None
    report(0, "建立前奏動畫 · " + STYLES[style])
    if style == "classic":
        from .page_beats import beat_clock
        clock, pages, on_beat = beat_clock(count, fps, len(selected), audio, start, report, cancel)
        # Short sequences use fewer pages, always keeping the opening and closing images.
        selected = pick_images(selected, pages)
        render, ctx = create_renderer(selected, name, width, _is_original(selected, name), on_beat, shade)
    elif style == "quiet":
        from . import quiet
        clock = [j / fps for j in range(count)]
        selected = pick_images(selected, 20)
        render, ctx = quiet.create_renderer(selected, name, credit, max(1, count - 1) / fps, width, marks, shade)
    else:
        from . import anime
        from .op_beats import music_clock
        clock = music_clock(anime.timeline(count, fps), fps, style, anime.IMPACTS,
                            audio, start, report, cancel)
        selected = pick_images(selected, 23)
        render, ctx = anime.create_renderer(selected, name, style, width, marks, _is_original(selected, name), shade)
    try:
        frame = lambda j: render(clock[j])
        if weather != "none":
            paint = layer(ctx, weather, (width, width * 9 // 16), count / fps, shade)
            frame = lambda j: render(clock[j], lambda: paint(j / fps, bars(style, clock[j])))
        _encode(out, count, fps, report, cancel, size, frame, style, width, gop)
        if ctx.error != "GL_NO_ERROR":
            raise RuntimeError("前奏動畫 GPU 渲染出錯")
    finally:
        ctx.release()
    return selected


def _is_original(selected, name):
    return (
        name == "榜首"
        and len(selected) == 20
        and hashlib.sha256(
            b"".join(hashlib.sha256(p.read_bytes()).digest() for p in selected)
        ).hexdigest()
        == ORIGINAL_ID
    )


def _encode(out, count, fps, report, cancel, size, frame, style, width, gop):
    w, h = size
    # No audio input, no synthesized sounds. Only the master renderer owns the song.
    filters = "scale=out_color_matrix=bt709,format=yuv420p"
    if w * 9 != h * 16:
        bw = max(64, (w // 4) * 2 // 2)
        bh = max(64, (h // 4) * 2 // 2)
        filters += (
            f",split=2[bg][fg];"
            f"[bg]scale={bw}:{bh}:force_original_aspect_ratio=increase,crop={bw}:{bh},"
            f"gblur=sigma={11 * width / 1920:g},scale={w}:{h}:flags=bilinear,eq=brightness=-0.19[b];"
            f"[fg]scale={w}:{h}:force_original_aspect_ratio=decrease[a];"
            f"[b][a]overlay=(W-w)/2:(H-h)/2"
        )
    elif w != width:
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
        f"{width}x{width * 9 // 16}",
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
        *(["-g", str(gop)] if gop else []),
        "-movflags",
        "+faststart",
        str(out),
    ]
    def feed(stream):
        for j in range(count):
            if cancel and cancel.is_set():
                raise InterruptedError("使用者已取消前奏")
            stream.write(frame(j))
            if j % max(1, fps // 2) == 0:
                report(100 * j / count, "前奏動畫 · " + STYLES[style])

    run_encoder(cmd, cancel, "前奏動畫編碼失敗，請確認 FFmpeg 及可用空間", feed)
