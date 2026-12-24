"""Visual-only prelude. All positions are relative to the original song clock."""

import itertools
import math
import os
import tempfile
from pathlib import Path

from core.bt709 import TAG_BT709, TO_BT709

from .encoder import run_encoder
from .jobs import IMAGES, natural, pick_images
from .subject import marks_from

# The 15-second template of the classic opening: the pages end, the name lands, is in place, and leaves.
PAGES_END, HIT, IN_PLACE, TITLE_END = 8.36, 11.05, 11.35, 14.24
PAGES = (0, 32, 49, 69, 80, 93, 105, 115, 125, 134, 146, 163, 171, 180, 188, 202, 210, 217, 224, 231, 251)


def page_slots(count):
    """Which of the 20 designed pages a set of this many pictures uses. The last one always closes."""
    return [19] if count == 1 else [round(i * 19 / (count - 1)) for i in range(count)]


def page_frames(count):
    """First template frame (30 per second) of every page, and the end of the last one."""
    if 1 < count < 20:
        # A small image set needs time on its final photo before the pull-back.
        return [round(i * (251 / count)) for i in range(count + 1)]
    return [0, *(PAGES[slot] for slot in page_slots(count)[1:]), 251]


def page_edges(count):
    """The same in template seconds, at the moment the next page lies flat."""
    return [0.0, *((frame - .42) / 30 for frame in page_frames(count)[1:-1]), PAGES_END]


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


def _pictures_in(folder):
    return sorted((p for p in folder.iterdir()
                   if p.is_file() and p.suffix.lower() in IMAGES and not p.name.startswith(".")), key=natural)


def folder_beside(audio):
    """The folder next to the song that is used while none is chosen, or None."""
    source = Path(audio)
    for name in (source.stem + "_圖片", source.stem, "圖片", "images"):
        folder = source.parent / name
        if folder.is_dir() and _pictures_in(folder):
            return folder
    return None


def check_title(cfg, title):
    """Raise the error the opening would end with, before any work is done."""
    from .lettering import TITLE_LIMIT, title_rows
    if cfg.get("prelude_style", "classic") == "classic":
        title_rows(title)
    elif len(" ".join(title.split())) > TITLE_LIMIT:
        raise ValueError("前奏歌名過長，請縮短歌名。")


def images_for(cfg, audio, visual):
    limit = 23 if cfg.get("prelude_style") in ("op1", "op2") else 20
    folder = str(cfg.get("prelude_dir") or "").strip()
    if folder:
        root = Path(folder)
        if not root.is_dir():
            raise ValueError("找不到前奏圖片資料夾，請在左側「元素 → 電影前奏」重新選擇。")
        paths = _pictures_in(root)
    else:
        beside = folder_beside(audio)
        if beside:
            return pick_images(_pictures_in(beside), limit)
        storyboard = [
            row.get("path")
            for row in cfg.get("storyboard_items", [])
            if isinstance(row, dict) and not row.get("fill")  # Backdrop between the shots.
        ]
        paths = list(
            dict.fromkeys(
                Path(p)
                for p in (storyboard or [visual, *(cfg.get("storyboard_paths") or [])])
                if p and Path(p).suffix.lower() in IMAGES and Path(p).is_file()
            )
        )
    if not paths:
        raise ValueError("沒有可用的前奏圖片，請在左側「元素 → 電影前奏」選擇圖片資料夾。")
    return pick_images(paths, limit)


def prepare(cfg, audio, visual, title, subs, start, end, directory, report, cancel, **quality):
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
    opener(paths, title or Path(source).stem, path, n, fps, report, cancel, size,
           **style_options(cfg, source, start), **quality)
    return str(path), n


def look_options(cfg):
    """Colour and weather, named only when they differ from the designed look."""
    look = {"colour": cfg.get("prelude_colour") or "style", "weather": cfg.get("prelude_weather") or "none"}
    return {key: value for key, value in look.items() if value not in ("style", "none")}


def style_options(cfg, audio, start):
    return {**_style_options(cfg, audio, start), **look_options(cfg)}


def _style_options(cfg, audio, start):
    style = cfg.get("prelude_style", "classic")
    if style in ("op1", "op2"):
        return {"style": style, "audio": audio, "start": start, "marks": marks_from(cfg.get("prelude_marks"))}
    if style == "quiet":  # Its slow clock does not follow the beat.
        return {"style": style, "marks": marks_from(cfg.get("prelude_marks")),
                "credit": str(cfg.get("prelude_credit") or "")}
    return {"style": style, "audio": audio, "start": start}


def dissolves(cfg):
    """Whether the MV grows out of the opener's last picture instead of out of black."""
    return cfg.get("prelude_style") == "quiet"


def return_fade_frames(cfg, fps):
    """Frames of the reserved lyric gap in which the MV comes up: from black, or out of the opener's last picture."""
    if cfg.get("prelude_style") in ("op1", "op2"):
        return 0  # Both OPs already transition back to the first image.
    if dissolves(cfg):
        return max(0, int(min(1.2, .9 * float(cfg.get("prelude_gap", 1.0))) * fps))
    return max(0, int(min(.4, float(cfg.get("prelude_gap", 1.0))) * fps))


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
        fade = return_fade_frames(cfg, int(cfg.get("fps") or 30))
        fade_filter = f",fade=t=in:s={n - 1}:n={fade}" if fade else ""
        shown, tail = n, ""
        if fade and dissolves(cfg):
            shown, fade_filter = n + fade, ""
            tail = (f"tpad=stop_mode=clone:stop={fade},format=yuva420p,"
                    f"fade=t=out:s={n}:n={fade + 1}:alpha=1,")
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
            f"[1:v]{tail}null[op];[op][0:v]scale2ref[pre][base];[base]{TO_BT709}{fade_filter}[mv];"
            f"[mv][pre]overlay=enable='lt(n,{shown})':eof_action=pass:repeatlast=0,{TAG_BT709}[v]",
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
        run_encoder(cmd, cancel, "無法合成前奏畫面")
        verify_rendered_mp4(
            str(temp),
            expected_duration=probe_media_info(str(output))["duration"],
            require_audio=True,
            visual_path=visual,
            audio_path=audio,
            audio_start=float(start or 0.0),
        )
        if cancel and cancel.is_set():
            raise InterruptedError("取消合成")
        os.replace(temp, output)
