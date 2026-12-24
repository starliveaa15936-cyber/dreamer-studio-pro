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
from core.still import open_still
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
                raw = open_still(visual_path).convert("RGBA")
                return cover_resize(raw, W, H, resample=Image.LANCZOS)
            except Exception:
                logger.warning("讀取縮圖背景圖失敗，改用預設極光背景", exc_info=True)
    return create_default_studio_backdrop(W, H)


_TITLE_SIZES = (104, 92, 80, 70, 60, 52, 44, 38)
_TITLE_SIZES_BOLD = (128, 114, 100, 86, 74, 62, 52, 44, 38)  # bold_bottom 大字樣式
_MIN_ONE_LINE_SIZE = 70  # 一行能放下且字級不小於此值時，優先一行（避免短歌名被拆成「《渭水 / 六韜》」）


def _fit_title_lines(draw, title: str, font_path: str, max_w: int, sizes=_TITLE_SIZES):
    """
    挑選歌名字級與換行，回傳 (字級, 行列表)：
    1. 能用不小於 70px 的字級放成一行 → 一行（短標題不硬拆兩行）
    2. 否則取能放進兩行的最大字級
    3. 仍放不下 → 最小字級最多三行，最後一行以「…」截斷（不再整行溢出畫面）
    """
    def _measure(txt, font):
        bb = draw.textbbox((0, 0), txt, font=font)
        return bb[2] - bb[0]

    wrapped_by_size = []
    for sz in sizes:
        font = load_font(font_path, sz)
        wrapped_by_size.append((sz, font, wrap_text_lines(draw, title, font, max_w)))

    for sz, font, wrapped in wrapped_by_size:
        if sz >= _MIN_ONE_LINE_SIZE and len(wrapped) == 1 and _measure(wrapped[0], font) <= max_w:
            return sz, wrapped
    for sz, font, wrapped in wrapped_by_size:
        if len(wrapped) <= 2 and all(_measure(ln, font) <= max_w for ln in wrapped):
            return sz, wrapped

    sz, font, wrapped = wrapped_by_size[-1]
    lines = list(wrapped[:3]) or [title]
    if len(wrapped) > 3 or _measure(lines[-1], font) > max_w:
        last = lines[-1]
        while last and _measure(last + "…", font) > max_w:
            last = last[:-1]
        lines[-1] = last.rstrip() + "…"
    return sz, lines


def generate_youtube_thumbnail(
    visual_path: str,
    output_path: str,
    song_title: str,
    subtitle_tag: str = "OFFICIAL LYRIC VIDEO",
    color_key: str = "cyber_blue_pink",
    custom_font_path: str = "",
    width: int = 1280,
    height: int = 720,
    corner_badge: str = "",
    layout_style: str = "center",
) -> str:
    """
    產生 1280×720 YouTube 高質感縮圖（深色漸層護眼底幕＋霓虹發光主題字＋高對比描邊）。
    - layout_style: 'center' (居中電影大字) | 'bold_bottom' (爆款超大撞色底字) | 'left_cinema' (左側雜誌排版)
    - corner_badge: 右上角高點擊率徽章文字（例如 '4K 60FPS'、'HD 歌詞版'、'NEW'，留空不顯示）
    """
    W, H = int(width), int(height)
    base = _load_source_image(visual_path, W, H)

    c_primary, c_secondary, c_glow = get_theme_colors(normalize_color_key(color_key))
    style = str(layout_style or "center").strip().lower()

    # 電影級暗角 + 底部/左側強化暗幕，讓縮圖在手機小圖示依然清楚醒目
    y_norm = np.linspace(0.0, 1.0, H, dtype=np.float32)[:, None]
    x_norm = np.linspace(0.0, 1.0, W, dtype=np.float32)[None, :]
    vignette = np.clip((np.sqrt((x_norm - 0.5) ** 2 * 1.4 + (y_norm - 0.45) ** 2) - 0.35) * 1.35, 0.0, 0.65)
    if style == "left_cinema":
        side_scrim = np.clip((0.68 - x_norm) / 0.68, 0.0, 1.0) ** 1.25 * 0.82
        bottom_scrim = np.clip((y_norm - 0.55) / 0.45, 0.0, 1.0) ** 1.4 * 0.45
        alpha = np.clip(0.14 + vignette * 0.45 + np.maximum(side_scrim, bottom_scrim), 0.0, 0.92)
    else:
        bottom_scrim = np.clip((y_norm - 0.36) / 0.64, 0.0, 1.0) ** 1.30 * (0.86 if style == "bold_bottom" else 0.78)
        alpha = np.clip(0.18 + vignette * 0.55 + bottom_scrim, 0.0, 0.92)

    scrim_arr = np.zeros((H, W, 4), dtype=np.uint8)
    scrim_arr[:, :, 0] = 7
    scrim_arr[:, :, 1] = 10
    scrim_arr[:, :, 2] = 18
    scrim_arr[:, :, 3] = (alpha * 255).astype(np.uint8)
    img = Image.alpha_composite(base, Image.fromarray(scrim_arr))

    # 主題霓虹光條與微光暈
    glow_layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(glow_layer)
    gdraw.rectangle([0, 0, W, 6], fill=(c_primary[0], c_primary[1], c_primary[2], 210))
    gdraw.rectangle([0, H - 6, W, H], fill=(c_secondary[0], c_secondary[1], c_secondary[2], 210))

    title = (song_title or "Dreamer Studio").strip()
    max_text_w = int(W * (0.64 if style == "left_cinema" else (0.90 if style == "bold_bottom" else 0.84)))
    tmp_draw = ImageDraw.Draw(Image.new("RGBA", (16, 16), (0, 0, 0, 0)))

    # 自動依歌名長度挑選最大不爆框字級
    title_sizes = _TITLE_SIZES_BOLD if style == "bold_bottom" else _TITLE_SIZES
    chosen_size, lines = _fit_title_lines(tmp_draw, title, custom_font_path, max_text_w, title_sizes)
    font_title = load_font(custom_font_path, chosen_size)
    font_tag = load_font(custom_font_path, 26)

    # 計算主標題與標籤位置
    line_h = int(chosen_size * 1.22)
    block_h = len(lines) * line_h
    if style == "bold_bottom":
        start_y = int(H * 0.72 - block_h * 0.5)
    elif style == "left_cinema":
        start_y = int(H * 0.56 - block_h * 0.5)
    else:
        start_y = int(H * 0.66 - block_h * 0.5)
    left_margin = int(W * 0.065)

    # 眉標膠囊（OFFICIAL LYRIC VIDEO）
    tag_txt = (subtitle_tag or "").strip()
    pill_box = None
    if tag_txt:
        tb = tmp_draw.textbbox((0, 0), tag_txt, font=font_tag)
        tw = tb[2] - tb[0]
        th = tb[3] - tb[1]
        pill_w = tw + 40
        pill_h = th + 18
        px1 = left_margin if style == "left_cinema" else (W - pill_w) // 2
        py1 = max(48, start_y - pill_h - 24)
        pill_box = (px1, py1, pill_w, pill_h, tw, th, tb[1])
        gdraw.rounded_rectangle(
            [px1, py1, px1 + pill_w, py1 + pill_h],
            radius=pill_h // 2,
            fill=(12, 16, 30, 195),
            outline=(c_primary[0], c_primary[1], c_primary[2], 220),
            width=2,
        )

    # 右上角高點擊率角標（選填）
    badge_txt = (corner_badge or "").strip()
    badge_box = None
    font_badge = load_font(custom_font_path, 24)
    if badge_txt:
        bb = tmp_draw.textbbox((0, 0), badge_txt, font=font_badge)
        bw, bh = bb[2] - bb[0], bb[3] - bb[1]
        bp_w, bp_h = bw + 34, bh + 18
        bx1 = W - bp_w - 36
        by1 = 34
        badge_box = (bx1, by1, bp_w, bp_h, bw, bh, bb[1])
        gdraw.rounded_rectangle(
            [bx1, by1, bx1 + bp_w, by1 + bp_h],
            radius=10,
            fill=(c_primary[0], c_primary[1], c_primary[2], 235),
            outline=(255, 255, 255, 220),
            width=2,
        )

    # 繪製標題外發光層
    text_glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    tg_draw = ImageDraw.Draw(text_glow)
    for idx, ln in enumerate(lines):
        lb = tmp_draw.textbbox((0, 0), ln, font=font_title)
        lw = lb[2] - lb[0]
        tx = left_margin if style == "left_cinema" else (W - lw) // 2
        ty = start_y + idx * line_h
        tg_draw.text(
            (tx, ty), ln, font=font_title,
            fill=(c_glow[0], c_glow[1], c_glow[2], 230),
            stroke_width=10 if style == "bold_bottom" else 8,
            stroke_fill=(c_glow[0], c_glow[1], c_glow[2], 200),
        )
    text_glow = text_glow.filter(ImageFilter.GaussianBlur(radius=16 if style == "bold_bottom" else 14))

    img = Image.alpha_composite(img, glow_layer)
    img = Image.alpha_composite(img, text_glow)

    draw = ImageDraw.Draw(img)
    if pill_box is not None:
        px1, py1, pill_w, pill_h, tw, th, tb1 = pill_box
        draw.text(
            (px1 + (pill_w - tw) // 2, py1 + (pill_h - th) // 2 - tb1),
            tag_txt, font=font_tag, fill=(238, 244, 255, 245),
        )
    if badge_box is not None:
        bx1, by1, bp_w, bp_h, bw, bh, bb1 = badge_box
        draw.text(
            (bx1 + (bp_w - bw) // 2, by1 + (bp_h - bh) // 2 - bb1),
            badge_txt, font=font_badge, fill=(10, 14, 24, 255),
        )

    for idx, ln in enumerate(lines):
        lb = tmp_draw.textbbox((0, 0), ln, font=font_title)
        lw = lb[2] - lb[0]
        tx = left_margin if style == "left_cinema" else (W - lw) // 2
        ty = start_y + idx * line_h
        draw.text((tx, ty + 6), ln, font=font_title, fill=(0, 0, 0, 190))
        fill_col = (255, 248, 220, 255) if style == "bold_bottom" else (255, 255, 255, 255)
        draw.text(
            (tx, ty), ln, font=font_title,
            fill=fill_col,
            stroke_width=6 if style == "bold_bottom" else 4,
            stroke_fill=(10, 14, 24, 245),
        )

    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    if output_path.lower().endswith(".png"):
        img.save(output_path, format="PNG")
    else:
        img.convert("RGB").save(output_path, format="JPEG", quality=94)
    return output_path
