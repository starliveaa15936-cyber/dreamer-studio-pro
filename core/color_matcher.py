# -*- coding: utf-8 -*-
"""
Dreamer Studio Pro — 背景圖自動取色與主題配色推薦引擎（純 NumPy + Pillow，零外部依賴）。
分析背景圖的飽和度加權主色調與雙色冷暖對比，自動推薦 COLOR_THEMES 中視覺最和諧的雙色漸層主題。
"""

import colorsys
import os
from typing import Dict, Optional, Tuple, Union

import numpy as np
from PIL import Image

from core.config import normalize_color_key

# 與 mv_renderer.COLOR_THEMES 一致的 8 套主題基準 RGB（用於 HSV 視覺和諧配對）
_THEME_PALETTE: Dict[str, Tuple[Tuple[int, int, int], Tuple[int, int, int]]] = {
    "純淨亮白": ((255, 255, 255), (199, 210, 254)),
    "霓虹電光藍": ((0, 243, 255), (99, 102, 241)),
    "賽博藍粉": ((34, 211, 238), (244, 114, 182)),
    "夢幻霓紫": ((192, 132, 252), (244, 114, 182)),
    "翡翠極光綠": ((52, 211, 153), (34, 211, 238)),
    "烈陽璀璨金": ((251, 191, 36), (251, 113, 133)),
    "櫻花柔粉": ((251, 207, 232), (244, 114, 182)),
    "冰川銀藍": ((224, 242, 254), (96, 165, 250)),
}


def _load_rgb_image(img_or_path: Union[str, Image.Image]) -> Optional[Image.Image]:
    if isinstance(img_or_path, Image.Image):
        return img_or_path.convert("RGB")
    path = str(img_or_path or "").strip()
    if not path or not os.path.exists(path):
        return None
    if path.lower().endswith((".mp4", ".mov", ".avi", ".mkv", ".webm")):
        try:
            try:
                from moviepy import VideoFileClip
            except ImportError:
                from moviepy.editor import VideoFileClip
            vc = VideoFileClip(path)
            try:
                arr = vc.get_frame(min(0.5, float(vc.duration or 0.0) * 0.2))
            finally:
                vc.close()
            return Image.fromarray(arr).convert("RGB")
        except Exception:
            return None
    try:
        with Image.open(path) as im:
            return im.convert("RGB")
    except Exception:
        return None


def _rgb_array_to_hsv(arr_rgb: np.ndarray) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """向量化 RGB (0..255) -> HSV (0..1)。"""
    rf = arr_rgb[:, :, 0].astype(np.float32) / 255.0
    gf = arr_rgb[:, :, 1].astype(np.float32) / 255.0
    bf = arr_rgb[:, :, 2].astype(np.float32) / 255.0

    cmax = np.maximum(np.maximum(rf, gf), bf)
    cmin = np.minimum(np.minimum(rf, gf), bf)
    delta = cmax - cmin

    h = np.zeros_like(cmax)
    nz = delta > 1e-5
    r_m = nz & (cmax == rf)
    g_m = nz & (cmax == gf) & (~r_m)
    b_m = nz & (~r_m) & (~g_m)

    h[r_m] = (((gf[r_m] - bf[r_m]) / delta[r_m]) % 6.0) / 6.0
    h[g_m] = (((bf[g_m] - rf[g_m]) / delta[g_m]) + 2.0) / 6.0
    h[b_m] = (((rf[b_m] - gf[b_m]) / delta[b_m]) + 4.0) / 6.0

    s = np.where(cmax > 1e-5, delta / np.maximum(cmax, 1e-5), 0.0)
    v = cmax
    return h, s, v


def suggest_theme_from_image(img_or_path: Union[str, Image.Image]) -> Dict[str, object]:
    """
    從背景圖片或影片首幀擷取飽和度加權主色，推薦最搭的 COLOR_THEMES 主題：
    回傳 {
        "theme_label": "賽博藍粉",
        "theme_key": "cyber_blue_pink",
        "dominant_rgb": (r, g, b),
        "reason": "簡短繁中推薦原因",
    }
    """
    im = _load_rgb_image(img_or_path)
    if im is None:
        return {
            "theme_label": "霓虹電光藍",
            "theme_key": "electric_blue",
            "dominant_rgb": (0, 243, 255),
            "reason": "使用預設電光藍主題",
        }

    small = im.resize((64, 64), Image.Resampling.BILINEAR)
    arr = np.asarray(small, dtype=np.uint8)
    h, s, v = _rgb_array_to_hsv(arr)

    # 過濾掉死黑暗影與純白過曝噪點
    usable = (v >= 0.14) & ~((v >= 0.96) & (s <= 0.06))
    if not np.any(usable):
        usable = np.ones_like(v, dtype=bool)

    hu = h[usable]
    su = s[usable]
    vu = v[usable]

    # 飽和度加權計算主色（讓畫面的視覺焦點色脫穎而出）
    weights = ((su ** 1.35) + 0.06) * (0.35 + 0.65 * vu)
    w_sum = float(np.sum(weights)) or 1.0

    mean_s = float(np.sum(su * weights) / w_sum)
    mean_v = float(np.sum(vu * weights) / w_sum)

    # 圓形加權平均色相（避免紅色 0.0 與 1.0 跨界平均出錯）
    ang = hu * (2.0 * np.pi)
    sin_m = float(np.sum(np.sin(ang) * weights) / w_sum)
    cos_m = float(np.sum(np.cos(ang) * weights) / w_sum)
    dom_h = (float(np.arctan2(sin_m, cos_m)) / (2.0 * np.pi)) % 1.0

    r_f, g_f, b_f = colorsys.hsv_to_rgb(dom_h, min(1.0, max(0.0, mean_s)), min(1.0, max(0.15, mean_v)))
    dom_rgb = (int(round(r_f * 255)), int(round(g_f * 255)), int(round(b_f * 255)))

    # 1. 極低飽和（黑白／銀灰／極簡暗調背景）
    if mean_s < 0.16:
        # 若略偏冷藍調選冰川銀藍，否則純淨亮白
        if mean_s >= 0.08 and 0.50 <= dom_h <= 0.68:
            label = "冰川銀藍"
            reason = "背景偏冷調銀灰，搭配冰川銀藍最協調"
        else:
            label = "純淨亮白"
            reason = "背景偏黑白極簡調性，搭配純淨亮白最俐落"
        return {
            "theme_label": label,
            "theme_key": normalize_color_key(label),
            "dominant_rgb": dom_rgb,
            "reason": reason,
        }

    # 2. 偵測賽博雙色對比（同時存在明顯青藍 + 粉紫高飽和像素）
    vivid = (su >= 0.35) & (vu >= 0.25)
    if np.count_nonzero(vivid) >= 40:
        hv = hu[vivid]
        has_cyan = float(np.mean((hv >= 0.46) & (hv <= 0.62)))
        has_magenta = float(np.mean((hv >= 0.78) | (hv <= 0.02)))
        if has_cyan >= 0.18 and has_magenta >= 0.16:
            label = "賽博藍粉"
            return {
                "theme_label": label,
                "theme_key": normalize_color_key(label),
                "dominant_rgb": dom_rgb,
                "reason": "偵測到青藍＋霓粉雙色視覺張力，推薦賽博藍粉",
            }

    # 3. 依主色相 + 飽和度/明度與 7 套彩色主題計算距離
    best_label = "霓虹電光藍"
    best_score = 1e9
    for label, (c1, c2) in _THEME_PALETTE.items():
        if label == "純淨亮白":
            continue
        th1, ts1, tv1 = colorsys.rgb_to_hsv(c1[0] / 255.0, c1[1] / 255.0, c1[2] / 255.0)
        th2, ts2, tv2 = colorsys.rgb_to_hsv(c2[0] / 255.0, c2[1] / 255.0, c2[2] / 255.0)

        def _hdist(a: float, b: float) -> float:
            d = abs(a - b)
            return min(d, 1.0 - d)

        # 取主色或副色較接近的色相距離（主色權重更高）
        hd = min(_hdist(dom_h, th1), _hdist(dom_h, th2) * 1.15)
        sd = abs(mean_s - ts1) * 0.22
        vd = abs(mean_v - tv1) * 0.12
        # 冰川銀藍偏向低～中飽和冷色；櫻花柔粉偏向柔和亮粉
        if label == "冰川銀藍" and mean_s > 0.55:
            sd += 0.18
        if label == "櫻花柔粉" and mean_v < 0.45:
            vd += 0.12
        score = hd * 2.2 + sd + vd
        if score < best_score:
            best_score = score
            best_label = label

    reason_map = {
        "烈陽璀璨金": "背景偏暖金／橘紅系，搭配烈陽璀璨金更有張力",
        "翡翠極光綠": "背景偏青綠／森林系，搭配翡翠極光綠最自然",
        "夢幻霓紫": "背景偏紫羅蘭／夜空系，搭配夢幻霓紫最有氛圍",
        "櫻花柔粉": "背景偏粉紅／暖柔調性，搭配櫻花柔粉最和諧",
        "冰川銀藍": "背景偏冷冽銀藍／低飽和藍，搭配冰川銀藍最耐看",
        "賽博藍粉": "背景偏霓虹高對比色調，搭配賽博藍粉最吸睛",
        "霓虹電光藍": "背景偏深藍／科技電光系，搭配霓虹電光藍最合拍",
    }
    return {
        "theme_label": best_label,
        "theme_key": normalize_color_key(best_label),
        "dominant_rgb": dom_rgb,
        "reason": reason_map.get(best_label, f"依背景主色自動配對「{best_label}」"),
    }
