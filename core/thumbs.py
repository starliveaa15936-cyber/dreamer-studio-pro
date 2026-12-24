"""Small pictures of the styles, transitions, subtitle animations and camera moves, made from the project's own picture.

Everything here takes plain values and returns PIL images, so it can run outside the interface thread. The parts
that end up in the video are drawn by the same functions as the video.
"""

import os
from functools import lru_cache
from math import pi, sin

import numpy as np
from PIL import Image, ImageDraw

from core.config import (FONT_SIZES, match_font_size_label, normalize_color_key,
                         normalize_storyboard_transition_key, normalize_sub_backdrop_key,
                         normalize_subtitle_effect_key, normalize_wave_style_key, parse_font_size_int, parse_offset_px)
from core.remotion_preview import render_remotion_live_preview
from core.shot_effects import transform
from core.still import open_still
from mv_renderer import (CD_SIZE_MAP, apply_background_treatment, apply_cpu_color_grade, blend_storyboard_frames,
                         build_atmosphere_overlay, build_vinyl_cd_assets, cover_resize, create_default_studio_backdrop,
                         draw_cd_on_overlay, draw_cinema_letterbox_on_overlay, draw_editorial_poster_on_overlay,
                         draw_progress_bar_on_overlay, draw_subtitle_on_overlay,
                         draw_waveform_on_overlay, get_canvas_size, get_default_layout_positions, get_theme_colors,
                         load_font)

VIDEOS = (".mp4", ".mov", ".avi", ".mkv", ".webm")
SMALL = (160, 90)  # Twice the size it is shown at.
FRAMES = 14
# The text of a style is drawn larger than in the video, or it could not be recognised at this size.
ZOOM = {"wide": 1.5, "tall": 1.35}
# A frame from the middle of a transition says the most, except where the middle is all white.
STILL = {"crossfade": .5, "flash_white": .22, "prism_flash": .22, "zoom_cut": .5, "slide_pan": .45}
MOVES = {"呼吸微縮放 (推薦)": "breathe", "節拍低音律動 (重拍微震)": "beat", "電影慢搖鏡頭 (循環運鏡)": "sway",
         "微光星塵漂浮 (呼吸＋光點)": "stardust", "靜止 (無動態)": "still"}
LINES = [(0.0, 3.0, "前一句歌詞"), (3.0, 7.0, "唱到這一句"), (7.0, 10.0, "下一句歌詞")]


@lru_cache(maxsize=12)
def _read(path, modified, tall):
    if path.lower().endswith(VIDEOS):
        from core.video_reader import open_video
        with open_video(path, audio=False, target_resolution=(None, 640)) as clip:
            image = Image.fromarray(clip.get_frame(min(.4, clip.duration / 3)))
    else:
        image = open_still(path, 960)
        image.thumbnail((960, 960))
    return cover_resize(image, *((270, 480) if tall else (480, 270)), resample=Image.BILINEAR)


def picture(path, tall=False):
    """The project's picture, or the backdrop the video uses when it has none."""
    try:
        return _read(path, os.stat(path).st_mtime_ns, tall)
    except Exception:  # noqa: BLE001 - missing and unreadable files are reported elsewhere
        return create_default_studio_backdrop(*((270, 480) if tall else (480, 270))).convert("RGB")


def other(image):
    """A stand-in for the next clip while the project has only one."""
    flipped = np.asarray(image.transpose(Image.Transpose.FLIP_LEFT_RIGHT))
    return Image.fromarray(flipped[:, :, ::-1].copy())


def styled(settings, preset, keep_layout):
    """The settings after applying a style. DreamerStudioWindow.apply_builtin_preset does the same to the controls."""
    out = dict(settings)
    out.update({k: preset[k] for k in ("wave_color", "subtitle_effect", "sub_backdrop")})
    out.update({k: preset[k] for k in ("color_grade", "storyboard_transition", "bg_motion", "remotion_template",
                                       "remotion_font", "short_sub_backdrop") if k in preset})
    for key, default in (("enable_glow", True), ("bg_dim", 20), ("bg_blur", 0), ("enable_vignette", True),
                         ("enable_scrim", True), ("enable_letterbox", False), ("enable_intro_card", True),
                         ("enable_poster_overlay", False), ("use_serif_font", False), ("use_remotion_renderer", False),
                         ("enable_kinetic_chorus", True)):
        out[key] = preset.get(key, default)
    if not keep_layout:
        out["wave_style"] = preset["wave_style"]
        out.update({k: preset[k] for k in ("aspect_ratio", "cd_size_label", "short_enable_cd", "short_enable_wave",
                                           "short_enable_pb") if k in preset})
        size = match_font_size_label(parse_font_size_int(preset.get("font_size"), 50), FONT_SIZES)
        if "font_size" in preset and size in FONT_SIZES:  # Some styles name a size the list does not offer.
            out["font_size"] = size
        for key in ("enable_cd", "enable_wave", "enable_pb"):
            out[key] = preset.get(key, True)
        for key in ("cd_offset_x", "cd_offset_y", "sub_offset_x", "sub_offset_y", "pb_offset_x", "pb_offset_y", "wave_offset_y"):
            out[key] = preset.get(key, "0")
        for key in ("short_wave_offset_y_val", "short_sub_offset_y_val"):
            out[key] = preset.get(key, 0)
    return out


# What a style's picture depends on, besides the project's own picture and words.
LOOK = ("aspect_ratio", "wave_style", "wave_color", "font_size", "custom_font_path", "subtitle_effect", "sub_backdrop",
        "enable_glow", "enable_cd", "cd_size_label", "enable_wave", "enable_pb", "enable_subtitles", "bg_dim", "bg_blur",
        "enable_vignette", "enable_scrim", "enable_letterbox", "enable_poster_overlay", "use_serif_font",
        "use_remotion_renderer", "remotion_template", "remotion_font", "poster_brand_left", "poster_brand_right",
        "poster_subtitle", "color_grade", "cd_offset_x", "cd_offset_y", "wave_offset_y", "wave_width_pct", "pb_offset_x",
        "pb_offset_y", "sub_offset_x", "sub_offset_y")


def look_key(settings):
    """The same key means the same picture."""
    return tuple(f(settings.get(k)) for k in LOOK for f in (
        (parse_offset_px if "offset" in k else parse_font_size_int if k == "font_size" else lambda v: v),))


def _bars(count):
    x = np.linspace(0, 1, count)
    return (30 + 45 * np.abs(np.sin(x * 9.0)) * np.sin(pi * x) + 14 * np.abs(np.sin(x * 37.0))).astype(np.float32)


def style_picture(s, source, cover, title, lines=LINES):
    """One frame of the video with the settings ``s``. ``source`` and ``cover`` are file names."""
    W, H = get_canvas_size(s["aspect_ratio"])
    tall = H > W
    base = picture(source, tall and not s["use_remotion_renderer"])  # Those layouts crop it themselves.
    size = (270, 480) if tall else (480, 270) if W > H else (270, 270)
    if not s["use_remotion_renderer"]:
        base = cover_resize(base, *size, resample=Image.BILINEAR)
    PW, PH = size
    t = 5.6
    grade = s.get("color_grade") or "none"
    primary, _, glow = get_theme_colors(normalize_color_key(s["wave_color"]))
    heights = _bars(72)
    if s["use_remotion_renderer"]:
        return render_remotion_live_preview(
            bg_image=base, pw=PW, ph=PH, t=t, total_sec=180.0, progress_t=60.0, template=s["remotion_template"],
            font_choice=s["remotion_font"], song_title=title, poster_subtitle=s.get("poster_subtitle") or "",
            brand_left=s.get("poster_brand_left") or "", brand_right=s.get("poster_brand_right") or "", subtitles=lines,
            wave_heights=heights, enable_subtitles=bool(s["enable_subtitles"]), enable_wave=bool(s["enable_wave"]),
            bg_blur_px=float(s["bg_blur"]))
    zoom = ZOOM["wide" if W > H else "tall"]
    W, H = int(W / zoom), int(H / zoom)
    k = PW / W
    has_look = grade != "none" and "原色" not in grade
    edges = dict(enable_vignette=s["enable_vignette"], enable_scrim=s["enable_scrim"])
    none = dict(enable_vignette=False, enable_scrim=False)
    img = apply_background_treatment(base, blur_radius=int(round(s["bg_blur"] * PW / get_canvas_size(s["aspect_ratio"])[0])),
                                     atmosphere_overlay=build_atmosphere_overlay(PW, PH, s["bg_dim"], **(none if has_look else edges)))
    if has_look:  # Same order as the video: dimmed, graded, then the dark edges.
        img = Image.fromarray(apply_cpu_color_grade(np.asarray(img.convert("RGB")), grade))
        img = apply_background_treatment(img, atmosphere_overlay=build_atmosphere_overlay(PW, PH, 0, **edges))
    over = Image.new("RGBA", size, (0, 0, 0, 0))
    if s["enable_letterbox"]:
        draw_cinema_letterbox_on_overlay(over, PW, PH, accent_rgb=primary)
    disc = CD_SIZE_MAP.get(s["cd_size_label"], 200)
    shift = lambda key: int(parse_offset_px(s.get(key, 0)) / zoom)
    cx, cy, bx, by, bw, wave_y, wave_bottom = (int(round(v * k)) for v in get_default_layout_positions(
        W, H, shift("cd_offset_x"), shift("cd_offset_y"), shift("pb_offset_x"), shift("pb_offset_y"),
        shift("wave_offset_y"), cd_diameter=disc))
    disc = int(round(disc * k))
    font_file, serif = s.get("custom_font_path") or "", bool(s["use_serif_font"])
    font = lambda px, serif=serif: load_font(font_file, max(8, int(round(px * k))), prefer_serif=serif)
    if s["enable_wave"]:
        draw_waveform_on_overlay(
            overlay=over, W=PW, H=PH, heights=heights, wave_style=normalize_wave_style_key(s["wave_style"]),
            color_label=normalize_color_key(s["wave_color"]), cd_center_x=cx + disc // 2, cd_center_y=cy + disc // 2,
            cd_diameter=disc, enable_cd=bool(s["enable_cd"]), wave_cy=wave_y, wave_bot_y=wave_bottom, peaks=heights + 6,
            wave_width_pct=s.get("wave_width_pct", 86))
    if s["enable_cd"]:
        try:
            art = picture(cover) if cover else base
        except OSError:
            art = base
        draw_cd_on_overlay(overlay=over, cd_x=cx, cd_y=cy, disc_diameter=disc, t=t, song_title=title, font_title=font(26),
                           disc_assets=build_vinyl_cd_assets(art.convert("RGBA"), disc, primary), accent_rgb=primary)
    if s["enable_pb"]:
        draw_progress_bar_on_overlay(overlay=over, pb_x1=bx, pb_y=by, pb_w=bw, t=74.0, duration=210.0,
                                     color_label=normalize_color_key(s["wave_color"]), font_time=load_font("arialbd.ttf", max(8, int(30 * k))))
    if s["enable_poster_overlay"]:
        p = min(W, H) / 1080 * zoom * k
        fonts = [load_font(font_file, max(8, int(round(px * p))), prefer_serif=True) for px in (62, 25, 32)]
        draw_editorial_poster_on_overlay(
            overlay=over, W=PW, H=PH, t=t, song_title=title, poster_subtitle=s.get("poster_subtitle") or "",
            brand_left=s.get("poster_brand_left") or "", brand_right=s.get("poster_brand_right") or "",
            font_title=fonts[0], font_sub=fonts[1], font_brand=fonts[2], glow_rgb=glow, is_live_preview=True)
    if s["enable_subtitles"]:
        _words(over, t, lines, s["subtitle_effect"], s["sub_backdrop"], parse_font_size_int(s["font_size"], 50) * k, font_file,
               serif, primary, glow, s["enable_glow"], (int(shift("sub_offset_x") * k), int(shift("sub_offset_y") * k)))
    return Image.alpha_composite(img.convert("RGBA"), over).convert("RGB")


def _words(over, t, lines, effect, backdrop, px, font_file, serif, primary, glow, glowing, offset=(0, 0)):
    fonts = [load_font(font_file, max(8, int(round(px * part))), prefer_serif=serif) for part in (1, .62, .72)]
    draw_subtitle_on_overlay(
        overlay=over, W=over.width, H=over.height, t=t, subtitles=lines, word_timing_map={}, font_main=fonts[0],
        font_sub=fonts[1], font_preview=fonts[2], subtitle_effect=normalize_subtitle_effect_key(effect),
        enable_glow=bool(glowing), accent_rgb=primary, sub_offset_x=offset[0], sub_offset_y=offset[1],
        sub_backdrop=normalize_sub_backdrop_key(backdrop), glow_rgb_override=glow)


# ---- choices in a menu: a still picture and the frames that play while it is pointed at ----
def transition_frames(label, first, second):
    """``label`` is a stored label or key. "cut" changes without a transition."""
    a, b = (cover_resize(im, *SMALL, resample=Image.BILINEAR) for im in (first, second))
    steps = [0, 0] + [i / (FRAMES - 5) for i in range(1, FRAMES - 4)] + [1, 1]
    if label == "cut":
        still = a.copy()
        still.paste(b.crop((SMALL[0] // 2, 0, *SMALL)), (SMALL[0] // 2, 0))
        return still, [a if r < .5 else b for r in steps]
    key = normalize_storyboard_transition_key(label)
    mix = lambda r: blend_storyboard_frames(a, b, r, key).convert("RGB")
    return mix(STILL.get(key, .5)), [mix(r) for r in steps]


def subtitle_frames(label, image):
    big = (320, 180)
    back = apply_background_treatment(cover_resize(image, *big, resample=Image.BILINEAR), 0,
                                      build_atmosphere_overlay(*big, 45, False, False)).convert("RGBA")
    primary, _, glow = get_theme_colors("霓虹電光藍")
    # Lifted from the bottom edge to the middle, where there is room for the lines around it.
    lift = -46 if normalize_subtitle_effect_key(label) == "apple_scroll" else -58

    def at(t):
        over = Image.new("RGBA", big, (0, 0, 0, 0))
        _words(over, t, LINES, label, "none", 36, "", False, primary, glow, True, (0, lift))
        return Image.alpha_composite(back, over).convert("RGB").resize(SMALL, Image.BILINEAR)
    if normalize_subtitle_effect_key(label) == "bounce_pop":  # Over within a third of a second.
        return at(3.2), [at(3.02 + .03 * i) for i in range(FRAMES)]
    return at(5.0), [at(2.8 + 4.4 * i / (FRAMES - 1)) for i in range(FRAMES)]


def camera_frames(kind, image):
    """``kind`` is a camera move of one clip, or the label of a project-wide background motion.

    The moves are stronger than in the video; at their real strength they would be invisible here.
    """
    kind = MOVES.get(kind, kind)
    full = cover_resize(image, *SMALL, resample=Image.BILINEAR)
    shot = dict(camera={"still": "", "stardust": "breathe", "sway": "", "beat": ""}.get(kind, kind), camera_seconds=1, travel=.4)

    def at(u):
        if kind == "sway":
            frame = transform(full, dict(camera="right", camera_seconds=1, travel=.35), .5 + .25 * sin(2 * pi * u))
        elif kind == "beat":
            frame = transform(full, dict(zoom=1 + .22 * max(0.0, 1 - (u * 4 % 1) * 2.5)), 0)
        else:
            frame = transform(full, shot, u)
        if kind == "stardust":
            frame = frame.copy()
            draw = ImageDraw.Draw(frame)
            for i in range(16):
                x, y, r = (i * 61 % 157) + 2, ((i * 37 - u * 90) % 88) + 1, 1 + i % 3
                draw.ellipse((x - r, y - r, x + r, y + r), fill=(255, 240, 205))
        return frame
    frames = [at(i / (FRAMES - 1)) for i in range(FRAMES)]
    if kind in ("still", "stardust"):
        return frames[0], frames
    # The still shows where the picture goes: the dark part is outside the frame at the end.
    first, last = {"in": (1, .62), "out": (.62, 1), "breathe": (1, .7), "beat": (1, .82)}.get(kind, (.72, .72))
    slide = {"left": (1, 0), "right": (0, 1), "up": (1, 0), "down": (0, 1), "sway": (0, 1)}.get(kind, (.5, .5))
    w, h = SMALL

    def frame_at(part, where):
        x = where if kind in ("left", "right", "sway") else .5
        y = where if kind in ("up", "down") else .5
        left, top = (w - 1) * (1 - part) * x, (h - 1) * (1 - part) * y
        return tuple(int(v) for v in (left, top, left + (w - 1) * part, top + (h - 1) * part))
    start, end = frame_at(first, slide[0]), frame_at(last, slide[1])
    still = Image.blend(full, Image.new("RGB", SMALL), .55)
    still.paste(full.crop(end), end[:2])
    draw = ImageDraw.Draw(still)
    draw.rectangle(start, outline=(150, 150, 150))
    draw.rectangle(end, outline=(255, 255, 255), width=3)
    return still, frames
