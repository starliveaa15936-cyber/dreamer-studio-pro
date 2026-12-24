"""
Dreamer Studio Pro — Remotion 商業排版即時預覽引擎（Pure Python / PIL，30fps 零延遲）。

直接於主預覽畫布即時渲染與 Remotion (Chromium/React) 輸出對齊的版面：
- `luxury_card`：奢華金框播放卡（模糊氛圍背景 + 建築金框 + 16:9 圓角主視覺卡片 + 動態歌詞舞台 + 菱形進度條 + 52 條對稱音浪 + 滾動歌詞）
- `editorial_poster`：全螢幕日系海報（全幅畫面 + 柔焦高光 + 左上直排品牌 + 中心襯線大標 + 紡錘絲線音浪 + 底部襯線字幕）
"""

from __future__ import annotations

import math
import os
import re
import struct
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Optional, Sequence, Tuple

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

from mv_renderer import resolve_serif_font_path

_FONTS_DIR = Path(__file__).resolve().parent.parent / "assets" / "fonts"

GOLD_RGB = (235, 212, 168)
GOLD_BRIGHT_RGB = (255, 240, 206)
GOLD_LINE_RGBA = (255, 255, 255, 42)
ACCENT_CYAN_RGB = (126, 232, 250)
SUB_MUTED_RGBA = (142, 146, 155, 255)

_CJK_SPACE_RE = re.compile(
    r"([\u3400-\u9FFF\uF900-\uFAFF\u3000-\u303F\uFF00-\uFFEF])[ \t\u3000]+(?=[\u3400-\u9FFF\uF900-\uFAFF\u3000-\u303F\uFF00-\uFFEF])"
)


def _clean_cjk_spaces(text: str) -> str:
    """清除中文字詞間多餘的強制空格（如「火燒 阿房 燒不盡」→「火燒阿房燒不盡」），保留英文單字空白。"""
    if not text:
        return ""
    return _CJK_SPACE_RE.sub(r"\1", text).strip()


def _format_clock(sec: float) -> str:
    s = max(0, int(sec))
    return f"{s // 60:02d}:{s % 60:02d}"


def _resolve_remotion_preview_fonts(font_choice: str) -> Tuple[str, str]:
    """回傳 `(serif_font_path, sans_font_path)`，優先採用專案內建與 Remotion 同款的 TTF。"""
    choice = str(font_choice or "shippori_mincho").strip().lower()
    serif_path = ""
    if "wenkai" in choice or "文楷" in choice or "書法" in choice or "古風" in choice:
        wk = _FONTS_DIR / "LXGWWenKaiTC-Bold.ttf"
        if wk.is_file():
            serif_path = str(wk)
    if not serif_path:
        sm = _FONTS_DIR / "ShipporiMincho-Bold.ttf"
        if sm.is_file():
            serif_path = str(sm)
        else:
            serif_path = resolve_serif_font_path() or ""

    sans_path = ""
    ms = _FONTS_DIR / "Montserrat-Light.ttf"
    if ms.is_file():
        sans_path = str(ms)
    else:
        sans_path = serif_path
    return serif_path, sans_path


@lru_cache(maxsize=32)
def _load_font_cmap(font_path: str) -> Optional[FrozenSet[int]]:
    """讀取 TTF/OTF/TTC 字體支援的 Unicode codepoint 集合（僅初始化讀取一次並快取）。"""
    if not font_path or not os.path.isfile(font_path):
        return None
    try:
        from fontTools.ttLib import TTFont

        kw = {"fontNumber": 0} if font_path.lower().endswith(".ttc") else {}
        with TTFont(font_path, lazy=True, **kw) as tt:
            cmap = tt.getBestCmap()
            if cmap:
                return frozenset(cmap.keys())
    except Exception:
        pass

    # 純 Python 輕量 cmap 解析備援（支援 TTF/OTF 與 TTC 第一字型，format 4 / format 12）
    try:
        with open(font_path, "rb") as fp:
            data = fp.read()
        if len(data) < 12:
            return None
        sfnt_off = 0
        if data[:4] == b"ttcf" and len(data) >= 16:
            sfnt_off = struct.unpack_from(">I", data, 12)[0]
        num_tables = struct.unpack_from(">H", data, sfnt_off + 4)[0]
        cmap_off = 0
        for i in range(num_tables):
            rec_off = sfnt_off + 12 + i * 16
            if data[rec_off : rec_off + 4] == b"cmap":
                cmap_off = struct.unpack_from(">I", data, rec_off + 8)[0]
                break
        if cmap_off <= 0 or cmap_off + 4 > len(data):
            return None
        num_sub = struct.unpack_from(">H", data, cmap_off + 2)[0]
        best_sub = -1
        best_fmt = -1
        for i in range(num_sub):
            sub_rec = cmap_off + 4 + i * 8
            pid, eid, rel = struct.unpack_from(">HHI", data, sub_rec)
            abs_off = cmap_off + rel
            if abs_off + 2 > len(data):
                continue
            fmt = struct.unpack_from(">H", data, abs_off)[0]
            if fmt == 12 and ((pid == 3 and eid == 10) or pid == 0):
                best_sub, best_fmt = abs_off, 12
                break
            if fmt == 4 and ((pid == 3 and eid == 1) or pid == 0) and best_fmt < 4:
                best_sub, best_fmt = abs_off, 4
        if best_sub < 0:
            return None
        cps = set()
        if best_fmt == 12:
            n_groups = struct.unpack_from(">I", data, best_sub + 12)[0]
            pos = best_sub + 16
            for _ in range(n_groups):
                start_c, end_c, _ = struct.unpack_from(">III", data, pos)
                cps.update(range(start_c, min(end_c + 1, 0x110000)))
                pos += 12
        elif best_fmt == 4:
            seg_count = struct.unpack_from(">H", data, best_sub + 6)[0] // 2
            end_base = best_sub + 14
            start_base = end_base + seg_count * 2 + 2
            for s_i in range(seg_count):
                end_c = struct.unpack_from(">H", data, end_base + s_i * 2)[0]
                start_c = struct.unpack_from(">H", data, start_base + s_i * 2)[0]
                if start_c <= end_c and start_c != 0xFFFF:
                    cps.update(range(start_c, end_c + 1))
        return frozenset(cps) if cps else None
    except Exception:
        return None


@lru_cache(maxsize=16)
def _get_fallback_font_paths(primary_path: str, is_sans: bool = False) -> Tuple[str, ...]:
    """建立字體備援鏈：主字體缺字（例如日系明朝缺台灣繁中字「矽」）時自動無縫退回繁中字體。"""
    win_fonts = os.path.join(os.environ.get("WINDIR") or "C:\\Windows", "Fonts")
    if is_sans:
        cands = [
            primary_path,
            os.path.join(win_fonts, "msjhbd.ttc"),
            os.path.join(win_fonts, "msjh.ttc"),
            os.path.join(win_fonts, "NotoSerifTC-VF.ttf"),
            str(_FONTS_DIR / "LXGWWenKaiTC-Bold.ttf"),
            os.path.join(win_fonts, "mingliu.ttc"),
        ]
    else:
        cands = [
            primary_path,
            os.path.join(win_fonts, "NotoSerifTC-VF.ttf"),
            str(_FONTS_DIR / "LXGWWenKaiTC-Bold.ttf"),
            os.path.join(win_fonts, "mingliu.ttc"),
            os.path.join(win_fonts, "msjhbd.ttc"),
            os.path.join(win_fonts, "msjh.ttc"),
        ]
    seen = set()
    out: List[str] = []
    for p in cands:
        if not p:
            continue
        norm = os.path.abspath(p)
        if norm in seen or not os.path.isfile(norm):
            continue
        seen.add(norm)
        out.append(norm)
    return tuple(out)


def _is_sans_font_path(font_path: str) -> bool:
    name = os.path.basename(font_path or "").lower()
    return ("montserrat" in name) or ("msjh" in name) or ("arial" in name)


def _pick_font_for_char(
    ch: str,
    primary_font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """若主字體缺少該字元 glyph（例如 ShipporiMincho 缺少「矽」），回傳同尺寸備援字體。"""
    if not ch or ch.isspace():
        return primary_font
    primary_path = getattr(primary_font, "path", "") or ""
    primary_size = getattr(primary_font, "size", 0) or 0
    if not primary_path or not primary_size:
        return primary_font
    cp = ord(ch)
    primary_cmap = _load_font_cmap(primary_path)
    if primary_cmap is None or cp in primary_cmap:
        return primary_font
    for fb_path in _get_fallback_font_paths(primary_path, is_sans=_is_sans_font_path(primary_path)):
        if fb_path == os.path.abspath(primary_path):
            continue
        fb_cmap = _load_font_cmap(fb_path)
        if fb_cmap is not None and cp in fb_cmap:
            return _load_font_cached(fb_path, int(primary_size))
    return primary_font


def _needs_char_fallback(text: str, font: ImageFont.FreeTypeFont | ImageFont.ImageFont) -> bool:
    primary_path = getattr(font, "path", "") or ""
    if not primary_path:
        return False
    cmap = _load_font_cmap(primary_path)
    if cmap is None:
        return False
    for ch in text:
        if not ch.isspace() and ord(ch) not in cmap:
            return True
    return False


@lru_cache(maxsize=96)
def _load_font_cached(font_path: str, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    px = max(8, int(size))
    if font_path and os.path.isfile(font_path):
        try:
            fnt = ImageFont.truetype(font_path, px)
            # 繁中可變字體（例如 NotoSerifTC-VF.ttf 預設 weight=200 極細）自動設為 Bold (700) 對齊商業明朝字重；保留 Light 字體原本細字重
            if "light" not in os.path.basename(font_path).lower() and hasattr(fnt, "get_variation_axes") and hasattr(fnt, "set_variation_by_axes"):
                try:
                    axes = fnt.get_variation_axes()
                    if axes:
                        vals = [
                            700 if (ax.get("name") == b"Weight" and ax.get("minimum", 0) <= 700 <= ax.get("maximum", 0)) else ax.get("default", 400)
                            for ax in axes
                        ]
                        fnt.set_variation_by_axes(vals)
                except Exception:
                    pass
            return fnt
        except Exception:
            pass
    for fallback in (
        str(_FONTS_DIR / "ShipporiMincho-Bold.ttf"),
        "C:/Windows/Fonts/msjhbd.ttc",
        "C:/Windows/Fonts/msjh.ttc",
        "C:/Windows/Fonts/arial.ttf",
    ):
        if os.path.isfile(fallback):
            try:
                return ImageFont.truetype(fallback, px)
            except Exception:
                pass
    return ImageFont.load_default()


@lru_cache(maxsize=16)
def _load_brand_logo_cached(logo_path: str, max_w: int, max_h: int, mtime_ns: int) -> Optional[Image.Image]:
    try:
        with Image.open(logo_path) as im:
            rgba = ImageOps.exif_transpose(im).convert("RGBA")
        w, h = rgba.size
        if w <= 0 or h <= 0:
            return None
        ratio = min(max_w / float(w), max_h / float(h), 1.0)
        nw = max(1, int(round(w * ratio)))
        nh = max(1, int(round(h * ratio)))
        if (nw, nh) != (w, h):
            rgba = rgba.resize((nw, nh), Image.Resampling.LANCZOS)
        return rgba
    except Exception:
        return None


def _load_brand_logo_rgba(logo_path: str, max_w: int, max_h: int) -> Optional[Image.Image]:
    p = str(logo_path or "").strip()
    if not p or not os.path.isfile(p):
        return None
    try:
        mtime_ns = os.stat(p).st_mtime_ns
    except OSError:
        mtime_ns = 0
    return _load_brand_logo_cached(p, max(16, int(max_w)), max(16, int(max_h)), mtime_ns)


@lru_cache(maxsize=16)
def _rounded_rect_mask(w: int, h: int, radius: int) -> Image.Image:
    mask = Image.new("L", (w, h), 0)
    d = ImageDraw.Draw(mask)
    d.rounded_rectangle((0, 0, w - 1, h - 1), radius=max(1, radius), fill=255)
    return mask


@lru_cache(maxsize=12)
def _vignette_overlay(w: int, h: int, strength: float = 0.56) -> Image.Image:
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    nx = (xx / max(1, w - 1) - 0.5) / 0.48
    ny = (yy / max(1, h - 1) - 0.46) / 0.44
    r = np.sqrt(nx * nx + ny * ny)
    alpha = np.clip((r - 0.65) / 0.72, 0.0, 1.0) ** 1.6 * float(strength) * 255.0
    arr = np.zeros((h, w, 4), dtype=np.uint8)
    arr[:, :, 0] = 8
    arr[:, :, 1] = 6
    arr[:, :, 2] = 12
    arr[:, :, 3] = alpha.astype(np.uint8)
    return Image.fromarray(arr)


def _cover_crop_resize(src: Image.Image, target_w: int, target_h: int) -> Image.Image:
    sw, sh = src.size
    if sw <= 0 or sh <= 0:
        return Image.new("RGB", (target_w, target_h), (20, 17, 26))
    scale = max(target_w / sw, target_h / sh)
    nw = max(target_w, int(round(sw * scale)))
    nh = max(target_h, int(round(sh * scale)))
    resized = src.resize((nw, nh), Image.Resampling.BILINEAR)
    x0 = max(0, (nw - target_w) // 2)
    y0 = max(0, (nh - target_h) // 2)
    return resized.crop((x0, y0, x0 + target_w, y0 + target_h))


def _contain_resize(
    src: Image.Image,
    target_w: int,
    target_h: int,
    bg_color: Tuple[int, int, int] = (20, 17, 26),
) -> Image.Image:
    """等比例完整縮放放入目標 16:9 視窗（Contain，不裁切畫面內容）。"""
    sw, sh = src.size
    if sw <= 0 or sh <= 0:
        return Image.new("RGB", (target_w, target_h), bg_color)
    scale = min(target_w / sw, target_h / sh)
    nw = max(1, min(target_w, int(round(sw * scale))))
    nh = max(1, min(target_h, int(round(sh * scale))))
    resized = src.resize((nw, nh), Image.Resampling.BILINEAR)
    if nw == target_w and nh == target_h:
        return resized
    canvas = Image.new("RGB", (target_w, target_h), bg_color)
    x0 = (target_w - nw) // 2
    y0 = (target_h - nh) // 2
    canvas.paste(resized, (x0, y0))
    return canvas


@lru_cache(maxsize=8)
def _film_grain_overlay(w: int, h: int) -> Image.Image:
    """快取細微底片噪點紋理（opacity ~0.03），營造沉穩深色毛玻璃質感。"""
    rng = np.random.default_rng(2026)
    noise = rng.integers(0, 256, size=(h, w), dtype=np.uint8)
    arr = np.zeros((h, w, 4), dtype=np.uint8)
    arr[:, :, 0] = noise
    arr[:, :, 1] = noise
    arr[:, :, 2] = noise
    arr[:, :, 3] = 8  # ~3.1% opacity
    return Image.fromarray(arr)


def _make_blurred_backdrop(
    src_rgb: Image.Image,
    pw: int,
    ph: int,
    scale_k: float,
    bg_blur_px: float = 18.0,
) -> Image.Image:
    # 提升背景環境暈光：可自訂模糊半徑（預設 18px）、亮度 65%、飽和度 130%、僅疊加極淡 0.25 暗角
    blur_val = max(0.0, min(60.0, float(bg_blur_px)))
    if blur_val < 0.5:
        full_rgb = _cover_crop_resize(src_rgb, pw, ph)
    else:
        # 依模糊度選擇降採樣倍數，保持低模糊清晰細膩、高模糊 30fps 流暢
        down = 2 if blur_val <= 18.0 else 4
        small_w = max(64, pw // down)
        small_h = max(64, ph // down)
        small = _cover_crop_resize(src_rgb, small_w, small_h)
        blur_r = max(0.5, (blur_val * scale_k) / float(down))
        if pw * ph <= 1_000_000 and small.mode == "RGB":
            # Key by pixels so in-place edits invalidate the cache. Callers paint over the copy.
            return _cached_backdrop(small.tobytes(), small.size, blur_r, pw, ph).copy()
        small = small.filter(ImageFilter.GaussianBlur(radius=blur_r))
        full_rgb = small.resize((pw, ph), Image.Resampling.BILINEAR)
    return _shade_backdrop(full_rgb, pw, ph)


@lru_cache(maxsize=2)
def _cached_backdrop(pixels, size, blur_r, pw, ph):
    small = Image.frombytes("RGB", size, pixels)
    blurred = small.filter(ImageFilter.GaussianBlur(radius=blur_r))
    return _shade_backdrop(blurred.resize((pw, ph), Image.Resampling.BILINEAR), pw, ph)


def _shade_backdrop(full_rgb, pw, ph):
    full_rgb = ImageEnhance.Brightness(full_rgb).enhance(0.65)
    full_rgb = ImageEnhance.Color(full_rgb).enhance(1.30)
    full = full_rgb.convert("RGBA")
    full.alpha_composite(_vignette_overlay(pw, ph, 0.25))
    return full


def _measure_spaced_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.ImageFont,
    tracking_px: float = 0.0,
) -> Tuple[float, float]:
    if not text:
        return 0.0, 0.0
    needs_fb = _needs_char_fallback(text, font)
    if abs(tracking_px) < 0.25 and not needs_fb:
        bbox = draw.textbbox((0, 0), text, font=font)
        return float(bbox[2] - bbox[0]), float(bbox[3] - bbox[1])
    total_w = 0.0
    max_h = 0.0
    for idx, ch in enumerate(text):
        ch_font = _pick_font_for_char(ch, font) if needs_fb else font
        bbox = draw.textbbox((0, 0), ch, font=ch_font)
        cw = float(bbox[2] - bbox[0])
        ch_h = float(bbox[3] - bbox[1])
        total_w += cw + (tracking_px if idx < len(text) - 1 else 0.0)
        if ch_h > max_h:
            max_h = ch_h
    return total_w, max_h


def _draw_spaced_text(
    draw: ImageDraw.ImageDraw,
    x: float,
    y: float,
    text: str,
    font: ImageFont.ImageFont,
    fill: Tuple[int, int, int, int],
    tracking_px: float = 0.0,
    align: str = "left",
    shadow_rgba: Optional[Tuple[int, int, int, int]] = None,
    shadow_offset: Tuple[int, int] = (0, 2),
) -> None:
    if not text:
        return
    needs_fb = _needs_char_fallback(text, font)
    tw, _ = _measure_spaced_text(draw, text, font, tracking_px)
    if align == "center":
        cur_x = x - tw / 2.0
    elif align == "right":
        cur_x = x - tw
    else:
        cur_x = x

    if abs(tracking_px) < 0.25 and not needs_fb:
        if shadow_rgba is not None:
            draw.text((cur_x + shadow_offset[0], y + shadow_offset[1]), text, font=font, fill=shadow_rgba)
        draw.text((cur_x, y), text, font=font, fill=fill)
        return

    # 當主字體與備援字體混排時，以主字體 ascent 對齊基線，避免不同字體高度微差造成上下跳動
    base_ascent = 0
    if needs_fb and hasattr(font, "getmetrics"):
        try:
            base_ascent = font.getmetrics()[0]
        except Exception:
            base_ascent = 0

    for ch in text:
        ch_font = _pick_font_for_char(ch, font) if needs_fb else font
        dy = 0.0
        if ch_font is not font and base_ascent > 0 and hasattr(ch_font, "getmetrics"):
            try:
                dy = float(base_ascent - ch_font.getmetrics()[0])
            except Exception:
                dy = 0.0
        if shadow_rgba is not None:
            draw.text((cur_x + shadow_offset[0], y + dy + shadow_offset[1]), ch, font=ch_font, fill=shadow_rgba)
        draw.text((cur_x, y + dy), ch, font=ch_font, fill=fill)
        bbox = draw.textbbox((0, 0), ch, font=ch_font)
        cur_x += float(bbox[2] - bbox[0]) + tracking_px


def _split_pipe(raw: str) -> Tuple[str, str]:
    s = (raw or "").strip()
    if "||" in s:
        p = s.split("||", 1)
        return p[0].strip(), p[1].strip()
    return s, ""


def _extract_subtitle_cues(subtitles: Sequence[Any]) -> List[Tuple[float, float, str, str]]:
    """將 tuple / dict 格式的字幕統一轉為 `(start, end, main_text, sub_text)`。"""
    cues: List[Tuple[float, float, str, str]] = []
    for item in subtitles or []:
        if isinstance(item, dict):
            s = float(item.get("start", 0.0) or 0.0)
            e = float(item.get("end", s) or s)
            txt = str(item.get("text") or "").strip()
            sub = str(item.get("sub") or "").strip()
        elif isinstance(item, (tuple, list)) and len(item) >= 3:
            s = float(item[0] or 0.0)
            e = float(item[1] or s)
            raw_t = str(item[2] or "").strip()
            if "\n" in raw_t:
                parts = raw_t.split("\n", 1)
                txt, sub = parts[0].strip(), parts[1].strip()
            else:
                txt, sub = raw_t, ""
        else:
            continue
        if txt and e > s:
            cues.append((s, e, txt, sub))
    return cues


def _draw_stardust(draw: ImageDraw.ImageDraw, pw: int, ph: int, t: float, scale_k: float) -> None:
    for i in range(28):
        h1 = ((i * 2654435761) % 1000) / 1000.0
        h2 = (((i + 19) * 1597334677) % 1000) / 1000.0
        h3 = (((i + 43) * 2246822519) % 1000) / 1000.0
        r = max(1.0, (1.0 + h3 * 2.0) * scale_k)
        speed = -(0.010 + h3 * 0.015)
        drift = (8.0 + h1 * 14.0) * scale_k
        phase = h2 * math.pi * 2.0
        y_norm = (h2 + t * speed) % 1.0
        cy = y_norm * ph
        cx = h1 * pw + math.sin(t * 0.7 + phase) * drift
        twinkle = 0.55 + 0.45 * math.sin(t * 2.0 + phase)
        alpha = int(max(10, min(220, (0.22 + h3 * 0.42) * twinkle * 255)))
        col = (255, 243, 216, alpha) if (i % 2 == 0) else (255, 255, 255, alpha)
        draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=col)


def _split_arc_lines(raw: str) -> List[str]:
    """將長句智慧拆成 1 或 2 條淺弧文字（≤10 字單弧；>10 字優先依標點/空白拆成上下雙弧）。"""
    text = (raw or "").strip()
    chars = list(text)
    if len(chars) <= 10:
        return [text] if text else []

    mid = len(chars) / 2.0
    break_set = set("，、。；！？,;!? 　")
    best_idx = -1
    best_dist = float("inf")
    for i in range(2, len(chars) - 2):
        if chars[i] in break_set:
            left_len = i
            right_len = len(chars) - i - 1
            if left_len >= 3 and right_len >= 3 and max(left_len, right_len) <= 16:
                dist = abs(i - mid)
                if dist < best_dist:
                    best_dist = dist
                    best_idx = i

    trim_chars = "，、,。 　"
    top = ""
    bot = ""
    if best_idx >= 0:
        top = "".join(chars[:best_idx]).strip(trim_chars)
        bot = "".join(chars[best_idx + 1 :]).strip(trim_chars)
    if not top or not bot:
        cut = (len(chars) + 1) // 2
        top = "".join(chars[:cut]).strip()
        bot = "".join(chars[cut:]).strip()
    return [line for line in (top, bot) if line]


def _draw_kinetic_stage(
    overlay: Image.Image,
    card_box: Tuple[int, int, int, int],
    cues: List[Tuple[float, float, str, str]],
    t: float,
    scale_k: float,
    serif_path: str,
) -> None:
    active_idx = -1
    for i, (s, e, _, _) in enumerate(cues):
        if s <= t < e:
            active_idx = i
            break
    if active_idx < 0:
        return

    s, e, raw_text, _ = cues[active_idx]
    text = _clean_cjk_spaces(raw_text)
    chars = list(text)
    if not chars:
        return

    dur = max(0.4, e - s)
    local_t = max(0.0, t - s)
    fade_out = min(0.28, dur * 0.22)
    out_alpha = 1.0
    if local_t > dur - fade_out:
        out_alpha = max(0.0, (dur - local_t) / max(0.01, fade_out))
    if out_alpha <= 0.02:
        return

    x0, y0, x1, y1 = card_box
    cx = (x0 + x1) / 2.0
    cy = (y0 + y1) / 2.0
    card_w = x1 - x0
    card_h = y1 - y0
    mode = active_idx % 3
    draw = ImageDraw.Draw(overlay)

    if mode == 0:
        # (A) 單字逐一彈跳放大 + 中央焦點巨字
        hero_idx = len(chars) // 2
        base_px = max(14, int(round((50 if len(chars) > 9 else 64) * scale_k)))
        hero_px = max(base_px + 4, int(round(base_px * 1.48)))
        f_base = _load_font_cached(serif_path, base_px)
        f_hero = _load_font_cached(serif_path, hero_px)

        stagger = max(0.05, min(0.12, (dur * 0.30) / max(1, len(chars))))
        gap = max(2.0, 6.0 * scale_k)
        widths = []
        for idx, ch in enumerate(chars):
            is_hero = idx == hero_idx and len(chars) >= 3
            fnt = _pick_font_for_char(ch, f_hero if is_hero else f_base)
            bb = draw.textbbox((0, 0), ch, font=fnt)
            widths.append(float(bb[2] - bb[0]) + (16.0 * scale_k if is_hero else 0.0))

        total_w = sum(widths) + gap * max(0, len(chars) - 1)
        # 避免超長句超出卡片寬度
        max_allow = card_w * 0.86
        if total_w > max_allow and total_w > 1:
            shrink = max_allow / total_w
            base_px = max(12, int(round(base_px * shrink)))
            hero_px = max(base_px + 2, int(round(hero_px * shrink)))
            f_base = _load_font_cached(serif_path, base_px)
            f_hero = _load_font_cached(serif_path, hero_px)
            widths = []
            for idx, ch in enumerate(chars):
                is_hero = idx == hero_idx and len(chars) >= 3
                fnt = _pick_font_for_char(ch, f_hero if is_hero else f_base)
                bb = draw.textbbox((0, 0), ch, font=fnt)
                widths.append(float(bb[2] - bb[0]) + (10.0 * scale_k if is_hero else 0.0))
            total_w = sum(widths) + gap * max(0, len(chars) - 1)

        cur_x = cx - total_w / 2.0
        for idx, ch in enumerate(chars):
            is_hero = idx == hero_idx and len(chars) >= 3
            fnt = _pick_font_for_char(ch, f_hero if is_hero else f_base)
            dt = local_t - idx * stagger
            if dt <= 0.0:
                cur_x += widths[idx] + gap
                continue
            p = min(1.0, dt / 0.18)
            # 類 Spring 過衝曲線
            overshoot = 1.0 + 0.14 * math.sin(p * math.pi) * (1.0 - p * 0.5) if p < 1.0 else 1.0
            a = int(round(min(1.0, dt / 0.12) * out_alpha * 255))
            y_off = (1.0 - min(1.0, p)) * 22.0 * scale_k + (-8.0 * scale_k if is_hero else 0.0)
            bb = draw.textbbox((0, 0), ch, font=fnt)
            ch_h = bb[3] - bb[1]
            ch_w = bb[2] - bb[0]
            px_x = cur_x + (widths[idx] - ch_w) / 2.0
            px_y = cy - ch_h / 2.0 + y_off - (overshoot - 1.0) * 6.0 * scale_k
            draw.text((px_x, px_y + 2), ch, font=fnt, fill=(10, 8, 18, int(a * 0.58)))
            draw.text((px_x, px_y), ch, font=fnt, fill=(255, 255, 255, a))
            cur_x += widths[idx] + gap
    elif mode == 1:
        # (B) 淺圓弧軌道排列（≤10 字單淺弧；>10 字上下雙層同心淺弧，避免 140 BPM 長句擠成一坨）
        arc_lines = _split_arc_lines(text)
        is_double = len(arc_lines) >= 2
        max_line_chars = max((len(list(l)) for l in arc_lines), default=1)

        p = min(1.0, local_t / 0.25)
        a1 = int(round(p * out_alpha * 255))
        p2 = min(1.0, max(0.0, (local_t - 0.12) / 0.25))
        a2 = int(round(p2 * out_alpha * 255))

        max_span_deg = 54.0
        max_span_rad = math.radians(max_span_deg)
        if is_double:
            r_top = card_w * 0.88
            r_bot = max(card_w * 0.52, r_top - card_h * 0.22)
            apex_top_y = y0 + card_h * 0.39
            arc_cy = apex_top_y + r_top
            usable_arc_len = r_bot * max_span_rad * 0.90
            max_px = 42.0 * scale_k
        else:
            r_top = card_w * 0.84
            r_bot = r_top
            apex_top_y = y0 + card_h * 0.48
            arc_cy = apex_top_y + r_top
            usable_arc_len = r_top * max_span_rad * 0.88
            max_px = 54.0 * scale_k

        # 細淡金弧線軌道（嚴格限制在卡片寬度內，不超出左右邊框）
        ring_r = r_top + max(10.0, 22.0 * scale_k)
        max_ring_half = math.degrees(math.asin(min(0.95, (card_w * 0.42) / max(1.0, ring_r))))
        ring_half_deg = min(max_span_deg * 0.54, max_ring_half)
        ring_box = (cx - ring_r, arc_cy - ring_r, cx + ring_r, arc_cy + ring_r)
        draw.arc(
            ring_box,
            start=270 - ring_half_deg,
            end=270 + ring_half_deg,
            fill=(235, 212, 168, int(a1 * 0.34)),
            width=max(1, int(round(1.4 * scale_k))),
        )

        # 依最長行字數與實際弧長動態計算字級，確保字間距舒展不重疊
        min_px = max(11.0, 20.0 * scale_k)
        px_sz = max(11, int(round(max(min_px, min(max_px, usable_arc_len / max(1.0, max_line_chars * 1.14))))))
        fnt = _load_font_cached(serif_path, px_sz)
        rot_shift = math.sin(local_t * 1.4) * 2.2

        radii = [r_top, r_bot] if is_double else [r_top]
        alphas = [a1, a2] if is_double else [a1]
        for line_txt, arc_r, line_a in zip(arc_lines, radii, alphas):
            if line_a <= 6:
                continue
            lchars = list(line_txt)
            if not lchars:
                continue
            step_arc = px_sz * 1.12
            needed_arc = max(0.0, (len(lchars) - 1) * step_arc)
            span_deg = min(max_span_deg, math.degrees(needed_arc / max(1.0, arc_r)))
            for idx, ch in enumerate(lchars):
                frac = 0.5 if len(lchars) == 1 else idx / (len(lchars) - 1)
                deg = -90.0 - span_deg / 2.0 + frac * span_deg + rot_shift
                rad = math.radians(deg)
                tx = cx + math.cos(rad) * arc_r
                ty = arc_cy + math.sin(rad) * arc_r
                ch_fnt = _pick_font_for_char(ch, fnt)
                bb = draw.textbbox((0, 0), ch, font=ch_fnt)
                cw, ch_h = bb[2] - bb[0], bb[3] - bb[1]
                draw.text((tx - cw / 2.0, ty - ch_h / 2.0 + 2), ch, font=ch_fnt, fill=(10, 8, 18, int(line_a * 0.55)))
                draw.text((tx - cw / 2.0, ty - ch_h / 2.0), ch, font=ch_fnt, fill=(255, 255, 255, line_a))
    else:
        # (C) 聚焦展開字距
        p = min(1.0, local_t / 0.32)
        ease = 1.0 - (1.0 - p) ** 3
        a = int(round(ease * out_alpha * 255))
        px_sz = max(13, int(round((38 if len(chars) > 14 else 46 if len(chars) > 10 else 56) * scale_k)))
        fnt = _load_font_cached(serif_path, px_sz)
        tracking = (1.0 + (6.0 if len(chars) > 14 else 10.0) * ease) * scale_k
        tw, th = _measure_spaced_text(draw, text, fnt, tracking)
        max_allow = card_w * 0.88
        if tw > max_allow and tw > 1:
            shrink = max_allow / tw
            px_sz = max(11, int(round(px_sz * shrink)))
            tracking = max(0.0, tracking * shrink)
            fnt = _load_font_cached(serif_path, px_sz)
            tw, th = _measure_spaced_text(draw, text, fnt, tracking)
        _draw_spaced_text(
            draw,
            cx,
            cy - th / 2.0,
            text,
            fnt,
            fill=(255, 255, 255, a),
            tracking_px=tracking,
            align="center",
            shadow_rgba=(10, 8, 18, int(a * 0.58)),
            shadow_offset=(0, max(1, int(round(3 * scale_k)))),
        )


def _draw_luxury_bars(
    overlay: Image.Image,
    x0: float,
    y_center: float,
    width: float,
    max_wave_h: float,
    heights: Optional[np.ndarray],
    t: float,
    scale_k: float,
) -> None:
    """72 根極細上下中軸對稱垂直音頻柱（鐘形曲線包絡、純白 0.80、左右線性透明度漸層淡出）。"""
    w_i = max(16, int(round(width)))
    h_i = max(16, int(round(max_wave_h)))
    layer = Image.new("RGBA", (w_i, h_i), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    mid_y = h_i / 2.0

    bar_count = 72
    max_bar_h = max(20.0, min(float(h_i - 2), 88.0 * scale_k))
    min_bar_h = max(2.0, 5.0 * scale_k)
    bar_w = max(1.2, 2.4 * scale_k)
    step = (w_i - bar_w) / max(1, bar_count - 1)

    bands: List[float] = []
    if heights is not None and len(heights) > 0:
        bands = np.clip(np.asarray(heights, dtype=np.float32) / 100.0, 0.0, 1.0).tolist()
    n_bands = max(1, len(bands))
    peak_all = max(bands) if bands else 0.78
    mean_all = (sum(bands) / n_bands) if bands else 0.52
    dyn_drive = min(1.0, max(0.55, peak_all * 0.65 + mean_all * 0.35))

    for i in range(bar_count):
        rel = i / float(bar_count - 1)
        dist_c = abs(rel - 0.5) * 2.0
        bell = math.exp(-((dist_c / 0.62) ** 2.0))
        # 每 3~5 根形成明顯交錯波峰與波谷起伏
        crest = abs(math.sin(i * 0.68 + t * 5.0)) ** 1.45
        sub_wave = 0.45 + 0.55 * abs(math.cos(i * 0.29 - t * 3.2))
        band_factor = 1.0
        if bands:
            start_b = min(n_bands - 1, int(n_bands * 0.06))
            span_b = max(1, n_bands - start_b)
            idx_f = start_b + min(1.0, dist_c * 0.90) * (span_b - 1)
            i0 = int(idx_f)
            i1 = min(n_bands - 1, i0 + 1)
            fr = idx_f - i0
            local = bands[i0] * (1.0 - fr) + bands[i1] * fr
            band_factor = 0.55 + 0.65 * min(1.0, local / max(0.25, peak_all))

        amp = min(1.0, (0.14 + 0.86 * crest * sub_wave) * dyn_drive * band_factor) * bell
        bh = max(min_bar_h, min_bar_h + (max_bar_h - min_bar_h) * amp)
        bx0 = i * step
        bx1 = bx0 + bar_w
        d.rounded_rectangle(
            (bx0, mid_y - bh / 2.0, bx1, mid_y + bh / 2.0),
            radius=max(1, int(round(bar_w))),
            fill=(255, 255, 255, 210),
        )

    # 左右兩端線性透明度漸層遮罩自然淡出（0..14% 淡入，86..100% 淡出至 0）
    arr = np.asarray(layer, dtype=np.uint8).copy()
    xs = np.linspace(0.0, 1.0, w_i, dtype=np.float32)
    mask_x = np.minimum(np.clip(xs / 0.14, 0.0, 1.0), np.clip((1.0 - xs) / 0.14, 0.0, 1.0))
    arr[:, :, 3] = (arr[:, :, 3].astype(np.float32) * mask_x[None, :]).astype(np.uint8)
    faded = Image.fromarray(arr)
    overlay.alpha_composite(faded, dest=(int(round(x0)), int(round(y_center - h_i / 2.0))))


def _draw_lyrics_roll(
    draw: ImageDraw.ImageDraw,
    box: Tuple[int, int, int, int],
    cues: List[Tuple[float, float, str, str]],
    t: float,
    scale_k: float,
    serif_path: str,
) -> None:
    if not cues:
        return
    x0, y0, x1, y1 = box
    box_h = y1 - y0
    if box_h < 24:
        return

    active_idx = 0
    for i, (s, _, _, _) in enumerate(cues):
        if t >= s:
            active_idx = i
        else:
            break

    smooth_idx = float(active_idx)
    if active_idx > 0:
        dt = t - cues[active_idx][0]
        if 0.0 <= dt < 0.42:
            p = dt / 0.42
            ease = 1.0 - (1.0 - p) ** 3
            smooth_idx = (active_idx - 1) + ease

    # 嚴格 5 行精簡聚焦（當前句 + 上 2 句 + 下 2 句），放大字級、行距 2.2 倍、下半部垂直置中
    cur_px = max(14, int(round(44 * scale_k)))
    row_h = max(20.0, cur_px * 2.15)
    center_y = y0 + box_h * 0.50
    cx = (x0 + x1) / 2.0
    f_cur = _load_font_cached(serif_path, cur_px)
    f_near = _load_font_cached(serif_path, max(11, int(round(34 * scale_k))))
    f_far = _load_font_cached(serif_path, max(10, int(round(30 * scale_k))))

    for idx, (_, _, raw_text, _) in enumerate(cues):
        delta = idx - smooth_idx
        if abs(delta) > 2.35:
            continue
        line_y = center_y + delta * row_h
        if line_y < y0 + 4 or line_y > y1 - 8:
            continue
        abs_d = abs(delta)
        is_cur = abs_d < 0.45
        if is_cur:
            op = 1.0
        elif abs_d <= 1.35:
            p_n = min(1.0, max(0.0, (abs_d - 0.45) / 0.55))
            op = 0.75 - p_n * 0.30
        elif abs_d <= 2.05:
            p_f = min(1.0, max(0.0, (abs_d - 1.35) / 0.65))
            op = 0.45 - p_f * 0.27
        else:
            p_o = min(1.0, max(0.0, (abs_d - 2.05) / 0.30))
            op = 0.18 * (1.0 - p_o)

        alpha = int(round(op * 255))
        if alpha <= 6:
            continue

        text = _clean_cjk_spaces(raw_text)
        fnt = f_cur if is_cur else (f_near if abs_d <= 1.35 else f_far)
        tracking = max(0.5, 1.5 * scale_k)
        _, th = _measure_spaced_text(draw, text, fnt, tracking)
        _draw_spaced_text(
            draw,
            cx,
            line_y - th / 2.0,
            text,
            fnt,
            fill=(255, 255, 255, alpha),
            tracking_px=tracking,
            align="center",
            shadow_rgba=(0, 0, 0, int(alpha * 0.45)) if is_cur else None,
            shadow_offset=(0, 1),
        )


def _render_luxury_card_preview(
    bg_rgb: Image.Image,
    pw: int,
    ph: int,
    t: float,
    total_sec: float,
    song_title: str,
    poster_subtitle: str,
    brand_left: str,
    brand_right: str,
    bpm: float,
    cues: List[Tuple[float, float, str, str]],
    heights: Optional[np.ndarray],
    enable_subtitles: bool,
    enable_wave: bool,
    serif_path: str,
    sans_path: str,
    progress_t: Optional[float] = None,
    brand_right_logo_path: str = "",
    bg_blur_px: float = 18.0,
    layer: Optional[Image.Image] = None,
) -> Image.Image:
    scale_k = min(pw / 1080.0, ph / 1920.0) if ph >= pw else (ph / 1080.0) * 0.56
    base = _make_blurred_backdrop(bg_rgb, pw, ph, scale_k, bg_blur_px=bg_blur_px)
    overlay = Image.new("RGBA", (pw, ph), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    # 嚴格 1080x1920 同心網格座標（橫式 16:9 時居中呈現，確保左右兩側完全對稱）
    if pw > ph:
        frame_w = int(round(972 * scale_k))
        fx0 = (pw - frame_w) // 2
        fx1 = fx0 + frame_w
    else:
        margin_side = int(round(54 * scale_k))
        fx0 = margin_side
        fx1 = pw - margin_side
    margin_v = int(round(140 * scale_k))
    fy0 = margin_v
    fy1 = ph - margin_v
    tick = max(4, int(round(12 * scale_k)))

    pad_in = int(round(42 * scale_k))
    cx0 = fx0 + pad_in  # x = 96 @1080w
    cx1 = fx1 - pad_in  # x = 984 @1080w
    content_w = max(60, cx1 - cx0)  # 888px @1080w

    # 1. 乾淨閉合的長方形外框＋內層半透明深色毛玻璃底框（rgba(10, 12, 18, 0.35)，四角直角收齊）
    frame_glass_fill = (10, 12, 18, 89)
    frame_col = (255, 255, 255, 56)
    draw.rectangle((fx0, fy0, fx1, fy1), fill=frame_glass_fill, outline=frame_col, width=1)
    if layer is not None:
        overlay.alpha_composite(layer)

    # 2. 頂部資訊列：垂直置中於 y = 105px，左右嚴格對齊 x = 96px 與 x = 984px（純文字無圓點）
    left_main, left_sub = _split_pipe(brand_left)
    if not left_main and not left_sub and bpm and bpm > 0:
        left_main = f"{int(round(bpm))} BPM"
    right_main, right_sub = _split_pipe(brand_right)
    top_left_txt = f"{left_main}  ·  {left_sub}" if (left_main and left_sub) else left_main
    top_right_txt = f"{right_main}  ·  {right_sub}" if (right_main and right_sub) else right_main

    top_cy = int(round(105 * scale_k))
    top_col = (255, 255, 255, 166)
    f_ltop = _load_font_cached(sans_path, max(9, int(round(22 * scale_k))))
    f_rtop = _load_font_cached(serif_path, max(10, int(round(22 * scale_k))))

    if top_left_txt:
        _, lh = _measure_spaced_text(draw, top_left_txt, f_ltop, tracking_px=2.2 * scale_k)
        _draw_spaced_text(draw, cx0, top_cy - lh / 2.0, top_left_txt, f_ltop, top_col, tracking_px=2.2 * scale_k)

    right_text_w = 0.0
    if top_right_txt:
        w_m, rh = _measure_spaced_text(draw, top_right_txt, f_rtop, tracking_px=2.4 * scale_k)
        right_text_w = w_m
        _draw_spaced_text(
            draw,
            cx1,
            top_cy - rh / 2.0,
            top_right_txt,
            f_rtop,
            top_col,
            tracking_px=2.4 * scale_k,
            align="right",
        )
    logo_img = _load_brand_logo_rgba(
        brand_right_logo_path,
        max_w=int(round(180 * scale_k)),
        max_h=int(round(42 * scale_k)),
    )
    if logo_img is not None:
        gap_x = int(round(12 * scale_k)) if right_text_w > 0 else 0
        lx = int(round(cx1 - right_text_w - gap_x - logo_img.width))
        ly = int(round(top_cy - logo_img.height / 2.0))
        lx = max(cx0, min(pw - logo_img.width, lx))
        ly = max(0, min(ph - logo_img.height, ly))
        overlay.alpha_composite(logo_img, dest=(lx, ly))

    # 3. 16:9 圓角主視覺視窗（x = 96..984 寬 888px，保留原始畫面不動，微邊框＋深色立體投影）
    card_w = content_w
    card_h = max(34, int(round(card_w * 9.0 / 16.0)))
    card_x = cx0
    card_y = fy0 + pad_in
    card_r = max(4, int(round(12 * scale_k)))

    sh_pad = max(10, int(round(24 * scale_k)))
    sh_yoff = max(4, int(round(12 * scale_k)))
    sh_layer = Image.new("RGBA", (card_w + sh_pad * 2, card_h + sh_pad * 2), (0, 0, 0, 0))
    sh_draw = ImageDraw.Draw(sh_layer)
    sh_draw.rounded_rectangle(
        (sh_pad, sh_pad, sh_pad + card_w - 1, sh_pad + card_h - 1),
        radius=card_r,
        fill=(0, 0, 0, 134),
    )
    sh_layer = sh_layer.filter(ImageFilter.GaussianBlur(radius=max(4.0, 13.0 * scale_k)))

    card_art = _contain_resize(bg_rgb, card_w, card_h).convert("RGBA")
    if layer is not None:
        card_art.alpha_composite(layer.crop((card_x, card_y, card_x + card_w, card_y + card_h)))
    base.alpha_composite(overlay)
    base.alpha_composite(sh_layer, dest=(card_x - sh_pad, card_y - sh_pad + sh_yoff))
    overlay = Image.new("RGBA", (pw, ph), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    mask = _rounded_rect_mask(card_w, card_h, card_r)
    base.paste(card_art, (card_x, card_y), mask)
    draw.rounded_rectangle(
        (card_x, card_y, card_x + card_w - 1, card_y + card_h - 1),
        radius=card_r,
        outline=(255, 255, 255, 38),
        width=1,
    )

    # 4. 動態歌詞舞台（位於 16:9 卡片內）
    if enable_subtitles and cues:
        _draw_kinetic_stage(
            overlay,
            (card_x, card_y, card_x + card_w, card_y + card_h),
            cues,
            t,
            scale_k,
            serif_path,
        )

    # 5. 極簡播放器 UI：歌名 + 充足留白 + 2px 純白進度條 + 24px 雙層平滑聲波（全部左右切齊 x = 96..984）
    cur_y = card_y + card_h + int(round(44 * scale_k))
    title_main, title_sub_pipe = _split_pipe(song_title)
    sub_txt = (poster_subtitle or "").strip() or title_sub_pipe

    if title_main:
        f_title = _load_font_cached(serif_path, max(14, int(round(46 * scale_k))))
        _draw_spaced_text(
            draw,
            pw / 2.0,
            cur_y,
            title_main,
            f_title,
            (255, 255, 255, 252),
            tracking_px=3.6 * scale_k,
            align="center",
            shadow_rgba=(0, 0, 0, 96),
            shadow_offset=(0, max(1, int(round(2 * scale_k)))),
        )
        cur_y += int(round(56 * scale_k))

    if sub_txt:
        f_sub = _load_font_cached(sans_path, max(9, int(round(20 * scale_k))))
        _draw_spaced_text(
            draw,
            pw / 2.0,
            cur_y,
            sub_txt,
            f_sub,
            (255, 255, 255, 140),
            tracking_px=2.2 * scale_k,
            align="center",
        )
        cur_y += int(round(28 * scale_k))

    # 極簡 2px 純白進度條 + 純白小圓點 + 時間碼（與歌名拉開充足呼吸間距）
    prog_y = cur_y + int(round(36 * scale_k))
    prog_x0 = cx0
    prog_x1 = cx1
    pb_dur = max(1.0, float(total_sec))
    pb_t = float(t) if progress_t is None else max(0.0, min(pb_dur, float(progress_t)))
    ratio = max(0.0, min(1.0, pb_t / pb_dur))
    prog_x = prog_x0 + (prog_x1 - prog_x0) * ratio
    line_h = max(1.5, 2.0 * scale_k)
    r_bar = max(1, int(round(line_h)))
    draw.rounded_rectangle(
        (prog_x0, prog_y - line_h / 2.0, prog_x1, prog_y + line_h / 2.0),
        radius=r_bar,
        fill=(255, 255, 255, 56),
    )
    if prog_x > prog_x0 + 1:
        draw.rounded_rectangle(
            (prog_x0, prog_y - line_h / 2.0, prog_x, prog_y + line_h / 2.0),
            radius=r_bar,
            fill=(255, 255, 255, 255),
        )
    thumb_r = max(2.5, 4.5 * scale_k)
    draw.ellipse(
        (prog_x - thumb_r, prog_y - thumb_r, prog_x + thumb_r, prog_y + thumb_r),
        fill=(255, 255, 255, 255),
    )

    f_clk = _load_font_cached(sans_path, max(8, int(round(15 * scale_k))))
    clk_y = prog_y + int(round(10 * scale_k))
    _draw_spaced_text(draw, prog_x0, clk_y, _format_clock(pb_t), f_clk, (255, 255, 255, 134), tracking_px=1.0 * scale_k)
    _draw_spaced_text(
        draw, prog_x1, clk_y, _format_clock(pb_dur), f_clk, (255, 255, 255, 134), tracking_px=1.0 * scale_k, align="right"
    )
    cur_y = clk_y + int(round(26 * scale_k))

    # 72 根極細對稱垂直音頻柱（振幅放大 2.5 倍＋波峰波谷律動，左右嚴格切齊 x = 96..984）
    if enable_wave:
        wave_h = max(24.0, 92.0 * scale_k)
        _draw_luxury_bars(overlay, prog_x0, cur_y + wave_h * 0.5, float(content_w), wave_h, heights, t, scale_k)
        cur_y += int(round(wave_h + 12 * scale_k))

    # 6. 下半部 5 行精簡聚焦滾動歌詞區（行距 2.2 倍，上下保留大留白）
    roll_y1 = fy1 - int(round(90 * scale_k))
    if enable_subtitles and cues and (roll_y1 - cur_y) > 24:
        _draw_lyrics_roll(
            draw,
            (cx0, cur_y, cx1, roll_y1),
            cues,
            t,
            scale_k,
            serif_path,
        )

    base.alpha_composite(overlay)
    return base.convert("RGB")


def _render_editorial_poster_preview(
    bg_rgb: Image.Image,
    pw: int,
    ph: int,
    t: float,
    song_title: str,
    poster_subtitle: str,
    brand_left: str,
    brand_right: str,
    cues: List[Tuple[float, float, str, str]],
    heights: Optional[np.ndarray],
    enable_subtitles: bool,
    enable_wave: bool,
    serif_path: str,
    brand_right_logo_path: str = "",
    layer: Optional[Image.Image] = None,
) -> Image.Image:
    is_portrait = ph > pw
    scale_k = min(pw, ph) / 1080.0
    base = _cover_crop_resize(bg_rgb, pw, ph).convert("RGBA")
    overlay = Image.new("RGBA", (pw, ph), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    # 輕柔底部透光霧（保證白字與絲線在亮背景也清晰）
    mist_y0 = int(round(ph * 0.54))
    mist_h = max(1, ph - mist_y0)
    grad = np.linspace(0.0, 1.0, mist_h, dtype=np.float32)
    alpha_col = (np.sin(grad * math.pi) * 48.0).astype(np.uint8)
    mist_arr = np.zeros((mist_h, pw, 4), dtype=np.uint8)
    mist_arr[:, :, 0] = 28
    mist_arr[:, :, 1] = 24
    mist_arr[:, :, 2] = 38
    mist_arr[:, :, 3] = alpha_col[:, None]
    base.alpha_composite(Image.fromarray(mist_arr), dest=(0, mist_y0))
    if layer is not None:
        base.alpha_composite(layer)

    # 左上直排品牌 + 右上英文品牌
    b_left = (brand_left or "").split("||")[0].strip()
    b_right = (brand_right or "").split("||")[0].strip()
    if b_left:
        f_bl = _load_font_cached(serif_path, max(12, int(round(42 * scale_k))))
        vx = int(round(pw * (0.052 if is_portrait else 0.038)))
        vy = int(round(ph * (0.060 if is_portrait else 0.068)))
        step_y = max(14, int(round(48 * scale_k)))
        for ch in b_left:
            ch_fnt = _pick_font_for_char(ch, f_bl)
            draw.text((vx, vy + 2), ch, font=ch_fnt, fill=(38, 22, 42, 85))
            draw.text((vx, vy), ch, font=ch_fnt, fill=(255, 255, 255, 246))
            vy += step_y

    rx = int(round(pw * (0.950 if is_portrait else 0.958)))
    ry = int(round(ph * (0.054 if is_portrait else 0.062)))
    br_text_w = 0.0
    if b_right:
        f_br = _load_font_cached(serif_path, max(12, int(round(40 * scale_k))))
        br_text_w, _ = _measure_spaced_text(draw, b_right, f_br, tracking_px=1.6 * scale_k)
        _draw_spaced_text(
            draw,
            rx,
            ry,
            b_right,
            f_br,
            (255, 255, 255, 244),
            tracking_px=1.6 * scale_k,
            align="right",
            shadow_rgba=(38, 22, 42, 85),
            shadow_offset=(0, 2),
        )
    logo_img = _load_brand_logo_rgba(
        brand_right_logo_path,
        max_w=int(round(240 * scale_k)),
        max_h=int(round(58 * scale_k)),
    )
    if logo_img is not None:
        gap_x = int(round(12 * scale_k)) if br_text_w > 0 else 0
        lx = int(round(rx - br_text_w - gap_x - logo_img.width))
        ly = ry + max(0, (int(round(44 * scale_k)) - logo_img.height) // 2) if br_text_w > 0 else ry
        lx = max(0, min(pw - logo_img.width, lx))
        ly = max(0, min(ph - logo_img.height, ly))
        overlay.alpha_composite(logo_img, dest=(lx, ly))

    # 中心襯線大標 + 副標
    title_main, title_sub_pipe = _split_pipe(song_title)
    sub_txt = (poster_subtitle or "").strip() or title_sub_pipe
    ty = int(round(ph * (0.565 if is_portrait else 0.595)))
    if title_main:
        f_main = _load_font_cached(serif_path, max(18, int(round((78 if is_portrait else 84) * scale_k))))
        _draw_spaced_text(
            draw,
            pw / 2.0,
            ty,
            title_main,
            f_main,
            (255, 255, 255, 255),
            tracking_px=5.0 * scale_k,
            align="center",
            shadow_rgba=(36, 20, 42, 108),
            shadow_offset=(0, max(2, int(round(3 * scale_k)))),
        )
        ty += int(round((96 if is_portrait else 102) * scale_k))
    if sub_txt:
        f_sub = _load_font_cached(serif_path, max(11, int(round((30 if is_portrait else 32) * scale_k))))
        _draw_spaced_text(
            draw,
            pw / 2.0,
            ty,
            sub_txt,
            f_sub,
            (255, 255, 255, 240),
            tracking_px=2.0 * scale_k,
            align="center",
            shadow_rgba=(36, 20, 42, 92),
            shadow_offset=(0, 2),
        )

    # 紡錘絲線對稱聲浪
    if enable_wave:
        wy = int(round(ph * (0.735 if is_portrait else 0.785)))
        margin_x = pw * 0.07
        span_w = pw - margin_x * 2.0
        max_amp = max(12.0, (52.0 if is_portrait else 58.0) * scale_k)
        bands = (
            np.clip(np.asarray(heights, dtype=np.float32) / 100.0, 0.0, 1.0).tolist()
            if (heights is not None and len(heights) > 0)
            else []
        )
        n_bands = max(1, len(bands))
        peak_e = max(bands) if bands else 0.4
        mean_e = (sum(bands) / n_bands) if bands else 0.28

        top_pts: List[Tuple[float, float]] = []
        bot_pts: List[Tuple[float, float]] = []
        num_pts = 84
        for i in range(num_pts + 1):
            rel_x = i / float(num_pts)
            x = margin_x + rel_x * span_w
            dist_c = abs(rel_x - 0.5) * 2.0
            taper = math.exp(-((dist_c / 0.72) ** 2.8))
            if bands and taper > 0.01:
                start_b = min(n_bands - 1, int(n_bands * 0.12))
                usable = max(1, n_bands - start_b)
                b_pos = start_b + min(1.0, dist_c * 1.25) * (usable - 1)
                i0 = int(b_pos)
                i1 = min(n_bands - 1, i0 + 1)
                fr = b_pos - i0
                local_e = bands[i0] * (1.0 - fr) + bands[i1] * fr
                base_e = local_e * 0.62 + (peak_e * 0.55 + mean_e * 0.45) * 0.38
                carrier = 0.42 + 0.58 * abs(math.sin(rel_x * 64.0 + t * 7.5 + i * 0.35))
                energy = base_e * carrier
            else:
                energy = (0.28 + 0.22 * math.sin(rel_x * 42.0 + t * 5.0)) * taper
            amp = max(0.0, energy * max_amp * taper)
            top_pts.append((x, wy - amp))
            bot_pts.append((x, wy + amp))

        sw = max(1, int(round(2.0 * scale_k)))
        draw.line((margin_x, wy, pw - margin_x, wy), fill=(255, 255, 255, 190), width=max(1, int(round(1.4 * scale_k))))
        draw.line(top_pts, fill=(255, 255, 255, 240), width=sw)
        draw.line(bot_pts, fill=(255, 255, 255, 228), width=sw)

    # 底部日系襯線字幕
    if enable_subtitles and cues:
        active = None
        for c in cues:
            if c[0] <= t < c[1]:
                active = c
                break
        if active is not None:
            s, e, main_t, sub_t = active
            a_in = min(1.0, max(0.0, (t - s) / 0.24))
            a_out = min(1.0, max(0.0, (e - t) / 0.24))
            alpha = int(round(min(a_in, a_out) * 255))
            if alpha > 8:
                sy = int(round(ph * (0.790 if is_portrait else 0.840)))
                f_s1 = _load_font_cached(serif_path, max(12, int(round(36 * scale_k))))
                _draw_spaced_text(
                    draw,
                    pw / 2.0,
                    sy,
                    main_t,
                    f_s1,
                    (255, 255, 255, alpha),
                    tracking_px=2.6 * scale_k,
                    align="center",
                    shadow_rgba=(32, 20, 38, int(alpha * 0.42)),
                    shadow_offset=(0, 2),
                )
                if sub_t:
                    f_s2 = _load_font_cached(serif_path, max(10, int(round(23 * scale_k))))
                    _draw_spaced_text(
                        draw,
                        pw / 2.0,
                        sy + int(round(44 * scale_k)),
                        sub_t,
                        f_s2,
                        (255, 255, 255, int(alpha * 0.90)),
                        tracking_px=1.2 * scale_k,
                        align="center",
                        shadow_rgba=(32, 20, 38, int(alpha * 0.36)),
                        shadow_offset=(0, 1),
                    )

    base.alpha_composite(overlay)
    return base.convert("RGB")


def render_remotion_live_preview(
    bg_image: Image.Image,
    pw: int,
    ph: int,
    t: float,
    total_sec: float,
    template: str = "luxury_card",
    font_choice: str = "shippori_mincho",
    song_title: str = "",
    poster_subtitle: str = "",
    brand_left: str = "",
    brand_right: str = "",
    bpm: float = 0.0,
    subtitles: Optional[Sequence[Any]] = None,
    wave_heights: Optional[np.ndarray] = None,
    enable_subtitles: bool = True,
    enable_wave: bool = True,
    progress_t: Optional[float] = None,
    brand_right_logo_path: str = "",
    bg_blur_px: float = 18.0,
    layer: Optional[Image.Image] = None,
) -> Image.Image:
    """
    即時渲染單幀 Remotion 商業排版預覽圖（RGB PIL.Image）。
    供 `PreviewMixin.update_live_preview()` 於主預覽畫布 30fps 直接顯示。
    """
    bg_rgb = bg_image.convert("RGB") if bg_image.mode != "RGB" else bg_image
    serif_path, sans_path = _resolve_remotion_preview_fonts(font_choice)
    cues = _extract_subtitle_cues(subtitles or [])
    tpl_key = str(template or "luxury_card").strip().lower()

    if "poster" in tpl_key or "海報" in tpl_key:
        return _render_editorial_poster_preview(
            bg_rgb=bg_rgb,
            pw=pw,
            ph=ph,
            t=t,
            song_title=song_title,
            poster_subtitle=poster_subtitle,
            brand_left=brand_left,
            brand_right=brand_right,
            cues=cues,
            heights=wave_heights,
            enable_subtitles=enable_subtitles,
            enable_wave=enable_wave,
            serif_path=serif_path,
            brand_right_logo_path=brand_right_logo_path,
            layer=layer,
        )

    return _render_luxury_card_preview(
        bg_rgb=bg_rgb,
        pw=pw,
        ph=ph,
        t=t,
        total_sec=total_sec,
        song_title=song_title,
        poster_subtitle=poster_subtitle,
        brand_left=brand_left,
        brand_right=brand_right,
        bpm=bpm,
        cues=cues,
        heights=wave_heights,
        enable_subtitles=enable_subtitles,
        enable_wave=enable_wave,
        serif_path=serif_path,
        sans_path=sans_path,
        progress_t=progress_t,
        brand_right_logo_path=brand_right_logo_path,
        bg_blur_px=bg_blur_px,
        layer=layer,
    )
