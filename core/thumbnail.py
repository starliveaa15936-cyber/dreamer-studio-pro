# -*- coding: utf-8 -*-
"""
Dreamer Studio Pro — YouTube 1280×720 商業級封面縮圖自動產生器。
依目前主視覺背景、主題配色與歌曲名稱，自動產出高對比、可讀性強的縮圖檔。
"""

import os
from typing import Optional

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from core.config import normalize_color_key
from core.logging_utils import get_logger
from mv_renderer import (
    cover_resize,
    create_default_studio_backdrop,
    get_theme_colors,
    load_font,
    wrap_text_lines,
)

logger = get_logger("thumbnail")


def _load_source_image(visual_path: str, W: int, H: int) -> Image.Image:
    if visual_path and os.path.exists(visual_path):
        low = visual_path.lower()
        if low.endswith((".mp4", ".mov", ".avi", ".mkv", ".webm")):
            try:
                try:
                    from moviepy import VideoFileClip
                except ImportError:
                    from moviepy.editor import VideoFileClip
                clip = VideoFileClip(visual_path)
                try:
                    t_pick = min(max(0.0, float(clip.duration or 0.0) * 0.25), 5.0)
                    arr = clip.get_frame(t_pick)
                    return cover_resize(Image.fromarray(arr).convert("RGBA"), W, H, resample=Image.LANCZOS)
                finally:
                    clip.close()
            except Exception:
                logger.warning("從影片擷取縮圖影格失敗，改用預設極光背景", exc_info=True)
        else:
            try:
                raw = Image.open(visual_path).convert("RGBA")
                return cover_resize(raw, W, H, resample=Image.LANCZOS)
            except Exception:
                logger.warning("讀取縮圖背景圖失敗，改用預設極光背景", exc_info=True)
    return create_default_studio_backdrop(W, H)


def generate_youtube_thumbnail(
    visual_path: str,
    output_path: str,
    song_title: str,
    subtitle_tag: str = "OFFICIAL LYRIC VIDEO",
    color_key: str = "cyber_blue_pink",
    custom_font_path: str = "",
    width: int = 1280,
    height: int = 720,
) -> str:
    """產生 1280×720 YouTube 高質感縮圖（深色漸層護眼底幕＋霓虹發光主題字＋高對比描邊）。"""
    W, H = int(width), int(height)
    base = _load_source_image(visual_path, W, H)

    c_primary, c_secondary, c_glow = get_theme_colors(normalize_color_key(color_key))

    # 電影級暗角 + 底部強化暗幕，讓縮圖在手機小圖示依然清楚醒目
    y_norm = np.linspace(0.0, 1.0, H, dtype=np.float32)[:, None]
    x_norm = np.linspace(0.0, 1.0, W, dtype=np.float32)[None, :]
    vignette = np.clip((np.sqrt((x_norm - 0.5) ** 2 * 1.4 + (y_norm - 0.45) ** 2) - 0.35) * 1.35, 0.0, 0.65)
    bottom_scrim = np.clip((y_norm - 0.38) / 0.62, 0.0, 1.0) ** 1.35 * 0.78
    alpha = np.clip(0.18 + vignette * 0.55 + bottom_scrim, 0.0, 0.90)

    scrim_arr = np.zeros((H, W, 4), dtype=np.uint8)
    scrim_arr[:, :, 0] = 7
    scrim_arr[:, :, 1] = 10
    scrim_arr[:, :, 2] = 18
    scrim_arr[:, :, 3] = (alpha * 255).astype(np.uint8)
    img = Image.alpha_composite(base, Image.fromarray(scrim_arr))

    # 主題霓虹光條與微光暈
    glow_layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(glow_layer)
    # 頂部細主題光邊
    gdraw.rectangle([0, 0, W, 6], fill=(c_primary[0], c_primary[1], c_primary[2], 210))
    gdraw.rectangle([0, H - 6, W, H], fill=(c_secondary[0], c_secondary[1], c_secondary[2], 210))

    title = (song_title or "Dreamer Studio").strip()
    max_text_w = int(W * 0.84)
    tmp_draw = ImageDraw.Draw(Image.new("RGBA", (16, 16), (0, 0, 0, 0)))

    # 自動依歌名長度挑選最大不爆框字級
    chosen_size = 96
    lines = [title]
    for sz in (104, 92, 80, 70, 60, 52):
        f_try = load_font(custom_font_path, sz)
        wrapped = wrap_text_lines(tmp_draw, title, f_try, max_text_w)
        if len(wrapped) <= 2:
            chosen_size = sz
            lines = wrapped
            break
    font_title = load_font(custom_font_path, chosen_size)
    font_tag = load_font(custom_font_path, 26)

    # 計算主標題與標籤垂直位置（下三分之一視覺焦點）
    line_h = int(chosen_size * 1.24)
    block_h = len(lines) * line_h
    start_y = int(H * 0.66 - block_h * 0.5)

    # 眉標膠囊（OFFICIAL LYRIC VIDEO）
    tag_txt = (subtitle_tag or "").strip()
    if tag_txt:
        tb = tmp_draw.textbbox((0, 0), tag_txt, font=font_tag)
        tw = tb[2] - tb[0]
        th = tb[3] - tb[1]
        pill_w = tw + 40
        pill_h = th + 18
        px1 = (W - pill_w) // 2
        py1 = max(48, start_y - pill_h - 24)
        gdraw.rounded_rectangle(
            [px1, py1, px1 + pill_w, py1 + pill_h],
            radius=pill_h // 2,
            fill=(12, 16, 30, 185),
            outline=(c_primary[0], c_primary[1], c_primary[2], 210),
            width=2,
        )

    # 繪製標題外發光層
    text_glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    tg_draw = ImageDraw.Draw(text_glow)
    for idx, ln in enumerate(lines):
        lb = tmp_draw.textbbox((0, 0), ln, font=font_title)
        lw = lb[2] - lb[0]
        tx = (W - lw) // 2
        ty = start_y + idx * line_h
        tg_draw.text(
            (tx, ty), ln, font=font_title,
            fill=(c_glow[0], c_glow[1], c_glow[2], 220),
            stroke_width=8, stroke_fill=(c_glow[0], c_glow[1], c_glow[2], 190),
        )
    text_glow = text_glow.filter(ImageFilter.GaussianBlur(radius=14))

    img = Image.alpha_composite(img, glow_layer)
    img = Image.alpha_composite(img, text_glow)

    draw = ImageDraw.Draw(img)
    if tag_txt:
        tb = tmp_draw.textbbox((0, 0), tag_txt, font=font_tag)
        tw = tb[2] - tb[0]
        th = tb[3] - tb[1]
        pill_h = th + 18
        py1 = max(48, start_y - pill_h - 24)
        draw.text(
            ((W - tw) // 2, py1 + (pill_h - th) // 2 - tb[1]),
            tag_txt, font=font_tag, fill=(238, 244, 255, 245),
        )

    for idx, ln in enumerate(lines):
        lb = tmp_draw.textbbox((0, 0), ln, font=font_title)
        lw = lb[2] - lb[0]
        tx = (W - lw) // 2
        ty = start_y + idx * line_h
        draw.text((tx, ty + 5), ln, font=font_title, fill=(0, 0, 0, 175))
        draw.text(
            (tx, ty), ln, font=font_title,
            fill=(255, 255, 255, 255),
            stroke_width=4, stroke_fill=(12, 16, 28, 240),
        )

    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    if output_path.lower().endswith(".png"):
        img.save(output_path, format="PNG")
    else:
        img.convert("RGB").save(output_path, format="JPEG", quality=94)
    return output_path
