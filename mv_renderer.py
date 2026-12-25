import ctypes
import math
import os
import subprocess
import sys
import tempfile
import time
import uuid
from collections import OrderedDict
from typing import Dict, List, Optional, Tuple

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

# sounddevice 延遲載入：避免開程式當下初始化 PortAudio 列舉藍牙／USB 音效裝置造成 1~8 秒卡頓
sd = None
HAS_SD: Optional[bool] = None


def _ensure_sounddevice():
    global sd, HAS_SD
    if HAS_SD is None:
        try:
            import sounddevice as _sd
            sd = _sd
            HAS_SD = True
        except Exception:
            sd = None
            HAS_SD = False
    return sd if HAS_SD else None

from core.config import (
    key_to_label,
    normalize_bg_motion_key,
    normalize_ending_effect_key,
    normalize_particle_style_key,
    normalize_short_cta_style_key,
    normalize_short_cta_timing_key,
    normalize_storyboard_transition_key,
    normalize_sub_backdrop_key,
    normalize_subtitle_effect_key,
    normalize_wave_style_key,
)
from core.lyric_layouts import LAYOUTS, draw as draw_lyric_layout
from core.lyrics_ops import strip_climax_marker as _strip_climax_marker
from lyrics_aligner import get_ffmpeg_exe, split_bilingual


# 主題色彩系統：包含主色、漸層副色、發光暈色
COLOR_THEMES: Dict[str, Dict[str, Tuple[int, int, int]]] = {
    "純淨亮白": {"primary": (255, 255, 255), "secondary": (199, 210, 254), "glow": (129, 140, 248)},
    "霓虹電光藍": {"primary": (0, 243, 255), "secondary": (99, 102, 241), "glow": (0, 210, 255)},
    "賽博藍粉": {"primary": (34, 211, 238), "secondary": (244, 114, 182), "glow": (236, 72, 153)},
    "夢幻霓紫": {"primary": (192, 132, 252), "secondary": (244, 114, 182), "glow": (168, 85, 247)},
    "翡翠極光綠": {"primary": (52, 211, 153), "secondary": (34, 211, 238), "glow": (16, 185, 129)},
    "烈陽璀璨金": {"primary": (251, 191, 36), "secondary": (251, 113, 133), "glow": (245, 158, 11)},
    "櫻花柔粉": {"primary": (251, 207, 232), "secondary": (244, 114, 182), "glow": (236, 72, 153)},
    "冰川銀藍": {"primary": (224, 242, 254), "secondary": (96, 165, 250), "glow": (56, 189, 248)},
}

# 向後相容的單色映射表
COLOR_MAP: Dict[str, Tuple[int, int, int]] = {
    k: v["primary"] for k, v in COLOR_THEMES.items()
}

ASPECT_PRESETS: Dict[str, Tuple[int, int]] = {
    "16:9 橫式 (1920x1080)": (1920, 1080),
    "9:16 直式 (1080x1920)": (1080, 1920),
    "1:1 方形 (1080x1080)": (1080, 1080),
}

WAVE_STYLES = [
    "對稱霓虹光柱",
    "絲綢霓虹雙波",
    "圍繞 CD 環形聲浪",
    "底部頻譜柱形圖",
    "經典水平聲浪",
    "極細紡錘白絲線",
]

SUBTITLE_EFFECTS = [
    "柔光淡入淡出 (整句)",
    "卡拉OK 逐字掃光",
    "上下句滾動預告",
    "逐字打擊跳出",
    "Apple Music 多行滾動",
    "💥 彈性跳字 (短影音爆款)",
    "🔥 逐字高亮跳動 (TikTok爆款)",
    "🖋️ 直書詩句 (由右至左)",
    "🅰️ 滿版大字",
    "⌨️ 打字機",
]

SUBTITLE_BACKDROPS = [
    "無底框 (純淨柔光)",
    "✨ 日系無邊柔光 (無黑框)",
    "微霧膠囊底框",
    "電影漸層底條",
]

BG_MOTION_STYLES = [
    "呼吸微縮放 (推薦)",
    "節拍低音律動 (重拍微震)",
    "電影慢搖鏡頭 (循環運鏡)",
    "微光星塵漂浮 (呼吸＋光點)",
    "靜止 (無動態)",
]

ENDING_EFFECTS = [
    "無 (自然淡出)",
    "📺 CRT 電視關機 (0.45s)",
    "🌀 中心漩渦坍縮 (0.60s)",
]

SHORT_CTA_STYLES = [
    "🔴 YouTube 經典紅白",
    "✨ 霓虹毛玻璃",
    "🌟 極簡懸浮發光",
]

SHORT_CTA_TIMINGS = [
    "僅在結尾提示 (最後 4 秒)",
    "週期柔順滑入",
    "全程常駐",
]

PARTICLE_STYLES = [
    "無粒子",
    "❄️ 飄雪微光",
    "🔥 熾熱火星 (重拍加速)",
    "🌸 櫻花飄瓣",
    "✨ 電影光斑 (節拍呼吸)",
]

STORYBOARD_TRANSITIONS = [
    "柔和淡入淡出",
    "⚡ 閃白卡點切鏡",
    "🌈 稜鏡色差閃白",
    "🔍 動感縮放轉場",
    "🎞️ 橫移推鏡轉場",
]

CD_SIZE_MAP = {
    "精巧 (160px)": 160,
    "標準 (200px)": 200,
    "大唱片 (260px)": 260,
}

# 一鍵視覺風格模板
BUILT_IN_PRESETS: Dict[str, Dict] = {
    "🌌 霓虹夜景 MV": {
        "aspect_ratio": "16:9 橫式 (1920x1080)",
        "wave_style": "對稱霓虹光柱",
        "wave_color": "賽博藍粉",
        "font_size": "50 (標準)",
        "subtitle_effect": "卡拉OK 逐字掃光",
        "sub_backdrop": "無底框 (純淨柔光)",
        "enable_glow": True,
        "enable_cd": True,
        "cd_size_label": "標準 (200px)",
        "enable_wave": True,
        "enable_pb": True,
        "bg_dim": 22,
        "bg_blur": 0,
        "enable_scrim": True,
        "enable_vignette": True,
        "cd_offset_x": "0 (預設)",
        "cd_offset_y": "0 (預設)",
        "wave_offset_y": "0 (預設)",
        "pb_offset_x": "0 (預設)",
        "pb_offset_y": "0 (預設)",
        "sub_offset_x": "0 (預設)",
        "sub_offset_y": "0 (預設)",
    },
    "💿 復古暖金黑膠": {
        "aspect_ratio": "16:9 橫式 (1920x1080)",
        "wave_style": "圍繞 CD 環形聲浪",
        "wave_color": "烈陽璀璨金",
        "font_size": "48 (標準)",
        "subtitle_effect": "柔光淡入淡出 (整句)",
        "sub_backdrop": "無底框 (純淨柔光)",
        "enable_glow": True,
        "enable_cd": True,
        "cd_size_label": "大唱片 (260px)",
        "enable_wave": True,
        "enable_pb": True,
        "bg_dim": 28,
        "bg_blur": 3,
        "enable_scrim": True,
        "enable_vignette": True,
        "cd_offset_x": "0 (預設)",
        "cd_offset_y": "0 (預設)",
        "wave_offset_y": "0 (預設)",
        "pb_offset_x": "0 (預設)",
        "pb_offset_y": "0 (預設)",
        "sub_offset_x": "0 (預設)",
        "sub_offset_y": "0 (預設)",
    },
    "🎬 極簡電影字幕": {
        "aspect_ratio": "16:9 橫式 (1920x1080)",
        "wave_style": "經典水平聲浪",
        "wave_color": "純淨亮白",
        "font_size": "48 (標準)",
        "subtitle_effect": "上下句滾動預告",
        "sub_backdrop": "電影漸層底條",
        "enable_glow": True,
        "enable_cd": False,
        "cd_size_label": "標準 (200px)",
        "enable_wave": False,
        "enable_pb": True,
        "bg_dim": 18,
        "bg_blur": 0,
        "enable_scrim": True,
        "enable_vignette": True,
        "cd_offset_x": "0 (預設)",
        "cd_offset_y": "0 (預設)",
        "wave_offset_y": "0 (預設)",
        "pb_offset_x": "0 (預設)",
        "pb_offset_y": "0 (預設)",
        "sub_offset_x": "0 (預設)",
        "sub_offset_y": "0 (預設)",
    },
    "📱 短影音爆款直式": {
        "aspect_ratio": "9:16 直式 (1080x1920)",
        "wave_style": "底部頻譜柱形圖",
        "wave_color": "夢幻霓紫",
        "font_size": "56 (大)",
        "subtitle_effect": "卡拉OK 逐字掃光",
        "sub_backdrop": "微霧膠囊底框",
        "enable_glow": True,
        "enable_cd": True,
        "cd_size_label": "大唱片 (260px)",
        "enable_wave": True,
        "enable_pb": True,
        "bg_dim": 24,
        "bg_blur": 2,
        "enable_scrim": True,
        "enable_vignette": True,
        "enable_letterbox": False,
        "enable_intro_card": True,
        "enable_kinetic_chorus": True,
        "bg_motion": "呼吸微縮放 (推薦)",
        "cd_offset_x": "0 (預設)",
        "cd_offset_y": "0 (預設)",
        "wave_offset_y": "0 (預設)",
        "pb_offset_x": "0 (預設)",
        "pb_offset_y": "0 (預設)",
        "sub_offset_x": "0 (預設)",
        "sub_offset_y": "0 (預設)",
    },
    "🎥 2.35:1 寬銀幕電影": {
        "aspect_ratio": "16:9 橫式 (1920x1080)",
        "wave_style": "絲綢霓虹雙波",
        "wave_color": "冰川銀藍",
        "font_size": "50 (標準)",
        "subtitle_effect": "Apple Music 多行滾動",
        "sub_backdrop": "無底框 (純淨柔光)",
        "enable_glow": True,
        "enable_cd": False,
        "cd_size_label": "標準 (200px)",
        "enable_wave": False,
        "enable_pb": False,
        "bg_dim": 20,
        "bg_blur": 0,
        "bg_motion": "電影慢搖鏡頭 (循環運鏡)",
        "enable_scrim": True,
        "enable_vignette": True,
        "enable_letterbox": True,
        "enable_intro_card": True,
        "enable_kinetic_chorus": True,
        "cd_offset_x": "0 (預設)",
        "cd_offset_y": "0 (預設)",
        "wave_offset_y": "0 (預設)",
        "pb_offset_x": "0 (預設)",
        "pb_offset_y": "0 (預設)",
        "sub_offset_x": "0 (預設)",
        "sub_offset_y": "0 (預設)",
    },
    "⚔️ 史詩戰歌熱血": {
        "aspect_ratio": "16:9 橫式 (1920x1080)",
        "wave_style": "圍繞 CD 環形聲浪",
        "wave_color": "烈陽璀璨金",
        "font_size": "56 (大)",
        "subtitle_effect": "卡拉OK 逐字掃光",
        "sub_backdrop": "電影漸層底條",
        "enable_glow": True,
        "enable_cd": True,
        "cd_size_label": "大唱片 (260px)",
        "enable_wave": True,
        "enable_pb": True,
        "bg_dim": 24,
        "bg_blur": 0,
        "bg_motion": "節拍低音律動 (重拍微震)",
        "enable_scrim": True,
        "enable_vignette": True,
        "enable_letterbox": False,
        "enable_intro_card": True,
        "enable_kinetic_chorus": True,
        "cd_offset_x": "0 (預設)",
        "cd_offset_y": "0 (預設)",
        "wave_offset_y": "0 (預設)",
        "pb_offset_x": "0 (預設)",
        "pb_offset_y": "0 (預設)",
        "sub_offset_x": "0 (預設)",
        "sub_offset_y": "0 (預設)",
    },
    "🌸 純淨抒情滾動": {
        "aspect_ratio": "16:9 橫式 (1920x1080)",
        "wave_style": "絲綢霓虹雙波",
        "wave_color": "櫻花柔粉",
        "font_size": "50 (標準)",
        "subtitle_effect": "Apple Music 多行滾動",
        "sub_backdrop": "微霧膠囊底框",
        "enable_glow": True,
        "enable_cd": False,
        "cd_size_label": "精巧 (160px)",
        "enable_wave": True,
        "enable_pb": True,
        "bg_dim": 18,
        "bg_blur": 2,
        "bg_motion": "微光星塵漂浮 (呼吸＋光點)",
        "enable_scrim": True,
        "enable_vignette": True,
        "enable_letterbox": False,
        "enable_intro_card": True,
        "enable_kinetic_chorus": True,
        "cd_offset_x": "0 (預設)",
        "cd_offset_y": "0 (預設)",
        "wave_offset_y": "0 (預設)",
        "pb_offset_x": "0 (預設)",
        "pb_offset_y": "0 (預設)",
        "sub_offset_x": "0 (預設)",
        "sub_offset_y": "0 (預設)",
    },
    "🌸 日系空氣感海報": {
        "aspect_ratio": "9:16 直式 (1080x1920)",
        "wave_style": "極細紡錘白絲線",
        "wave_color": "純淨亮白",
        "font_size": "44 (精巧)",
        "subtitle_effect": "柔光淡入淡出 (整句)",
        "sub_backdrop": "✨ 日系無邊柔光 (無黑框)",
        "short_sub_backdrop": "✨ 日系無邊柔光 (無黑框)",
        "color_grade": "✨ 日系空氣柔焦 (Halation)",
        "storyboard_transition": "🌈 稜鏡色差閃白",
        "enable_glow": True,
        "enable_cd": False,
        "short_enable_cd": False,
        "cd_size_label": "精巧 (160px)",
        "enable_wave": True,
        "short_enable_wave": True,
        "enable_pb": False,
        "short_enable_pb": False,
        "bg_dim": 0,
        "bg_blur": 0,
        "bg_motion": "呼吸微縮放 (推薦)",
        "enable_scrim": False,
        "enable_vignette": False,
        "enable_letterbox": False,
        "enable_intro_card": False,
        "enable_poster_overlay": True,
        "use_serif_font": True,
        "use_remotion_renderer": True,
        "remotion_template": "editorial_poster",
        "remotion_font": "shippori_mincho",
        "enable_kinetic_chorus": False,
        "cd_offset_x": "0 (預設)",
        "cd_offset_y": "0 (預設)",
        "wave_offset_y": "+440px",
        "short_wave_offset_y_val": 440,
        "pb_offset_x": "0 (預設)",
        "pb_offset_y": "0 (預設)",
        "sub_offset_x": "0 (預設)",
        "sub_offset_y": "0 (預設)",
        "short_sub_offset_y_val": 0,
    },
    "✨ 奢華金框播放卡": {
        "aspect_ratio": "9:16 直式 (1080x1920)",
        "wave_style": "極細紡錘白絲線",
        "wave_color": "純淨亮白",
        "font_size": "44 (精巧)",
        "subtitle_effect": "柔光淡入淡出 (整句)",
        "sub_backdrop": "✨ 日系無邊柔光 (無黑框)",
        "short_sub_backdrop": "✨ 日系無邊柔光 (無黑框)",
        "color_grade": "✨ 日系空氣柔焦 (Halation)",
        "storyboard_transition": "🌈 稜鏡色差閃白",
        "enable_glow": True,
        "enable_cd": False,
        "short_enable_cd": False,
        "cd_size_label": "精巧 (160px)",
        "enable_wave": True,
        "short_enable_wave": True,
        "enable_pb": False,
        "short_enable_pb": False,
        "bg_dim": 0,
        "bg_blur": 0,
        "bg_motion": "呼吸微縮放 (推薦)",
        "enable_scrim": False,
        "enable_vignette": False,
        "enable_letterbox": False,
        "enable_intro_card": False,
        "enable_poster_overlay": True,
        "use_serif_font": True,
        "use_remotion_renderer": True,
        "remotion_template": "luxury_card",
        "remotion_font": "shippori_mincho",
        "enable_kinetic_chorus": False,
        "cd_offset_x": "0 (預設)",
        "cd_offset_y": "0 (預設)",
        "wave_offset_y": "+440px",
        "short_wave_offset_y_val": 440,
        "pb_offset_x": "0 (預設)",
        "pb_offset_y": "0 (預設)",
        "sub_offset_x": "0 (預設)",
        "sub_offset_y": "0 (預設)",
        "short_sub_offset_y_val": 0,
    },
    "🖋️ 直書古風詩箋": {
        "aspect_ratio": "16:9 橫式 (1920x1080)",
        "wave_style": "極細紡錘白絲線",
        "wave_color": "純淨亮白",
        "font_size": "50 (標準)",
        "subtitle_effect": "🖋️ 直書詩句 (由右至左)",
        "sub_backdrop": "無底框 (純淨柔光)",
        "color_grade": "🎞️ 暖金膠片",
        "storyboard_transition": "柔和淡入淡出",
        "enable_glow": True,
        "enable_cd": False,
        "cd_size_label": "標準 (200px)",
        "enable_wave": False,
        "enable_pb": False,
        "bg_dim": 30,
        "bg_blur": 0,
        "bg_motion": "電影慢搖鏡頭 (循環運鏡)",
        "enable_scrim": False,
        "enable_vignette": True,
        "enable_letterbox": False,
        "enable_intro_card": True,
        "enable_kinetic_chorus": False,
        "use_serif_font": True,
        "cd_offset_x": "0 (預設)",
        "cd_offset_y": "0 (預設)",
        "wave_offset_y": "0 (預設)",
        "pb_offset_x": "0 (預設)",
        "pb_offset_y": "0 (預設)",
        "sub_offset_x": "0 (預設)",
        "sub_offset_y": "0 (預設)",
    },
    "🅰️ 滿版大字海報": {
        "aspect_ratio": "16:9 橫式 (1920x1080)",
        "wave_style": "極細紡錘白絲線",
        "wave_color": "烈陽璀璨金",
        "font_size": "56 (大)",
        "subtitle_effect": "🅰️ 滿版大字",
        "sub_backdrop": "無底框 (純淨柔光)",
        "color_grade": "原色 (無調色)",
        "storyboard_transition": "⚡ 閃白卡點切鏡",
        "enable_glow": True,
        "enable_cd": False,
        "cd_size_label": "標準 (200px)",
        "enable_wave": False,
        "enable_pb": False,
        "bg_dim": 46,
        "bg_blur": 4,
        "bg_motion": "節拍低音律動 (重拍微震)",
        "enable_scrim": False,
        "enable_vignette": True,
        "enable_letterbox": False,
        "enable_intro_card": True,
        "enable_kinetic_chorus": False,
        "use_serif_font": False,
        "cd_offset_x": "0 (預設)",
        "cd_offset_y": "0 (預設)",
        "wave_offset_y": "0 (預設)",
        "pb_offset_x": "0 (預設)",
        "pb_offset_y": "0 (預設)",
        "sub_offset_x": "0 (預設)",
        "sub_offset_y": "0 (預設)",
    },
    "⌨️ 深夜打字機": {
        "aspect_ratio": "16:9 橫式 (1920x1080)",
        "wave_style": "極細紡錘白絲線",
        "wave_color": "冰川銀藍",
        "font_size": "50 (標準)",
        "subtitle_effect": "⌨️ 打字機",
        "sub_backdrop": "無底框 (純淨柔光)",
        "color_grade": "🎬 暗黑電影",
        "storyboard_transition": "柔和淡入淡出",
        "enable_glow": True,
        "enable_cd": False,
        "cd_size_label": "標準 (200px)",
        "enable_wave": False,
        "enable_pb": False,
        "bg_dim": 38,
        "bg_blur": 0,
        "bg_motion": "電影慢搖鏡頭 (循環運鏡)",
        "enable_scrim": False,
        "enable_vignette": True,
        "enable_letterbox": True,
        "enable_intro_card": True,
        "enable_kinetic_chorus": False,
        "use_serif_font": False,
        "cd_offset_x": "0 (預設)",
        "cd_offset_y": "0 (預設)",
        "wave_offset_y": "0 (預設)",
        "pb_offset_x": "0 (預設)",
        "pb_offset_y": "0 (預設)",
        "sub_offset_x": "0 (預設)",
        "sub_offset_y": "0 (預設)",
    },
    "🔥 逐字高亮短片": {
        "aspect_ratio": "9:16 直式 (1080x1920)",
        "wave_style": "底部頻譜柱形圖",
        "wave_color": "霓虹電光藍",
        "font_size": "68 (特大)",
        "subtitle_effect": "🔥 逐字高亮跳動 (TikTok爆款)",
        "sub_backdrop": "無底框 (純淨柔光)",
        "color_grade": "原色 (無調色)",
        "storyboard_transition": "🔍 動感縮放轉場",
        "enable_glow": True,
        "enable_cd": False,
        "cd_size_label": "標準 (200px)",
        "enable_wave": True,
        "enable_pb": False,
        "bg_dim": 26,
        "bg_blur": 0,
        "bg_motion": "節拍低音律動 (重拍微震)",
        "enable_scrim": False,
        "enable_vignette": True,
        "enable_letterbox": False,
        "enable_intro_card": True,
        "enable_kinetic_chorus": False,
        "use_serif_font": False,
        "cd_offset_x": "0 (預設)",
        "cd_offset_y": "0 (預設)",
        "wave_offset_y": "0 (預設)",
        "pb_offset_x": "0 (預設)",
        "pb_offset_y": "0 (預設)",
        "sub_offset_x": "0 (預設)",
        "sub_offset_y": "0 (預設)",
    },
}


def get_canvas_size(aspect_label: str) -> Tuple[int, int]:
    resolved = key_to_label("aspect_ratio", aspect_label, "16:9 橫式 (1920x1080)")
    return ASPECT_PRESETS.get(resolved, (1920, 1080))


def get_theme_colors(color_label: str) -> Tuple[Tuple[int, int, int], Tuple[int, int, int], Tuple[int, int, int]]:
    resolved = key_to_label("wave_color", color_label, "純淨亮白")
    theme = COLOR_THEMES.get(resolved, COLOR_THEMES["純淨亮白"])
    return theme["primary"], theme["secondary"], theme["glow"]


def _lerp_rgb(c1: Tuple[int, int, int], c2: Tuple[int, int, int], t: float) -> Tuple[int, int, int]:
    t = max(0.0, min(1.0, float(t)))
    return (
        int(round(c1[0] + (c2[0] - c1[0]) * t)),
        int(round(c1[1] + (c2[1] - c1[1]) * t)),
        int(round(c1[2] + (c2[2] - c1[2]) * t)),
    )


def detect_smart_focal_point(img: Image.Image) -> Tuple[float, float]:
    """
    9:16 智慧主體裁切焦點偵測（借鏡 AutoClip 概念，純 NumPy 毫秒級無額外依賴）：
    結合邊緣細節能量（人臉／輪廓／衣飾）、局部色彩飽和度與上半身人像權重，
    自動找出畫面視覺重心 (fx, fy) ∈ [0.0, 1.0]，避免橫圖轉直式時把偏左／偏右主角切掉一半。
    """
    try:
        iw, ih = img.size
        if iw < 16 or ih < 16:
            return 0.5, 0.5
        thumb_w = min(160, iw)
        thumb_h = max(16, int(round(ih * (thumb_w / float(iw)))))
        small = img.convert("RGB").resize((thumb_w, thumb_h), Image.BILINEAR)
        arr = np.asarray(small, dtype=np.float32) / 255.0

        # 1. 灰階邊緣梯度（人臉五官、衣飾與主體輪廓具高梯度）
        lum = 0.299 * arr[:, :, 0] + 0.587 * arr[:, :, 1] + 0.114 * arr[:, :, 2]
        gx = np.abs(np.diff(lum, axis=1, prepend=lum[:, :1]))
        gy = np.abs(np.diff(lum, axis=0, prepend=lum[:1, :]))
        edge = gx + gy

        # 2. 色彩飽和度（背景通常較灰暗，主體具較高彩度與亮度對比）
        cmax = arr.max(axis=2)
        cmin = arr.min(axis=2)
        sat = cmax - cmin

        # 3. 溫和上半身權重（人像焦點多位於畫面中上 18%~72%）
        y_coords = np.linspace(0.0, 1.0, thumb_h, dtype=np.float32)[:, None]
        x_coords = np.linspace(0.0, 1.0, thumb_w, dtype=np.float32)[None, :]
        y_prior = 0.65 + 0.55 * np.exp(-((y_coords - 0.42) ** 2) / 0.14)

        sal = (edge * 2.2 + sat * 0.75 + np.abs(lum - float(lum.mean())) * 0.45) * y_prior
        # 只取顯著度高於平均的區域算重心，避免大面積均勻背景把重心拉回正中央
        thresh = float(np.percentile(sal, 68))
        weights = np.maximum(0.0, sal - thresh)
        total_w = float(weights.sum())
        if total_w <= 1e-6:
            return 0.5, 0.5

        fx = float((weights * x_coords).sum() / total_w)
        fy = float((weights * y_coords).sum() / total_w)
        return max(0.08, min(0.92, fx)), max(0.10, min(0.90, fy))
    except Exception:
        return 0.5, 0.5


def cover_resize(
    img: Image.Image,
    target_w: int,
    target_h: int,
    resample=Image.LANCZOS,
    focal_x: Optional[float] = None,
    smart_reframe: bool = True,
) -> Image.Image:
    """
    等比例放大並裁切填滿目標解析度（不拉伸變形）。
    當橫向素材裁切為直式畫面（如 16:9 → 9:16）且 smart_reframe=True 時，
    自動以智慧主體焦點置中裁切，避免偏左／偏右人物被腰斬。
    """
    iw, ih = img.size
    if iw == target_w and ih == target_h:
        return img
    scale = max(target_w / max(1, iw), target_h / max(1, ih))
    new_w = max(target_w, int(round(iw * scale)))
    new_h = max(target_h, int(round(ih * scale)))
    resized = img.resize((new_w, new_h), resample)

    if new_w > target_w + 8 and (focal_x is not None or (smart_reframe and target_h > target_w)):
        fx = float(focal_x) if focal_x is not None else detect_smart_focal_point(img)[0]
        cx = int(round(fx * new_w))
        left = max(0, min(new_w - target_w, cx - target_w // 2))
    else:
        left = (new_w - target_w) // 2
    top = (new_h - target_h) // 2
    return resized.crop((left, top, left + target_w, top + target_h))


def create_default_studio_backdrop(W: int, H: int) -> Image.Image:
    """未選擇背景素材時的精緻暗夜極光漸層底圖，讓啟動即見質感預覽。"""
    y_norm = np.linspace(0.0, 1.0, H, dtype=np.float32)[:, None]
    x_norm = np.linspace(0.0, 1.0, W, dtype=np.float32)[None, :]

    # 深邃夜空藍紫基底
    r = 10.0 + 18.0 * (1.0 - y_norm) + 22.0 * np.exp(-((x_norm - 0.22) ** 2 + (y_norm - 0.25) ** 2) / 0.14)
    g = 12.0 + 14.0 * (1.0 - y_norm) + 18.0 * np.exp(-((x_norm - 0.78) ** 2 + (y_norm - 0.30) ** 2) / 0.16)
    b = 24.0 + 30.0 * (1.0 - y_norm) + 52.0 * np.exp(-((x_norm - 0.22) ** 2 + (y_norm - 0.25) ** 2) / 0.16) + 38.0 * np.exp(-((x_norm - 0.78) ** 2 + (y_norm - 0.30) ** 2) / 0.18)

    arr = np.zeros((H, W, 4), dtype=np.uint8)
    arr[:, :, 0] = np.clip(r, 0, 255).astype(np.uint8)
    arr[:, :, 1] = np.clip(g, 0, 255).astype(np.uint8)
    arr[:, :, 2] = np.clip(b, 0, 255).astype(np.uint8)
    arr[:, :, 3] = 255
    return Image.fromarray(arr)


def build_atmosphere_overlay(
    W: int,
    H: int,
    bg_dim_pct: int = 20,
    enable_vignette: bool = True,
    enable_scrim: bool = True,
) -> Optional[Image.Image]:
    """
    預先建立背景氛圍遮罩（亮度壓暗 + 電影感暗角 Vignette + 底部文字護眼漸層暗幕）。
    只需產生一次即可高速疊加到每一幀。公式與 gpu_compositor 的著色器相同，兩種輸出才會一致。
    """
    bg_dim_pct = max(0, min(80, int(bg_dim_pct)))
    if bg_dim_pct == 0 and not enable_vignette and not enable_scrim:
        return None

    def smoothstep(low, high, value):
        k = np.clip((value - low) / (high - low), 0.0, 1.0)
        return k * k * (3.0 - 2.0 * k)

    x = (np.arange(W, dtype=np.float32) + 0.5) / W
    y = ((np.arange(H, dtype=np.float32) + 0.5) / H)[:, None]
    light = np.full((H, W), 1.0 - bg_dim_pct / 100.0, dtype=np.float32)
    if enable_vignette:
        light *= 1.0 - 0.42 * smoothstep(0.65, 1.48, 2.0 * np.hypot(x - 0.5, y - 0.5))
    if enable_scrim:
        light *= 1.0 - 0.52 * smoothstep(0.52, 0.98, y)

    # 黑色遮罩的不透明度 = 1 - 亮度倍率，疊上後等於直接相乘
    out = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    out.putalpha(Image.fromarray(np.rint((1.0 - light) * 255.0).astype(np.uint8)))
    return out


def apply_background_treatment(
    bg_rgba: Image.Image,
    blur_radius: int = 0,
    atmosphere_overlay: Optional[Image.Image] = None,
) -> Image.Image:
    out = bg_rgba.copy()
    if blur_radius > 0:
        r = min(20, int(blur_radius))
        bw, bh = out.size
        # 對高解析度影格採 1/3 降採樣模糊再還原，柔焦質感幾乎一致但速度提升 4~6 倍！
        if bw >= 960 and r >= 2:
            sw, sh = max(120, bw // 3), max(120, bh // 3)
            out = out.resize((sw, sh), Image.BILINEAR).filter(ImageFilter.GaussianBlur(radius=max(1.0, r / 3.0))).resize((bw, bh), Image.BILINEAR)
        else:
            out = out.filter(ImageFilter.GaussianBlur(radius=r))
    if atmosphere_overlay is not None:
        if atmosphere_overlay.size != out.size:
            atmosphere_overlay = atmosphere_overlay.resize(out.size, Image.Resampling.BILINEAR)
        if out.mode == "RGB":
            out.paste(atmosphere_overlay, (0, 0), atmosphere_overlay)
        else:
            out = Image.alpha_composite(out, atmosphere_overlay)
    return out


# 預先產生 38 顆確定性光點軌跡參數（微光星塵漂浮模式用，任意時間點皆平滑無縫循環）
_STARDUST_RNG = np.random.default_rng(202611)
_STARDUST_X = _STARDUST_RNG.uniform(0.03, 0.97, 38).astype(np.float32)
_STARDUST_Y0 = _STARDUST_RNG.uniform(0.0, 1.0, 38).astype(np.float32)
_STARDUST_SPEED = _STARDUST_RNG.uniform(0.018, 0.052, 38).astype(np.float32)
_STARDUST_SWAY = _STARDUST_RNG.uniform(0.008, 0.028, 38).astype(np.float32)
_STARDUST_PHASE = _STARDUST_RNG.uniform(0.0, math.pi * 2.0, 38).astype(np.float32)
_STARDUST_RAD = _STARDUST_RNG.uniform(1.8, 5.2, 38).astype(np.float32)
_STARDUST_ALPHA = _STARDUST_RNG.uniform(0.35, 0.92, 38).astype(np.float32)


def prepare_animated_bg_base(
    raw_rgba: Image.Image,
    W: int,
    H: int,
    blur_radius: int = 0,
    overscan: float = 1.14,
) -> Image.Image:
    """
    預先建立略大於畫布 (預設 1.14x) 且已完成景深模糊的靜態圖底板。
    後續每一幀只需一次亞像素 AFFINE 變換即可呈現零抖動的無縫呼吸／運鏡循環！
    """
    ow = max(W + 4, int(round(W * overscan)))
    oh = max(H + 4, int(round(H * overscan)))
    resample = Image.LANCZOS if max(W, H) >= 900 else Image.BILINEAR
    base = cover_resize(raw_rgba, ow, oh, resample=resample)
    if blur_radius > 0:
        base = apply_background_treatment(base, blur_radius=blur_radius, atmosphere_overlay=None)
    return base


def render_animated_bg_frame(
    overscan_bg: Image.Image,
    W: int,
    H: int,
    t: float,
    motion_style: str = "呼吸微縮放 (推薦)",
    atmosphere_overlay: Optional[Image.Image] = None,
    bass_energy: float = 0.0,
    accent_rgb: Tuple[int, int, int] = (34, 211, 238),
    beat_pulse: float = 0.0,
    is_chorus: bool = False,
    return_rgb: bool = False,
) -> Image.Image:
    """
    為靜態背景圖片套用平滑無縫循環動態（採用 Pillow C-SIMD 亞像素浮點 box resize，零抖動且提速 4~5 倍）：
      - 呼吸微縮放：約 12 秒正弦呼吸縮放 + 極柔和 8 字微漂浮
      - 節拍低音律動：呼吸漂浮 + 隨鼓點能量即時微推鏡頭 & 重拍微震
      - 電影慢搖鏡頭：流暢無縫 8 字全景運鏡（Ken Burns 循環）
      - 微光星塵漂浮：呼吸微縮放 + 主題發光浮塵／柔焦光點緩緩升空
    """
    ow, oh = overscan_bg.size
    max_zoom = min(ow / max(1, W), oh / max(1, H))
    motion_key = normalize_bg_motion_key(motion_style)

    if motion_key == "static" or max_zoom <= 1.005:
        if (ow, oh) == (W, H):
            out = overscan_bg.copy()
        else:
            cx = (ow - W) * 0.5
            cy = (oh - H) * 0.5
            out = overscan_bg.resize((W, H), Image.Resampling.BILINEAR, box=(cx, cy, cx + W, cy + H))
    else:
        # 預設柔和呼吸縮放參數
        zoom = 1.038 + 0.032 * math.sin(t * 0.52)
        pan_x_ratio = 0.24 * math.sin(t * 0.34)
        pan_y_ratio = 0.22 * math.cos(t * 0.27)

        if motion_key == "beat_pulse":
            beat_n = max(float(beat_pulse), max(0.0, min(1.0, (float(bass_energy) - 24.0) / 56.0)))
            chorus_mul = 1.25 if is_chorus else 1.0
            beat_punch = (beat_n ** 1.35) * 0.056 * chorus_mul
            zoom = 1.028 + 0.022 * math.sin(t * 0.55) + beat_punch
            shake = (beat_n ** 2.0) * 0.34 * chorus_mul
            pan_x_ratio = 0.18 * math.sin(t * 0.40) + shake * math.sin(t * 23.0)
            pan_y_ratio = 0.16 * math.cos(t * 0.33) + shake * math.cos(t * 19.0)
        elif motion_key == "cinema_pan":
            zoom = 1.055 + 0.022 * math.sin(t * 0.30)
            pan_x_ratio = 0.65 * math.sin(t * 0.24)
            pan_y_ratio = 0.45 * math.sin(t * 0.42) * 0.65 + 0.20 * math.cos(t * 0.20)
        elif motion_key == "stardust":
            zoom = 1.032 + 0.024 * math.sin(t * 0.42)
            pan_x_ratio = 0.14 * math.sin(t * 0.22)
            pan_y_ratio = 0.12 * math.cos(t * 0.18)
        else:
            # 呼吸微縮放：維持平順緩慢呼吸，不隨重拍抖動
            zoom = 1.032 + 0.024 * math.sin(t * 0.42)
            pan_x_ratio = 0.14 * math.sin(t * 0.22)
            pan_y_ratio = 0.12 * math.cos(t * 0.18)

        zoom = max(1.002, min(max_zoom * 0.995, zoom))
        view_w = ow / zoom
        view_h = oh / zoom
        inv_s = min(view_w / max(1, W), view_h / max(1, H))
        used_w = W * inv_s
        used_h = H * inv_s
        slack_x = max(0.0, (ow - used_w) * 0.5)
        slack_y = max(0.0, (oh - used_h) * 0.5)
        tx = slack_x + max(-1.0, min(1.0, pan_x_ratio)) * slack_x * 0.88
        ty = slack_y + max(-1.0, min(1.0, pan_y_ratio)) * slack_y * 0.88

        # 使用 Pillow C-SIMD 分離式雙線性取樣（支援浮點 sub-pixel box，零抖動且較 AFFINE 快 4~6 倍！）
        out = overscan_bg.resize(
            (W, H),
            Image.Resampling.BILINEAR,
            box=(tx, ty, tx + used_w, ty + used_h),
        )

    if return_rgb and out.mode != "RGB":
        out = out.convert("RGB")
    elif (not return_rgb) and out.mode != "RGBA":
        out = out.convert("RGBA")

    if atmosphere_overlay is not None:
        if atmosphere_overlay.size != out.size:
            atmosphere_overlay = atmosphere_overlay.resize(out.size, Image.Resampling.BILINEAR)
        if out.mode == "RGB":
            out.paste(atmosphere_overlay, (0, 0), atmosphere_overlay)
        else:
            out.alpha_composite(atmosphere_overlay)

    # 微光星塵漂浮：在低解析度發光層疊加柔焦光點＋亮白星芯（副歌自動提速並增強光澤！）
    if motion_key == "stardust":
        scale_k = min(W, H) / 1080.0
        sw = max(160, W // 3)
        sh = max(160, H // 3)
        glow_p = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
        gp_draw = ImageDraw.Draw(glow_p)
        core_p = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        cp_draw = ImageDraw.Draw(core_p)

        # 維持連續恆定漂浮速度（禁止以不連續的 is_chorus 乘以 t 造成光點瞬移）
        alpha_mul = 1.0 + 0.14 * float(beat_pulse)
        for i in range(len(_STARDUST_X)):
            yn = (float(_STARDUST_Y0[i]) - t * float(_STARDUST_SPEED[i])) % 1.0
            xn = float(_STARDUST_X[i]) + float(_STARDUST_SWAY[i]) * math.sin(t * 0.9 + float(_STARDUST_PHASE[i]))
            edge_fade = math.sin(yn * math.pi) ** 0.7
            twinkle = 0.58 + 0.42 * math.sin(t * 2.4 + float(_STARDUST_PHASE[i]) * 2.0)
            a_f = min(1.0, float(_STARDUST_ALPHA[i]) * edge_fade * twinkle * alpha_mul)
            if a_f <= 0.04:
                continue

            px = xn * W
            py = yn * H
            rad = max(1.2, float(_STARDUST_RAD[i]) * scale_k)
            col = accent_rgb if (i % 2 == 0) else (255, 244, 214)
            gx = px * (sw / max(1, W))
            gy = py * (sh / max(1, H))
            gr = max(1.8, rad * 2.2 * (sw / max(1, W)))
            gp_draw.ellipse((gx - gr, gy - gr, gx + gr, gy + gr), fill=(col[0], col[1], col[2], int(210 * a_f)))
            cp_draw.ellipse((px - rad * 0.55, py - rad * 0.55, px + rad * 0.55, py + rad * 0.55), fill=(255, 255, 255, int(230 * a_f)))

        glow_p = glow_p.filter(ImageFilter.GaussianBlur(radius=max(1.5, 3.0 * scale_k))).resize((W, H), Image.Resampling.BILINEAR)
        if out.mode == "RGB":
            out.paste(glow_p, (0, 0), glow_p)
            out.paste(core_p, (0, 0), core_p)
        else:
            out.alpha_composite(glow_p)
            out.alpha_composite(core_p)

    return out


_RESOLVED_SERIF_FONT_PATH: Optional[str] = None


def resolve_serif_font_path() -> str:
    """自動尋找專案內建或系統安裝的商業級日系明朝／宋體（優先 Shippori Mincho Bold，絕不退回細瘦新細明體）。"""
    global _RESOLVED_SERIF_FONT_PATH
    if _RESOLVED_SERIF_FONT_PATH is not None:
        return _RESOLVED_SERIF_FONT_PATH

    # 1. 優先採用專案內建的商業級開源日系明朝體（Shippori Mincho Bold，與日系動漫海報字體一致）
    bundled_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "fonts")
    for fn in (
        "ShipporiMincho-Bold.ttf",
        "ShipporiMincho-SemiBold.ttf",
        "LXGWWenKaiTC-Bold.ttf",
        "NotoSerifTC-Bold.ttf",
    ):
        cand = os.path.join(bundled_dir, fn)
        if os.path.isfile(cand):
            _RESOLVED_SERIF_FONT_PATH = cand
            return cand

    font_dirs = []
    win_dir = os.environ.get("WINDIR") or "C:\\Windows"
    font_dirs.append(os.path.join(win_dir, "Fonts"))
    local_app = os.environ.get("LOCALAPPDATA") or ""
    if local_app:
        font_dirs.append(os.path.join(local_app, "Microsoft", "Windows", "Fonts"))

    preferred_names = (
        "ShipporiMincho-Bold.ttf",
        "NotoSerifTC-VF.ttf",
        "NotoSerifCJKtc-Bold.otf",
        "NotoSerifCJKtc-SemiBold.otf",
        "NotoSerifCJKtc-Medium.otf",
        "NotoSerifCJKjp-Bold.otf",
        "NotoSerifCJKjp-Medium.otf",
        "SourceHanSerifTC-Bold.otf",
        "SourceHanSerifTC-SemiBold.otf",
        "NotoSerifHK-VF.ttf",
        "yumindb.ttf",
        "yumin.ttf",
        "BIZ-UDMinchoM.ttc",
        "msmincho.ttc",
        "mingliu.ttc",
        "kaiu.ttf",
        "georgia.ttf",
    )
    for fn in preferred_names:
        for d in font_dirs:
            cand = os.path.join(d, fn)
            if os.path.isfile(cand):
                _RESOLVED_SERIF_FONT_PATH = cand
                return cand

    _RESOLVED_SERIF_FONT_PATH = ""
    return ""


def _apply_variable_font_weight(font_obj: ImageFont.FreeTypeFont, weight: int = 680) -> ImageFont.FreeTypeFont:
    """若為 Variable Font（如 NotoSerifTC-VF.ttf 預設 ExtraLight=200），自動調整至粗明朝字重避免像新細明體。"""
    try:
        axes = font_obj.get_variation_axes()
        if axes:
            vals = []
            for ax in axes:
                lo = int(ax.get("minimum", 200))
                hi = int(ax.get("maximum", 900))
                name = str(ax.get("name", b"")).lower()
                if "weight" in name or "wght" in name:
                    vals.append(max(lo, min(hi, int(weight))))
                else:
                    vals.append(int(ax.get("default", lo)))
            font_obj.set_variation_by_axes(vals)
    except Exception:
        pass
    return font_obj


def load_font(font_path: str, size: int, prefer_serif: bool = False) -> ImageFont.FreeTypeFont:
    candidates = []
    if font_path and os.path.exists(font_path):
        candidates.append(font_path)
    if prefer_serif:
        sf = resolve_serif_font_path()
        if sf:
            candidates.append(sf)
    candidates.extend([
        "C:\\Windows\\Fonts\\msjhbd.ttc",
        "C:\\Windows\\Fonts\\msjh.ttc",
        "msjhbd.ttc",
        "msjh.ttc",
        "arialbd.ttf",
    ])
    for fp in candidates:
        try:
            f = ImageFont.truetype(fp, size)
            if prefer_serif:
                _apply_variable_font_weight(f, 680)
            return f
        except Exception:
            continue
    return ImageFont.load_default()


def load_serif_font(font_path: str, size: int) -> ImageFont.FreeTypeFont:
    """優先載入自訂字體或系統明朝／宋體襯線字，供日系空氣感海報與無邊柔光字幕使用。"""
    return load_font(font_path, size, prefer_serif=True)


def apply_cpu_color_grade(frame_rgb: np.ndarray, grade_label_or_key: str) -> np.ndarray:
    """CPU 備援管線之電影調色與日系空氣柔焦溢光（與 GPU Fragment Shader u_color_grade 對齊）。"""
    from core.config import normalize_color_grade_key

    gkey = normalize_color_grade_key(grade_label_or_key)
    if gkey == "none" or frame_rgb is None:
        return frame_rgb
    arr = frame_rgb.astype(np.float32) / 255.0
    if gkey == "cyber_cool":
        arr = np.clip((arr - 0.5) * 1.12 + 0.5, 0.0, 1.0)
        arr *= np.array([0.88, 1.02, 1.14], dtype=np.float32)
    elif gkey == "warm_film":
        arr = np.array([0.06, 0.04, 0.02], dtype=np.float32) * 0.06 + arr * 0.94
        arr *= np.array([1.10, 1.02, 0.88], dtype=np.float32)
    elif gkey == "jp_clean":
        arr = np.clip(arr * 1.08 + np.array([0.03, 0.04, 0.05], dtype=np.float32), 0.0, 1.0)
        luma = arr[:, :, 0:1] * 0.299 + arr[:, :, 1:2] * 0.587 + arr[:, :, 2:3] * 0.114
        arr = luma * 0.12 + arr * 0.88
    elif gkey == "dark_cinema":
        arr = np.clip((arr - 0.48) * 1.24 + 0.44, 0.0, 1.0)
        arr *= np.array([0.95, 0.98, 1.04], dtype=np.float32)
    elif gkey == "airy_bloom":
        # 暗部柔和粉霧提亮 ＋ 真實高斯高光溢光（Soft Halation Bloom）
        arr = np.clip(arr * 0.96 + np.array([0.032, 0.030, 0.036], dtype=np.float32), 0.0, 1.0)
        luma = arr[:, :, 0] * 0.299 + arr[:, :, 1] * 0.587 + arr[:, :, 2] * 0.114
        hi_mask = np.clip((luma - 0.56) / 0.40, 0.0, 1.0)
        hi_u8 = (hi_mask * 255.0).astype(np.uint8)
        if np.any(hi_u8 > 4):
            rad = max(3.0, min(arr.shape[0], arr.shape[1]) * 0.035)
            blurred_hi = np.asarray(
                Image.fromarray(hi_u8).filter(ImageFilter.GaussianBlur(radius=rad)),
                dtype=np.float32,
            ) / 255.0
            arr = arr + blurred_hi[:, :, None] * np.array([0.16, 0.15, 0.155], dtype=np.float32)
    return np.clip(arr * 255.0 + 0.5, 0.0, 255.0).astype(np.uint8)


def build_vinyl_cd_assets(
    cover_img: Optional[Image.Image],
    disc_diameter: int = 200,
    accent_rgb: Tuple[int, int, int] = (255, 255, 255),
) -> Tuple[Image.Image, Image.Image, Image.Image]:
    """
    製作精品級無鋸齒擬真黑膠唱片素材組（數學子像素抗鋸齒 SDF ＋ 物理各向異性光學反射）：
      1. `disc_rotatable`: 黃金比例深邃漆黑唱片盤（含引導槽、多道分軌暗環、內圈光面無音槽、
                           凹壓感精裝圓形封面與精細紙質內圈壓痕）
      2. `sheen_static`: 固定光源的精品光學層（雙重各向異性絲綢光錐＋微距稜鏡折射光澤＋
                         半透明煙燻玻璃外框＋左上角立體金屬倒角高光＋固定光影精工金屬軸環）
      3. `shadow_static`: 雙層柔和立體懸浮投影（底部接觸深影＋大範圍環境柔影＋極克制主題微光暈）
    三張圖尺寸皆為 `(total_size, total_size)`，方便直接對齊疊加。
    """
    pad = max(26, int(round(disc_diameter * 0.16)))
    total_size = int(disc_diameter) + pad * 2
    cx = (total_size - 1) * 0.5
    cy = (total_size - 1) * 0.5

    # 外層預留 ~4.5% 作為精品半透明煙燻玻璃外框（類似高端黑膠唱盤／旗艦音樂播放器質感）
    r_bezel = disc_diameter * 0.5
    r_outer = r_bezel * 0.955
    # 黃金黑膠比例：封面佔 0.57，留出足夠寬闊深邃的黑膠溝槽環帶（告別「圓形大頭貼加黑邊」的廉價感）
    r_cover = r_outer * 0.575
    r_deadwax = r_cover * 1.13  # 內圈光面無音槽 (Run-out dead wax)
    r_hub = max(8.5, disc_diameter * 0.086)
    r_hole = max(3.8, disc_diameter * 0.036)

    yy, xx = np.mgrid[0:total_size, 0:total_size].astype(np.float32)
    dx = xx - cx
    dy = yy - cy
    dist = np.sqrt(dx * dx + dy * dy)
    theta = np.arctan2(dy, dx)

    def _smoothstep(edge0: float, edge1: float, x: np.ndarray) -> np.ndarray:
        t = np.clip((x - edge0) / max(1e-5, edge1 - edge0), 0.0, 1.0)
        return t * t * (3.0 - 2.0 * t)

    ar, ag, ab = accent_rgb

    # 1. 雙層立體懸浮投影 + 極克制的主題色底層微光暈
    dist_sh = np.sqrt(dx * dx + (dy - max(5.0, disc_diameter * 0.038)) ** 2)
    sh_soft = (1.0 - _smoothstep(r_bezel * 0.86, r_bezel + pad * 0.85, dist_sh)) * 168.0
    sh_ao = (1.0 - _smoothstep(r_bezel * 0.94, r_bezel + max(4.0, disc_diameter * 0.032), dist)) * 110.0
    halo = (1.0 - _smoothstep(r_bezel * 0.95, r_bezel + pad * 0.72, dist)) * _smoothstep(r_bezel * 0.82, r_bezel * 1.02, dist) * 32.0
    sh_arr = np.zeros((total_size, total_size, 4), dtype=np.uint8)
    # 陰影主體為純黑，僅最外緣帶一絲極克制的主題氛圍光
    halo_ratio = np.clip(halo / np.maximum(1.0, sh_soft + sh_ao + halo), 0.0, 0.45)
    sh_arr[..., 0] = np.clip(ar * halo_ratio * 0.85, 0.0, 255.0).astype(np.uint8)
    sh_arr[..., 1] = np.clip(ag * halo_ratio * 0.85, 0.0, 255.0).astype(np.uint8)
    sh_arr[..., 2] = np.clip(ab * halo_ratio * 0.85, 0.0, 255.0).astype(np.uint8)
    sh_arr[..., 3] = np.clip(sh_soft + sh_ao + halo, 0.0, 232.0).astype(np.uint8)
    shadow = Image.fromarray(sh_arr)

    # 2. 可旋轉黑膠唱片本體（極深曜石黑漆面 + 多層微米音軌溝槽 + 內圈光面無音槽 + 精裝封面）
    outer_aa = 1.0 - _smoothstep(r_outer - 1.05, r_outer + 0.35, dist)
    hole_aa = _smoothstep(r_hole - 0.45, r_hole + 0.80, dist)
    disc_alpha = outer_aa * hole_aa

    # 僅在音軌區 (r_deadwax .. r_outer*0.97) 雕刻微米級密紋溝槽，內圈保留真實黑膠的鏡面無音槽
    groove_zone = _smoothstep(r_deadwax - 1.2, r_deadwax + 1.8, dist) * (1.0 - _smoothstep(r_outer * 0.955, r_outer * 0.985, dist))
    groove_freq = max(1.9, 3.2 * (200.0 / max(120.0, float(disc_diameter))))
    groove_fine = (
        0.52 * np.sin(dist * groove_freq * math.pi)
        + 0.31 * np.sin(dist * groove_freq * 2.17 * math.pi + 0.6)
        + 0.17 * np.cos(dist * groove_freq * 0.53 * math.pi + 1.4)
    )
    # 模擬真實 LP 的 2 道曲目分軌暗環（track bands）
    span = max(1.0, r_outer - r_deadwax)
    gap_w = max(1.3, (disc_diameter * 0.0075) ** 2)
    track_gap1 = np.exp(-((dist - (r_deadwax + span * 0.34)) ** 2) / gap_w)
    track_gap2 = np.exp(-((dist - (r_deadwax + span * 0.69)) ** 2) / gap_w)
    track_gaps = np.clip(track_gap1 + track_gap2, 0.0, 1.0)

    # 極深曜石漆黑基底（#08090D），搭配細膩溝槽微反差，質感沉穩不發灰
    vinyl_luma = 8.5 + (6.8 * (groove_fine * 0.5 + 0.5)) * groove_zone - 4.2 * track_gaps
    # 內圈無音槽微暗凹溝 + 外緣立體倒角
    deadwax_seam = np.exp(-((dist - r_deadwax) ** 2) / 1.4) * 3.5
    outer_rim_lip = np.exp(-((dist - (r_outer - 1.1)) ** 2) / 1.1) * 24.0
    label_recess = np.exp(-((dist - (r_cover + 1.1)) ** 2) / 2.6) * 7.5

    disc_arr = np.zeros((total_size, total_size, 4), dtype=np.float32)
    disc_arr[..., 0] = np.clip(vinyl_luma + outer_rim_lip - deadwax_seam - label_recess, 4.0, 255.0)
    disc_arr[..., 1] = np.clip(vinyl_luma * 1.02 + outer_rim_lip - deadwax_seam - label_recess, 5.0, 255.0)
    disc_arr[..., 2] = np.clip(vinyl_luma * 1.08 + outer_rim_lip * 1.06 - deadwax_seam - label_recess, 7.0, 255.0)
    disc_arr[..., 3] = disc_alpha * 255.0

    # 圓形中心封面（高品質 LANCZOS 縮放 + 微弱邊緣暗角營造紙質印刷貼合感）
    cover_diam = max(16, int(round(r_cover * 2.0)))
    if cover_img is not None:
        cw, ch = cover_img.size
        min_dim = min(cw, ch)
        cropped = cover_img.crop((
            (cw - min_dim) // 2,
            (ch - min_dim) // 2,
            (cw + min_dim) // 2,
            (ch + min_dim) // 2,
        )).resize((cover_diam, cover_diam), Image.Resampling.LANCZOS).convert("RGB")
        cov_rgb = np.asarray(cropped, dtype=np.float32)
    else:
        # 預設高階精裝唱片中心標籤（深邃絲絨漸層 + 極細燙金／主題雙細環）
        cy_c, cx_c = np.mgrid[0:cover_diam, 0:cover_diam].astype(np.float32)
        c_mid = (cover_diam - 1) * 0.5
        c_r = np.sqrt((cx_c - c_mid) ** 2 + (cy_c - c_mid) ** 2) / max(1.0, c_mid)
        grad = np.clip(1.0 - c_r * 0.48, 0.42, 1.0)
        cov_rgb = np.zeros((cover_diam, cover_diam, 3), dtype=np.float32)
        cov_rgb[..., 0] = (ar * 0.24 + 18.0) * grad
        cov_rgb[..., 1] = (ag * 0.24 + 20.0) * grad
        cov_rgb[..., 2] = (ab * 0.28 + 28.0) * grad
        ring_outer = np.exp(-((c_r - 0.86) ** 2) / 0.00028) * 95.0
        ring_inner = np.exp(-((c_r - 0.78) ** 2) / 0.00020) * 45.0
        cov_rgb[..., 0] = np.clip(cov_rgb[..., 0] + (ring_outer + ring_inner) * (0.65 + 0.35 * (ar / 255.0)), 0.0, 255.0)
        cov_rgb[..., 1] = np.clip(cov_rgb[..., 1] + (ring_outer + ring_inner) * (0.65 + 0.35 * (ag / 255.0)), 0.0, 255.0)
        cov_rgb[..., 2] = np.clip(cov_rgb[..., 2] + (ring_outer + ring_inner) * (0.65 + 0.35 * (ab / 255.0)), 0.0, 255.0)

    # 封面微距印刷紙感邊緣暗角 + 內環壓痕（讓封面像真實貼印在黑膠盤中央，而不是浮貼的一張圓圖）
    y0 = int(round(cy - cover_diam * 0.5))
    x0 = int(round(cx - cover_diam * 0.5))
    y1 = min(total_size, y0 + cover_diam)
    x1 = min(total_size, x0 + cover_diam)
    sy0, sx0 = max(0, -y0), max(0, -x0)
    dy0, dx0 = max(0, y0), max(0, x0)
    cov_patch = cov_rgb[sy0 : sy0 + (y1 - dy0), sx0 : sx0 + (x1 - dx0)].copy()
    dist_sub = dist[dy0:y1, dx0:x1]
    cov_edge_vig = 1.0 - 0.16 * _smoothstep(r_cover * 0.78, r_cover, dist_sub)
    cov_press_ring = 1.0 - 0.12 * np.exp(-((dist_sub - r_cover * 0.34) ** 2) / max(0.8, (disc_diameter * 0.004) ** 2))
    cov_shade = (cov_edge_vig * cov_press_ring)[..., None]
    cov_patch *= cov_shade
    cov_aa = (1.0 - _smoothstep(r_cover - 1.0, r_cover + 0.35, dist_sub)) * hole_aa[dy0:y1, dx0:x1]
    for c_i in range(3):
        disc_arr[dy0:y1, dx0:x1, c_i] = disc_arr[dy0:y1, dx0:x1, c_i] * (1.0 - cov_aa) + cov_patch[..., c_i] * cov_aa

    # 封面外緣極細暗銀壓邊（低調精細，不再是粗白圈）
    cov_rim = np.exp(-((dist - r_cover) ** 2) / 0.55) * 0.42
    for c_i, col_v in enumerate((215.0, 220.0, 232.0)):
        disc_arr[..., c_i] = disc_arr[..., c_i] * (1.0 - cov_rim) + col_v * cov_rim

    # 中心金屬軸環底色（純暗鈦金屬基底；真實金屬方向性高光放在 sheen_static 保持光源固定不旋轉！）
    hub_mask = (1.0 - _smoothstep(r_hub - 0.75, r_hub + 0.45, dist)) * hole_aa
    for c_i, base_v in enumerate((26.0, 28.0, 34.0)):
        disc_arr[..., c_i] = disc_arr[..., c_i] * (1.0 - hub_mask) + base_v * hub_mask

    disc = Image.fromarray(np.clip(disc_arr, 0.0, 255.0).astype(np.uint8))

    # 3. 固定不旋轉的精品光學層（半透明煙燻玻璃外框 + 雙重絲綢光錐與稜鏡微光 + 固定光源金屬軸環）
    bezel_aa = 1.0 - _smoothstep(r_bezel - 1.05, r_bezel + 0.35, dist)
    bezel_ring = bezel_aa * _smoothstep(r_outer - 0.5, r_outer + 0.6, dist)
    vinyl_ring_mask = _smoothstep(r_cover - 0.5, r_cover + 2.0, dist) * outer_aa

    # 主光錐（45° 絲綢高光）＋ 銳利中心亮線 ＋ 次光錐（-40° 柔和回光）
    ang_main = 2.0 * (theta - math.pi * 0.25)
    aniso_broad = np.power(np.maximum(0.0, np.cos(ang_main)), 4.0) * 0.42
    aniso_sharp = np.power(np.maximum(0.0, np.cos(ang_main)), 18.0) * 0.85
    aniso_sec = np.power(np.maximum(0.0, np.cos(2.0 * (theta + math.pi * 0.22))), 10.0) * 0.34
    # 在光錐上疊加極細微的音軌紋理調變，讓絲綢光帶真實「咬在」黑膠溝槽上
    groove_mod = 0.78 + 0.22 * (groove_fine * 0.5 + 0.5) * groove_zone
    vinyl_spec = (aniso_broad + aniso_sharp + aniso_sec) * vinyl_ring_mask * groove_mod

    # 細膩稜鏡色散（光錐兩側帶極微妙的冷銀藍／暖香檳光澤，像真實黑膠在棚燈下的反光）
    prism_phase = np.sin(2.0 * (theta - math.pi * 0.25) + 0.35)
    spec_r = 238.0 + 17.0 * np.clip(prism_phase, -1.0, 1.0)
    spec_g = 242.0 + 6.0 * np.cos(ang_main)
    spec_b = 252.0 - 16.0 * np.clip(prism_phase, -1.0, 1.0)

    # 左上角棚燈定向邊緣高光（Directional Rim Catchlight）
    light_dir = np.clip((-dx * 0.72 - dy * 0.69) / np.maximum(1.0, dist), -1.0, 1.0)
    top_left_catch = np.power(np.maximum(0.0, light_dir), 2.5)
    bezel_edge = np.exp(-((dist - (r_bezel - 0.75)) ** 2) / 0.75) * bezel_aa
    outer_catch = np.exp(-((dist - (r_outer - 0.4)) ** 2) / 0.85) * outer_aa * (0.28 + 0.72 * top_left_catch)

    # 盤面極柔和斜向玻璃微反光（讓封面與黑膠有一層高級壓克力清漆感）
    glass_glint = np.clip((-dx - dy) / max(1.0, r_outer * 2.4), 0.0, 1.0) * 14.0 * disc_alpha

    # 固定光源的精工拉絲金屬中心軸環（不隨唱片旋轉，反射更真實立體！）
    hub_fixed_spec = (0.35 + 0.65 * np.power(np.maximum(0.0, np.cos(2.0 * (theta - math.pi * 0.22))), 2.5)) * hub_mask
    hub_outer_bevel = np.exp(-((dist - r_hub) ** 2) / 0.55) * hole_aa * (0.55 + 0.45 * top_left_catch)
    hole_inner_bevel = np.exp(-((dist - (r_hole + 0.55)) ** 2) / 0.50) * hole_aa * (0.45 + 0.55 * np.clip(-light_dir, 0.0, 1.0))

    sheen_arr = np.zeros((total_size, total_size, 4), dtype=np.float32)
    # 組合各光學層的權重與色彩
    a_vinyl = vinyl_spec * 96.0
    a_bezel_glass = bezel_ring * (34.0 + 38.0 * top_left_catch)
    a_bezel_rim = bezel_edge * (75.0 + 130.0 * top_left_catch)
    a_outer_catch = outer_catch * 92.0
    a_hub = hub_fixed_spec * 135.0 + hub_outer_bevel * 185.0 + hole_inner_bevel * 165.0
    total_a = np.clip(a_vinyl + glass_glint + a_bezel_glass + a_bezel_rim + a_outer_catch + a_hub, 0.0, 238.0)

    w_sum = np.maximum(1e-3, a_vinyl + glass_glint + a_bezel_glass + a_bezel_rim + a_outer_catch + a_hub)
    # 主題色僅低調點綴在最外緣玻璃框的高光處（約 30% 混色），整體以精工銀／香檳白為主
    rim_r = 218.0 * 0.72 + ar * 0.28
    rim_g = 228.0 * 0.72 + ag * 0.28
    rim_b = 242.0 * 0.72 + ab * 0.28
    sheen_arr[..., 0] = (
        spec_r * a_vinyl + 245.0 * glass_glint + 195.0 * a_bezel_glass + rim_r * a_bezel_rim + 235.0 * a_outer_catch + 228.0 * a_hub
    ) / w_sum
    sheen_arr[..., 1] = (
        spec_g * a_vinyl + 248.0 * glass_glint + 205.0 * a_bezel_glass + rim_g * a_bezel_rim + 240.0 * a_outer_catch + 232.0 * a_hub
    ) / w_sum
    sheen_arr[..., 2] = (
        spec_b * a_vinyl + 255.0 * glass_glint + 222.0 * a_bezel_glass + rim_b * a_bezel_rim + 252.0 * a_outer_catch + 242.0 * a_hub
    ) / w_sum
    sheen_arr[..., 3] = total_a
    sheen_clipped = Image.fromarray(np.clip(sheen_arr, 0.0, 255.0).astype(np.uint8))

    return disc, sheen_clipped, shadow


def draw_cd_on_overlay(
    overlay: Image.Image,
    cd_x: int,
    cd_y: int,
    disc_diameter: int,
    t: float,
    disc_assets: Tuple[Image.Image, Image.Image, Image.Image],
    song_title: str,
    font_title: ImageFont.ImageFont,
    accent_rgb: Tuple[int, int, int] = (255, 255, 255),
) -> Tuple[int, int, int, int]:
    """在 overlay 繪製旋轉擬真黑膠 CD 與精緻歌名，回傳互動命中框 bbox。"""
    disc_rot, sheen_static, shadow_static = disc_assets
    pad = (disc_rot.width - disc_diameter) // 2
    px = int(cd_x - pad)
    py = int(cd_y - pad)

    _safe_alpha_paste(overlay, shadow_static, px, py)
    rotated = disc_rot.rotate(-(t * 32.0) % 360.0, resample=Image.Resampling.BICUBIC)
    _safe_alpha_paste(overlay, rotated, px, py)
    _safe_alpha_paste(overlay, sheen_static, px, py)

    if song_title:
        draw = ImageDraw.Draw(overlay)
        tb = draw.textbbox((0, 0), song_title, font=font_title)
        tw = tb[2] - tb[0]
        title_x = int(cd_x + disc_diameter // 2 - tw // 2)
        title_y = int(cd_y + disc_diameter + 12)
        # 柔和投影 + 乾淨白字
        draw.text((title_x + 2, title_y + 2), song_title, font=font_title, fill=(0, 0, 0, 175))
        draw.text((title_x, title_y), song_title, font=font_title, fill=(255, 255, 255, 245))

    return (cd_x, cd_y, cd_x + disc_diameter, cd_y + disc_diameter)


_FFT_SPEC_CACHE: Dict[Tuple[int, int, int], Tuple[np.ndarray, float, np.ndarray, np.ndarray, np.ndarray]] = {}
_SPEC_SMOOTH_KERNEL = np.array([0.15, 0.70, 0.15], dtype=np.float32)


def _get_fft_spec_tables(n: int, sr: int, num_bars: int):
    key = (int(n), int(sr), int(num_bars))
    cached = _FFT_SPEC_CACHE.get(key)
    if cached is not None:
        return cached
    win = np.hanning(n).astype(np.float32)
    win_sum = float(np.sum(win)) * 0.5 + 1e-6
    freqs = np.fft.rfftfreq(n, d=1.0 / max(1, sr))
    f_min = 42.0
    f_max = min(12000.0, sr * 0.48)
    edges = np.geomspace(f_min, f_max, num_bars + 1)
    idx_edges = np.searchsorted(freqs, edges)
    tilt = np.linspace(0.65, 2.8, num_bars, dtype=np.float32)
    if len(_FFT_SPEC_CACHE) >= 32:
        _FFT_SPEC_CACHE.clear()
    val = (win, win_sum, idx_edges, tilt, _SPEC_SMOOTH_KERNEL)
    _FFT_SPEC_CACHE[key] = val
    return val


def compute_log_spectrum(
    chunk: np.ndarray,
    sr: int,
    num_bars: int,
    scale: float = 1.0,
) -> np.ndarray:
    """
    專業聽覺對數分頻頻譜引擎（45Hz ~ 12kHz，回傳 0~100 標準能量單位）：
    - 正確依 FFT 窗長正規化，避免大音量歌曲（如 Suno / 流行混音）全部頂到天花板變平磚牆
    - 對數 dB 動態映射 (-50dB ~ -6dB) + 節奏反差伽瑪曲線，讓鼓點爆發與人聲起伏層次分明
    """
    if chunk is None or len(chunk) < 256 or not np.any(chunk):
        return np.zeros(num_bars, dtype=np.float32)

    n = len(chunk)
    win, win_sum, idx_edges, tilt, sm_kernel = _get_fft_spec_tables(n, sr, num_bars)
    windowed = np.asarray(chunk, dtype=np.float32) * win
    mag = np.abs(np.fft.rfft(windowed)) / win_sum

    bands = np.zeros(num_bars, dtype=np.float32)
    max_idx = len(mag) - 1
    for i in range(num_bars):
        lo = min(max_idx, int(idx_edges[i]))
        hi = min(max_idx + 1, max(lo + 1, int(idx_edges[i + 1])))
        seg = mag[lo:hi]
        bands[i] = float(np.max(seg) * 0.72 + np.mean(seg) * 0.28) if len(seg) > 0 else 0.0

    # 聽覺頻率斜率補償（低頻飽滿不過載、中高頻細節清脆）
    comp = bands * tilt

    # 對數 dB 轉換：把 -56dB ~ -6dB 映射到 [0, 1]，搭配 1.38 反差曲線兼顧飽滿度與重拍衝擊！
    db = 20.0 * np.log10(comp + 1e-6)
    norm = np.clip((db + 56.0) / 50.0, 0.0, 1.0)
    shaped = np.power(norm, 1.38) * (98.0 * scale)

    # 輕量空間平滑保留尖銳峰谷
    heights = np.convolve(shaped, sm_kernel, mode="same")
    return np.clip(heights, 0.0, 105.0 * scale).astype(np.float32)


class PeakHoldTracker:
    """追蹤每根音浪柱的平滑高度與混音台慣性峰值浮點（Peak Hold 重力回落）。"""
    def __init__(self, num_bars: int):
        self.num_bars = num_bars
        self.heights = np.zeros(num_bars, dtype=np.float32)
        self.peaks = np.zeros(num_bars, dtype=np.float32)
        self.peak_vel = np.zeros(num_bars, dtype=np.float32)

    def reset(self) -> None:
        """重置波形高度與慣性峰值紀錄（供編碼器 fallback 重試時從頭起算）。"""
        self.heights.fill(0.0)
        self.peaks.fill(0.0)
        self.peak_vel.fill(0.0)

    def update(self, target: np.ndarray, gravity: float = 0.85) -> Tuple[np.ndarray, np.ndarray]:
        if len(target) != self.num_bars:
            self.num_bars = len(target)
            self.heights = np.zeros(self.num_bars, dtype=np.float32)
            self.peaks = np.zeros(self.num_bars, dtype=np.float32)
            self.peak_vel = np.zeros(self.num_bars, dtype=np.float32)

        # 極速爆發抬升（0.82）、柔順律動回落（0.70），打擊樂拍點感超強！
        rising = target > self.heights
        self.heights = np.where(rising, self.heights * 0.18 + target * 0.82, self.heights * 0.70 + target * 0.30)

        # 峰值浮點被推高時短暫懸停再優雅墜落
        hit = self.heights >= self.peaks
        self.peaks = np.where(hit, self.heights, np.maximum(0.0, self.peaks - self.peak_vel))
        self.peak_vel = np.where(hit, 0.0, np.minimum(7.5, self.peak_vel + gravity))
        return self.heights, self.peaks


def _smooth_curve_points(xs: np.ndarray, ys: np.ndarray, steps_per_seg: int = 5) -> List[Tuple[float, float]]:
    """使用 Catmull-Rom 樣條內插產生極致滑順的絲綢波形點列。"""
    n = len(xs)
    if n < 3:
        return list(zip(xs.tolist(), ys.tolist()))
    pts: List[Tuple[float, float]] = []
    for i in range(n - 1):
        x0, y0 = xs[max(0, i - 1)], ys[max(0, i - 1)]
        x1, y1 = xs[i], ys[i]
        x2, y2 = xs[i + 1], ys[i + 1]
        x3, y3 = xs[min(n - 1, i + 2)], ys[min(n - 1, i + 2)]
        for s in range(steps_per_seg):
            u = s / steps_per_seg
            u2 = u * u
            u3 = u2 * u
            px = 0.5 * ((2 * x1) + (-x0 + x2) * u + (2 * x0 - 5 * x1 + 4 * x2 - x3) * u2 + (-x0 + 3 * x1 - 3 * x2 + x3) * u3)
            py = 0.5 * ((2 * y1) + (-y0 + y2) * u + (2 * y0 - 5 * y1 + 4 * y2 - y3) * u2 + (-y0 + 3 * y1 - 3 * y2 + x3 * 0 + y3) * u3)
            pts.append((float(px), float(py)))
    pts.append((float(xs[-1]), float(ys[-1])))
    return pts


def draw_waveform_on_overlay(
    overlay: Image.Image,
    W: int,
    H: int,
    heights: np.ndarray,
    wave_style: str,
    color_label: str,
    cd_center_x: int,
    cd_center_y: int,
    cd_diameter: int,
    enable_cd: bool,
    wave_cy: int,
    wave_bot_y: int,
    peaks: Optional[np.ndarray] = None,
    wave_width_pct: int = 86,
) -> None:
    """
    旗艦級霓虹發光音浪渲染引擎（1080p 正式輸出與低解析度預覽自動等比縮放，絕不頂格裁切）：
    - 雙層高斯 Bloom（緊緻核心輝光 + 廣域氛圍光暈）
    - 每根光柱漸層能量段 + 亮白等離子內核 + 混音台慣性發光峰值星點
    - 三層漸層色流體「絲綢霓虹雙波」與重拍衝擊波「黑膠星環脈衝」
    """
    c1, c2, glow_c = get_theme_colors(color_label)
    num_bars = len(heights)
    if num_bars <= 0:
        return

    wave_key = normalize_wave_style_key(wave_style)
    # 統一規則（CPU / GPU / 預覽一致）：「圍繞 CD 環形聲浪」在關閉 CD 時不繪製
    if wave_key == "circular_cd" and not enable_cd:
        return

    scale_k = min(W, H) / 1080.0
    # 統一把 0~100 標準能量等比映射到當前畫布解析度（解決預覽與正式輸出比例不一致問題！）
    h_arr = np.asarray(heights, dtype=np.float32) * scale_k
    p_arr = (np.asarray(peaks, dtype=np.float32) * scale_k) if (peaks is not None and len(peaks) == num_bars) else None

    # 1/4 縮放雙層發光畫布（搭配局部 bbox 裁切模糊，較舊版快 8~10 倍且 Bloom 光暈絲滑度一致！）
    gw = max(120, W // 4)
    gh = max(120, H // 4)
    sx = gw / max(1, W)
    sy = gh / max(1, H)
    glow_canvas = Image.new("RGBA", (gw, gh), (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(glow_canvas)

    # 僅 silk_dual 含多層半透明重疊多邊形需獨立 core_layer；其餘模式先疊好光暈再直畫 overlay 省去全螢幕合成！
    use_separate_core = (wave_key == "silk_dual")
    core_layer = Image.new("RGBA", (W, H), (0, 0, 0, 0)) if use_separate_core else None
    white_tint = (255, 255, 255)
    bass_energy = float(np.mean(h_arr[: max(3, num_bars // 8)]))

    def _apply_glow_to_overlay():
        gb0 = glow_canvas.getbbox()
        if gb0 is None:
            return
        if wave_key == "minimal_line":
            blur_tight = max(0.9, 1.4 * scale_k)
            blur_wide = max(1.6, 2.8 * scale_k)
        else:
            blur_tight = max(1.4, 2.7 * scale_k)
            blur_wide = max(3.2, 7.2 * scale_k)
        pad = int(math.ceil(blur_wide * 2.6)) + 2
        cx0 = max(0, gb0[0] - pad)
        cy0 = max(0, gb0[1] - pad)
        cx1 = min(gw, gb0[2] + pad)
        cy1 = min(gh, gb0[3] + pad)
        sub_g = glow_canvas.crop((cx0, cy0, cx1, cy1))

        glow_tight_s = sub_g.filter(ImageFilter.GaussianBlur(radius=blur_tight))
        glow_wide_s = sub_g.filter(ImageFilter.GaussianBlur(radius=blur_wide))
        a_band = glow_wide_s.getchannel("A").point(lambda a: (a * 140) >> 8)
        glow_wide_s.putalpha(a_band)
        glow_merged_s = Image.alpha_composite(glow_wide_s, glow_tight_s)

        fx0 = max(0, int(math.floor(cx0 / sx)) - 1)
        fy0 = max(0, int(math.floor(cy0 / sy)) - 1)
        fx1 = min(W, int(math.ceil(cx1 / sx)) + 1)
        fy1 = min(H, int(math.ceil(cy1 / sy)) + 1)
        if fx1 > fx0 and fy1 > fy0:
            glow_patch = glow_merged_s.resize((fx1 - fx0, fy1 - fy0), Image.Resampling.BILINEAR)
            _safe_alpha_paste(overlay, glow_patch, fx0, fy0)

    # 非 silk_dual 先收集繪圖或分兩階段：此處透過 deferred list 或先畫 gdraw 再疊光暈再畫 overlay
    # 為保持程式碼精簡零重複，所有非 silk_dual 的 core 畫筆先記錄待執行動作，光暈貼完立刻直畫到 overlay！
    if use_separate_core:
        draw = ImageDraw.Draw(core_layer)
    else:
        class _DeferredDraw:
            __slots__ = ("ops",)
            def __init__(self):
                self.ops = []
            def line(self, *a, **kw):
                self.ops.append(("line", a, kw))
            def ellipse(self, *a, **kw):
                self.ops.append(("ellipse", a, kw))
            def rounded_rectangle(self, *a, **kw):
                self.ops.append(("rounded_rectangle", a, kw))
            def rectangle(self, *a, **kw):
                self.ops.append(("rectangle", a, kw))
            def polygon(self, *a, **kw):
                self.ops.append(("polygon", a, kw))
        draw = _DeferredDraw()

    if wave_key == "circular_cd":
        base_r = cd_diameter // 2 + max(5, int(round(14 * scale_k)))
        # 依 CD 圓心到最近畫布邊緣的距離自動夾緊最大光柱長度，絕不衝出畫面被裁切！
        edge_clear = min(cd_center_x, W - cd_center_x, cd_center_y, H - cd_center_y) - base_r - max(10, int(round(20 * scale_k)))
        max_h = max(18, min(max(30, int(round(96 * scale_k))), int(edge_clear)))
        lw = max(2, int(round(4.0 * scale_k)))
        glw = max(2, int(round(lw * sx * 2.5)))

        # 重拍擴散雙衝擊光環（隨低音鼓點呼吸擴張）
        pulse_r1 = base_r + min(max_h * 0.55, bass_energy * 0.72)
        pulse_r2 = base_r + min(max_h * 0.90, bass_energy * 1.15)
        gdraw.ellipse(
            [int((cd_center_x - pulse_r1) * sx), int((cd_center_y - pulse_r1) * sy), int((cd_center_x + pulse_r1) * sx), int((cd_center_y + pulse_r1) * sy)],
            outline=(glow_c[0], glow_c[1], glow_c[2], 185),
            width=max(2, int(round(5 * sx))),
        )
        if bass_energy > 28 * scale_k:
            draw.ellipse(
                [int(cd_center_x - pulse_r2), int(cd_center_y - pulse_r2), int(cd_center_x + pulse_r2), int(cd_center_y + pulse_r2)],
                outline=(c2[0], c2[1], c2[2], 70),
                width=max(1, int(round(1.6 * scale_k))),
            )
        draw.ellipse(
            [int(cd_center_x - base_r), int(cd_center_y - base_r), int(cd_center_x + base_r), int(cd_center_y + base_r)],
            outline=(c1[0], c1[1], c1[2], 185),
            width=max(1, int(round(2.2 * scale_k))),
        )

        # 低頻置頂對稱環繞（NCS / Trap Nation 經典構圖）
        half = num_bars // 2
        ring_h = np.concatenate([h_arr[:half], h_arr[: num_bars - half][::-1]])
        ring_p = np.concatenate([p_arr[:half], p_arr[: num_bars - half][::-1]]) if p_arr is not None else None

        for i, h in enumerate(ring_h):
            ratio = abs((i / max(1, num_bars - 1)) * 2.0 - 1.0)
            rgb = _lerp_rgb(c1, c2, ratio)
            tip_rgb = _lerp_rgb(rgb, white_tint, 0.62)
            angle_rad = (i / num_bars) * (2.0 * math.pi) - math.pi / 2.0
            h_out = max(3, int(min(h * 1.15, max_h)))
            h_in = max(1, int(h_out * 0.14))
            cos_a = math.cos(angle_rad)
            sin_a = math.sin(angle_rad)

            x0 = int(cd_center_x + (base_r - h_in) * cos_a)
            y0 = int(cd_center_y + (base_r - h_in) * sin_a)
            xm = int(cd_center_x + (base_r + h_out * 0.62) * cos_a)
            ym = int(cd_center_y + (base_r + h_out * 0.62) * sin_a)
            x2 = int(cd_center_x + (base_r + h_out) * cos_a)
            y2 = int(cd_center_y + (base_r + h_out) * sin_a)

            gdraw.line([(int(x0 * sx), int(y0 * sy)), (int(x2 * sx), int(y2 * sy))], fill=(rgb[0], rgb[1], rgb[2], 235), width=glw)
            draw.line([(x0, y0), (x2, y2)], fill=(rgb[0], rgb[1], rgb[2], 242), width=lw)
            draw.line([(xm, ym), (x2, y2)], fill=(tip_rgb[0], tip_rgb[1], tip_rgb[2], 225), width=max(1, int(lw * 0.65)))

            tip_h = max(h_out, int(min(ring_p[i] * 1.15, max_h))) if ring_p is not None else h_out
            if tip_h > max(6, int(14 * scale_k)):
                tx = int(cd_center_x + (base_r + tip_h + max(3, int(6 * scale_k))) * cos_a)
                ty = int(cd_center_y + (base_r + tip_h + max(3, int(6 * scale_k))) * sin_a)
                pr = max(1, int(round(2.6 * scale_k)))
                gdraw.ellipse((int((tx - pr * 2) * sx), int((ty - pr * 2) * sy), int((tx + pr * 2) * sx), int((ty + pr * 2) * sy)), fill=(255, 255, 255, 190))
                draw.ellipse((tx - pr, ty - pr, tx + pr, ty + pr), fill=(255, 255, 255, 245))

    elif wave_key == "silk_dual":
        margin = max(24, int(W * 0.045))
        ctrl_n = 40
        half = num_bars // 2
        # 中央放低中頻重拍、兩側平滑遞減成電影級流體光帶
        mirrored = np.concatenate([h_arr[:half][::-1], h_arr[: num_bars - half]])
        idx_sample = np.linspace(0, len(mirrored) - 1, ctrl_n).astype(int)
        vals = mirrored[idx_sample]
        taper = np.sin(np.linspace(0.0, math.pi, ctrl_n)) ** 0.68
        max_amp = max(34, int(round(132 * scale_k)))

        xs = np.linspace(margin, W - margin, ctrl_n)
        amp_outer = np.clip(vals * 1.38 * taper + 4.0 * scale_k * taper, 2.0 * scale_k, max_amp)
        amp_mid = np.clip(np.roll(vals, 2) * 1.02 * taper + 3.0 * scale_k * taper, 1.5 * scale_k, max_amp * 0.82)
        amp_core = np.clip(np.roll(vals, -2) * 0.58 * taper + 2.0 * scale_k * taper, 1.0 * scale_k, max_amp * 0.52)

        pts_t1 = _smooth_curve_points(xs, wave_cy - amp_outer, steps_per_seg=4)
        pts_b1 = _smooth_curve_points(xs, wave_cy + amp_outer, steps_per_seg=4)
        pts_t2 = _smooth_curve_points(xs, wave_cy - amp_mid, steps_per_seg=4)
        pts_b2 = _smooth_curve_points(xs, wave_cy + amp_mid, steps_per_seg=4)
        pts_t3 = _smooth_curve_points(xs, wave_cy - amp_core, steps_per_seg=4)
        pts_b3 = _smooth_curve_points(xs, wave_cy + amp_core, steps_per_seg=4)

        # 三層半透明極光漸層絲綢面
        draw.polygon(pts_t1 + pts_b1[::-1], fill=(c2[0], c2[1], c2[2], 38))
        draw.polygon(pts_t2 + pts_b2[::-1], fill=(c1[0], c1[1], c1[2], 54))
        draw.polygon(pts_t3 + pts_b3[::-1], fill=(glow_c[0], glow_c[1], glow_c[2], 42))

        # 逐段漸層色霓虹發光輪廓線（左 c1 → 中亮色 → 右 c2，告別單調純色線！）
        n_pts = len(pts_t1)
        lw1 = max(2, int(round(3.4 * scale_k)))
        lw2 = max(1, int(round(2.2 * scale_k)))
        lw3 = max(1, int(round(1.5 * scale_k)))
        glw = max(2, int(round(6.5 * sx)))
        seg_stride = max(1, n_pts // 28)
        for s_i in range(0, n_pts - 1, seg_stride):
            e_i = min(n_pts, s_i + seg_stride + 1)
            ratio = s_i / max(1, n_pts - 1)
            col_top = _lerp_rgb(c1, c2, ratio)
            col_bot = _lerp_rgb(c2, c1, ratio)
            col_hi = _lerp_rgb(col_top, white_tint, 0.60)

            seg_t1 = pts_t1[s_i:e_i]
            seg_b1 = pts_b1[s_i:e_i]
            seg_t2 = pts_t2[s_i:e_i]
            seg_b2 = pts_b2[s_i:e_i]
            seg_t3 = pts_t3[s_i:e_i]
            seg_b3 = pts_b3[s_i:e_i]

            gdraw.line([(int(px * sx), int(py * sy)) for px, py in seg_t1], fill=(col_top[0], col_top[1], col_top[2], 240), width=glw)
            gdraw.line([(int(px * sx), int(py * sy)) for px, py in seg_b1], fill=(col_bot[0], col_bot[1], col_bot[2], 225), width=glw)
            gdraw.line([(int(px * sx), int(py * sy)) for px, py in seg_t2], fill=(glow_c[0], glow_c[1], glow_c[2], 185), width=max(2, glw - 1))

            draw.line(seg_t1, fill=(col_top[0], col_top[1], col_top[2], 250), width=lw1)
            draw.line(seg_b1, fill=(col_bot[0], col_bot[1], col_bot[2], 240), width=lw1)
            draw.line(seg_t2, fill=(col_hi[0], col_hi[1], col_hi[2], 210), width=lw2)
            draw.line(seg_b2, fill=(col_hi[0], col_hi[1], col_hi[2], 175), width=lw2)
            draw.line(seg_t3, fill=(255, 255, 255, 195), width=lw3)
            draw.line(seg_b3, fill=(255, 255, 255, 150), width=lw3)

        # 中央發光地平線 + 波峰高光星點
        draw.line([(margin, wave_cy), (W - margin, wave_cy)], fill=(255, 255, 255, 95), width=max(1, int(round(1.5 * scale_k))))
        pr = max(1, int(round(2.4 * scale_k)))
        for idx_k in range(2, ctrl_n - 2, 2):
            if amp_outer[idx_k] > max(12 * scale_k, amp_outer[idx_k - 1]) and amp_outer[idx_k] >= amp_outer[idx_k + 1]:
                kx, ky = int(xs[idx_k]), int(wave_cy - amp_outer[idx_k] - max(3, int(5 * scale_k)))
                gdraw.ellipse((int((kx - pr * 2) * sx), int((ky - pr * 2) * sy), int((kx + pr * 2) * sx), int((ky + pr * 2) * sy)), fill=(255, 255, 255, 210))
                draw.ellipse((kx - pr, ky - pr, kx + pr, ky + pr), fill=(255, 255, 255, 245))

    elif wave_key == "bottom_spectrum":
        margin = max(24, int(W * 0.05))
        usable_w = W - 2 * margin
        bar_pitch = usable_w / num_bars
        bar_w = max(3, int(bar_pitch * 0.62))
        rad = max(1, bar_w // 2)
        max_h = max(42, int(round(168 * scale_k)))
        cap_h = max(2, int(round(4.5 * scale_k)))
        cap_gap = max(3, int(round(6.5 * scale_k)))

        # 底部微光玻璃地板基準線
        gdraw.line([(int(margin * sx), int(wave_bot_y * sy)), (int((W - margin) * sx), int(wave_bot_y * sy))], fill=(c1[0], c1[1], c1[2], 180), width=max(2, int(round(4 * sx))))
        draw.line([(margin, wave_bot_y + 1), (W - margin, wave_bot_y + 1)], fill=(255, 255, 255, 130), width=max(1, int(round(1.8 * scale_k))))

        for i, h in enumerate(h_arr):
            t_col = i / max(1, num_bars - 1)
            rgb = _lerp_rgb(c1, c2, t_col)
            mid_rgb = _lerp_rgb(rgb, glow_c, 0.45)
            top_rgb = _lerp_rgb(rgb, white_tint, 0.68)
            x = int(margin + i * bar_pitch)
            h_clamped = max(4, int(min(h * 1.55, max_h)))
            y_top = wave_bot_y - h_clamped

            # 1. 霓虹光暈柱
            gdraw.rectangle(
                [int(x * sx), int(y_top * sy), max(int(x * sx) + 1, int((x + bar_w) * sx)), int(wave_bot_y * sy)],
                fill=(rgb[0], rgb[1], rgb[2], 225),
            )
            # 2. 玻璃地板鏡像倒影
            refl_h = max(2, int(h_clamped * 0.30))
            draw.rounded_rectangle([x, wave_bot_y + 3, x + bar_w, wave_bot_y + 3 + refl_h], radius=rad, fill=(rgb[0], rgb[1], rgb[2], 62))
            # 3. 三段式縱向能量漸層柱（底座飽和 → 中段發光 → 頂部白熱）
            draw.rounded_rectangle([x, y_top, x + bar_w, wave_bot_y], radius=rad, fill=(rgb[0], rgb[1], rgb[2], 235))
            if h_clamped > 10:
                mid_y = wave_bot_y - int(h_clamped * 0.45)
                draw.rounded_rectangle([x, y_top, x + bar_w, mid_y], radius=rad, fill=(mid_rgb[0], mid_rgb[1], mid_rgb[2], 215))
            if h_clamped > 16 and bar_w >= 4:
                hi_y = y_top + max(3, int(h_clamped * 0.28))
                draw.rounded_rectangle([x + 1, y_top + 1, max(x + 1, x + bar_w - 1), hi_y], radius=max(1, rad - 1), fill=(top_rgb[0], top_rgb[1], top_rgb[2], 210))

            # 4. 混音台慣性發光峰值浮點（Peak Hold Cap）
            pk_val = float(p_arr[i]) if p_arr is not None else float(h)
            pk_h = max(h_clamped, int(min(pk_val * 1.55, max_h)))
            py_cap = wave_bot_y - pk_h - cap_gap
            gdraw.rectangle([int(x * sx), int((py_cap - cap_h) * sy), max(int(x * sx) + 1, int((x + bar_w) * sx)), int(py_cap * sy)], fill=(255, 255, 255, 190))
            draw.rounded_rectangle([x, py_cap - cap_h, x + bar_w, py_cap], radius=max(1, cap_h // 2), fill=(255, 255, 255, 245))

    elif wave_key == "symmetric_neon":
        margin = max(24, int(W * 0.055))
        usable_w = W - 2 * margin
        half = num_bars // 2
        mirrored = np.concatenate([h_arr[:half][::-1], h_arr[: num_bars - half]])
        mirrored_pk = np.concatenate([p_arr[:half][::-1], p_arr[: num_bars - half]]) if p_arr is not None else None

        bar_pitch = usable_w / num_bars
        bar_w = max(3, int(bar_pitch * 0.58))
        rad = max(1, bar_w // 2)
        max_h = max(34, int(round(126 * scale_k)))
        dot_r = max(1, int(round(2.5 * scale_k)))
        dot_gap = max(4, int(round(8 * scale_k)))

        # 中央霓虹等離子地平線
        gdraw.line([(int(margin * sx), int(wave_cy * sy)), (int((W - margin) * sx), int(wave_cy * sy))], fill=(c1[0], c1[1], c1[2], 200), width=max(2, int(round(5 * sx))))
        draw.line([(margin, wave_cy), (W - margin, wave_cy)], fill=(255, 255, 255, 165), width=max(1, int(round(1.6 * scale_k))))

        for i, h in enumerate(mirrored):
            dist_center = abs(i - num_bars / 2.0) / max(1.0, num_bars / 2.0)
            rgb = _lerp_rgb(c1, c2, dist_center)
            core_rgb = _lerp_rgb(rgb, white_tint, 0.68)
            x = int(margin + i * bar_pitch)
            taper = 0.24 + 0.76 * (math.sin(math.pi * (i / max(1, num_bars - 1))) ** 0.72)
            h_clamped = max(3, int(min(h * 1.32 * taper, max_h)))

            # 1. 真實高斯光暈底層
            gdraw.rectangle(
                [int(x * sx), int((wave_cy - h_clamped) * sy), max(int(x * sx) + 1, int((x + bar_w) * sx)), int((wave_cy + h_clamped) * sy)],
                fill=(rgb[0], rgb[1], rgb[2], 238),
            )
            # 2. 外層飽和圓角光柱
            draw.rounded_rectangle([x, wave_cy - h_clamped, x + bar_w, wave_cy + h_clamped], radius=rad, fill=(rgb[0], rgb[1], rgb[2], 240))
            # 3. 中央等離子亮白內核（強立體發光核心）
            if h_clamped > 6 and bar_w >= 4:
                inner_h = max(2, int(h_clamped * 0.54))
                draw.rounded_rectangle(
                    [x + 1, wave_cy - inner_h, x + bar_w - 1, wave_cy + inner_h],
                    radius=max(1, rad - 1),
                    fill=(core_rgb[0], core_rgb[1], core_rgb[2], 225),
                )
            # 4. 上下發光慣性峰值星點
            pk_h = max(h_clamped, int(min(mirrored_pk[i] * 1.32 * taper, max_h))) if mirrored_pk is not None else h_clamped
            if pk_h > max(7, int(14 * scale_k)):
                cx_bar = x + bar_w // 2
                draw.ellipse((cx_bar - dot_r, wave_cy - pk_h - dot_gap - dot_r, cx_bar + dot_r, wave_cy - pk_h - dot_gap + dot_r), fill=(255, 255, 255, 240))
                draw.ellipse((cx_bar - dot_r, wave_cy + pk_h + dot_gap - dot_r, cx_bar + dot_r, wave_cy + pk_h + dot_gap + dot_r), fill=(rgb[0], rgb[1], rgb[2], 210))

    elif wave_key == "minimal_line":
        # 日系極細紡錘白絲線（支援 40%~100% 自訂長度，與 GPU Shader u_wave_mode==6 嚴格幾何對齊）
        w_frac = max(0.35, min(1.0, float(wave_width_pct) / 100.0))
        margin = int(round(W * (1.0 - w_frac) * 0.5))
        span_w = max(1.0, float(W - 2 * margin))
        taper_spread = max(0.38, min(0.84, 0.38 + (w_frac - 0.40) * 0.72))
        line_tint = _lerp_rgb((255, 255, 255), c1, 0.18)
        base_lw = max(1, int(round(1.6 * scale_k)))
        gdraw.line(
            [(int(margin * sx), int(wave_cy * sy)), (int((W - margin) * sx), int(wave_cy * sy))],
            fill=(line_tint[0], line_tint[1], line_tint[2], 120),
            width=max(1, int(round(2.0 * sx))),
        )
        draw.line(
            [(margin, wave_cy), (W - margin, wave_cy)],
            fill=(255, 255, 255, 212),
            width=base_lw,
        )
        n_fil = max(60, int(round(78 * w_frac)))
        max_hh = min(W, H) * 0.052
        raw_h_norm = np.clip(np.asarray(heights, dtype=np.float32) / 100.0, 0.0, 1.0)
        fil_lw = max(1, int(round(1.5 * scale_k)))
        glow_rgb_mix = _lerp_rgb(glow_c, (255, 255, 255), 0.65)
        for fi in range(n_fil + 1):
            rel_x = fi / float(n_fil)
            dist_c = abs(rel_x - 0.5) * 2.0
            taper = math.exp(-((dist_c / taper_spread) ** 2.8))
            if taper <= 0.015:
                continue
            s_pos = min(1.0, dist_c * 1.35) * max(1, num_bars - 1)
            i0 = int(math.floor(s_pos))
            i1 = min(num_bars - 1, i0 + 1)
            fr = s_pos - i0
            h_norm = float(raw_h_norm[i0] * (1.0 - fr) + raw_h_norm[i1] * fr)
            hh = int(round(h_norm * max_hh * taper))
            if hh <= 0:
                continue
            x_px = int(round(margin + rel_x * span_w))
            g_alpha = int(round(145 * taper))
            if g_alpha > 8:
                gdraw.line(
                    [(int(x_px * sx), int((wave_cy - hh) * sy)), (int(x_px * sx), int((wave_cy + hh) * sy))],
                    fill=(glow_rgb_mix[0], glow_rgb_mix[1], glow_rgb_mix[2], g_alpha),
                    width=max(1, int(round(2.0 * sx))),
                )
            draw.line(
                [(x_px, wave_cy - hh), (x_px, wave_cy + hh)],
                fill=(255, 255, 255, 222),
                width=fil_lw,
            )

    else:
        # 經典水平聲浪（升級為高密度精細玻璃霓虹指針 + 亮白等離子核心）
        margin = max(24, int(W * 0.045))
        usable_w = W - 2 * margin
        bar_pitch = usable_w / num_bars
        bar_w = max(2, int(bar_pitch * 0.50))
        rad = max(1, bar_w // 2)
        max_h = max(28, int(round(102 * scale_k)))
        gdraw.line([(int(margin * sx), int(wave_cy * sy)), (int((W - margin) * sx), int(wave_cy * sy))], fill=(c1[0], c1[1], c1[2], 165), width=max(2, int(round(4 * sx))))
        draw.line([(margin, wave_cy), (W - margin, wave_cy)], fill=(255, 255, 255, 145), width=max(1, int(round(1.5 * scale_k))))
        for i, h in enumerate(h_arr):
            rgb = _lerp_rgb(c1, c2, i / max(1, num_bars - 1))
            core_rgb = _lerp_rgb(rgb, white_tint, 0.60)
            x = int(margin + i * bar_pitch)
            h_clamped = max(2, int(min(h * 1.15, max_h)))
            gdraw.rectangle([int(x * sx), int((wave_cy - h_clamped) * sy), max(int(x * sx) + 1, int((x + bar_w) * sx)), int((wave_cy + h_clamped) * sy)], fill=(rgb[0], rgb[1], rgb[2], 225))
            draw.rounded_rectangle([x, wave_cy - h_clamped, x + bar_w, wave_cy + h_clamped], radius=rad, fill=(rgb[0], rgb[1], rgb[2], 238))
            if h_clamped > 6 and bar_w >= 4:
                ih = max(2, int(h_clamped * 0.50))
                draw.rounded_rectangle([x + 1, wave_cy - ih, x + bar_w - 1, wave_cy + ih], radius=max(1, rad - 1), fill=(core_rgb[0], core_rgb[1], core_rgb[2], 215))

    # 1. 先將 1/4 局部裁切合併後的雙層霓虹 Bloom 貼到 overlay
    _apply_glow_to_overlay()

    # 2. 再將銳利聲浪核心直接繪製於 overlay（免去全螢幕 core_layer 記憶體配置與合成！）
    if use_separate_core and core_layer is not None:
        cb = core_layer.getbbox()
        if cb is not None:
            _safe_alpha_paste(overlay, core_layer.crop(cb), cb[0], cb[1])
    else:
        ov_draw = ImageDraw.Draw(overlay)
        for op_name, args, kwargs in draw.ops:
            getattr(ov_draw, op_name)(*args, **kwargs)


def draw_progress_bar_on_overlay(
    overlay: Image.Image,
    pb_x1: int,
    pb_y: int,
    pb_w: int,
    t: float,
    duration: float,
    color_label: str,
    font_time: ImageFont.ImageFont,
) -> Tuple[int, int, int, int]:
    """繪製現代圓角漸層時間進度條（含目前時間與總時長、發光進度點）。"""
    draw = ImageDraw.Draw(overlay)
    c1, c2, glow_c = get_theme_colors(color_label)
    pb_x2 = pb_x1 + pb_w
    dur = max(0.1, float(duration))
    ratio = min(max(t / dur, 0.0), 1.0)
    dot_x = int(pb_x1 + ratio * pb_w)

    cur_str = f"{int(t // 60):02d}:{int(t % 60):02d}"
    tot_str = f"{int(dur // 60):02d}:{int(dur % 60):02d}" if duration > 0 else "--:--"

    # 圓角軌道與發光播放頭尺寸（先計算以便為上方時間數字保留足夠間距，避免數字底部被軌道／圓點吃掉）
    bar_h = max(3, min(6, int(round(pb_w * 0.018))))
    rad_b = max(1, bar_h // 2)
    r_glow = max(5, min(13, int(round(pb_w * 0.036))))
    r_dot = max(3, min(8, int(round(pb_w * 0.022))))

    # 時間文字（左目前 / 右總時長，以真實字形底部 tb[3] 對齊並避開播放頭光環，徹底避免重疊吃字）
    tb_cur = draw.textbbox((0, 0), cur_str, font=font_time)
    tb_tot = draw.textbbox((0, 0), tot_str, font=font_time)
    tot_w = tb_tot[2] - tb_tot[0]
    max_bottom = max(int(tb_cur[3]), int(tb_tot[3]), 12)
    min_top = min(int(tb_cur[1]), int(tb_tot[1]))
    gap = max(6, int(round(pb_w * 0.024)))
    ty = pb_y - max(r_glow, r_dot, rad_b) - gap - max_bottom

    cur_x = pb_x1 - int(tb_cur[0])
    tot_x = pb_x2 - tot_w - int(tb_tot[0])
    draw.text((cur_x + 1, ty + 1), cur_str, font=font_time, fill=(0, 0, 0, 160))
    draw.text((cur_x, ty), cur_str, font=font_time, fill=(255, 255, 255, 245))
    draw.text((tot_x + 1, ty + 1), tot_str, font=font_time, fill=(0, 0, 0, 140))
    draw.text((tot_x, ty), tot_str, font=font_time, fill=(210, 218, 240, 195))

    # 圓角軌道底槽
    draw.rounded_rectangle([pb_x1, pb_y - rad_b, pb_x2, pb_y + rad_b], radius=rad_b, fill=(255, 255, 255, 65))

    # 已播放高亮進度段
    if dot_x > pb_x1 + 2:
        draw.rounded_rectangle(
            [pb_x1, pb_y - rad_b - 1, dot_x, pb_y + rad_b + 1],
            radius=rad_b + 1,
            fill=(glow_c[0], glow_c[1], glow_c[2], 95),
        )
        draw.rounded_rectangle(
            [pb_x1, pb_y - rad_b, dot_x, pb_y + rad_b],
            radius=rad_b,
            fill=(c1[0], c1[1], c1[2], 245),
        )

    # 發光播放頭光環
    draw.ellipse((dot_x - r_glow, pb_y - r_glow, dot_x + r_glow, pb_y + r_glow), fill=(glow_c[0], glow_c[1], glow_c[2], 80))
    draw.ellipse((dot_x - r_dot, pb_y - r_dot, dot_x + r_dot, pb_y + r_dot), fill=(255, 255, 255, 255), outline=(c1[0], c1[1], c1[2], 255), width=max(1, r_dot // 4))

    return (pb_x1 - 16, ty + min_top - 6, pb_x2 + 16, pb_y + r_glow + 8)


def wrap_text_lines(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont, max_width: int) -> List[str]:
    """
    長句智慧均衡斷行（兼顧中文與英文單字邊界，徹底避免第二行只剩 1~2 個孤立字！）。
    """
    text = text.strip()
    if not text:
        return []
    bbox = draw.textbbox((0, 0), text, font=font)
    full_w = bbox[2] - bbox[0]
    if full_w <= max_width:
        return [text]

    # 預估最少需要的行數，並計算對稱均衡目標寬度
    n_lines_est = max(2, int(math.ceil(full_w / max(1.0, float(max_width)))))
    balanced_w = min(max_width, int((full_w / n_lines_est) * 1.14))

    is_latin = (" " in text and sum(c.isascii() for c in text) > len(text) * 0.6)
    tokens = text.split(" ") if is_latin else list(text)
    joiner = " " if is_latin else ""

    # 若中文句含自然空白分隔且剛好適合分成兩句，優先在接近中點的空白處切開
    if not is_latin and n_lines_est == 2 and " " in text:
        mid = len(text) // 2
        spaces = [idx for idx, ch in enumerate(text) if ch == " "]
        best_sp = min(spaces, key=lambda idx: abs(idx - mid))
        p1, p2 = text[:best_sp].strip(), text[best_sp + 1:].strip()
        if p1 and p2:
            w1 = draw.textbbox((0, 0), p1, font=font)
            w2 = draw.textbbox((0, 0), p2, font=font)
            if (w1[2] - w1[0]) <= max_width and (w2[2] - w2[0]) <= max_width:
                return [p1, p2]

    def _greedy_pack(limit_w: int) -> List[str]:
        out: List[str] = []
        curr = ""
        for tok in tokens:
            cand = f"{curr}{joiner}{tok}" if curr else tok
            cb = draw.textbbox((0, 0), cand, font=font)
            if (cb[2] - cb[0]) <= limit_w or not curr:
                curr = cand
            else:
                out.append(curr)
                curr = tok
        if curr:
            out.append(curr)
        return out

    lines = _greedy_pack(balanced_w)
    # 若均衡寬度反而多擠出額外一行，放寬回 max_width
    if len(lines) > n_lines_est:
        lines = _greedy_pack(max_width)
    return lines


def compute_fade_alpha(t: float, start_sec: float, end_sec: float, fade_sec: float = 0.18) -> float:
    """計算平滑淡入淡出透明度 (0.0 ~ 1.0)。"""
    dur = max(0.05, end_sec - start_sec)
    eff_fade = min(fade_sec, dur * 0.35)
    if eff_fade <= 0.01:
        return 1.0
    if t < start_sec + eff_fade:
        return max(0.0, min(1.0, (t - start_sec) / eff_fade))
    if t > end_sec - eff_fade:
        return max(0.0, min(1.0, (end_sec - t) / eff_fade))
    return 1.0


def _compute_karaoke_progress(
    t: float,
    sub_start: float,
    sub_end: float,
    main_text: str,
    ai_words: Optional[List[Dict]],
) -> float:
    total_chars = len(main_text)
    if total_chars == 0:
        return 0.0

    if not ai_words:
        ratio = max(0.0, min(1.0, (t - sub_start) / max(0.1, sub_end - sub_start)))
        return ratio * total_chars

    non_space_prog = 0.0
    for w in ai_words:
        w_len = len(w["word"].strip())
        if w_len <= 0:
            continue
        ws = float(w["start"])
        we = max(ws + 0.03, float(w["end"]))
        if t >= we:
            non_space_prog += w_len
        elif t > ws:
            non_space_prog += w_len * ((t - ws) / (we - ws))
            break
        else:
            break

    target_int = int(non_space_prog)
    frac = non_space_prog - target_int
    non_space_seen = 0
    for idx, ch in enumerate(main_text):
        if not ch.isspace():
            if non_space_seen == target_int:
                return min(float(total_chars), idx + frac)
            non_space_seen += 1
    return float(total_chars)


class SubtitleLayerCache:
    """快取靜態字幕與柔光圖層（避免同一句連續 70~100 幀重複計算 GaussianBlur）。"""
    def __init__(self, max_items: int = 32):
        self.max_items = max_items
        self._cache: OrderedDict = OrderedDict()

    def get(self, key):
        if key in self._cache:
            self._cache.move_to_end(key)
            return self._cache[key]
        return None

    def put(self, key, value):
        self._cache[key] = value
        self._cache.move_to_end(key)
        while len(self._cache) > self.max_items:
            self._cache.popitem(last=False)

    def clear(self):
        self._cache.clear()


def _render_styled_text_patch(
    lines: List[str],
    font: ImageFont.ImageFont,
    text_rgb: Tuple[int, int, int],
    glow_rgb: Tuple[int, int, int],
    enable_glow: bool,
    stroke_width: int = 2,
    line_spacing: int = 12,
    airy_soft_glow: bool = False,
) -> Tuple[Image.Image, int, int, List[Tuple[int, int, int, int]]]:
    """
    繪製文字圖層：
      - 一般模式：帶細緻深色描邊 + 真實高斯模糊柔光陰影。
      - airy_soft_glow=True（日系無邊柔光模式）：0 黑描邊、0 黑陰影，改以雙層高明度暖白柔焦光暈襯底，
        疊在淺色毛衣／天空背景上依然通透乾淨不發黑。
    """
    eff_stroke = 0 if airy_soft_glow else stroke_width
    dummy = Image.new("RGBA", (16, 16), (0, 0, 0, 0))
    ddraw = ImageDraw.Draw(dummy)
    line_boxes = [ddraw.textbbox((0, 0), ln, font=font, stroke_width=eff_stroke) for ln in lines]
    widths = [b[2] - b[0] for b in line_boxes]
    heights = [b[3] - b[1] for b in line_boxes]
    max_w = max(widths) if widths else 10
    total_h = sum(heights) + line_spacing * max(0, len(lines) - 1)

    pad = 26 if (enable_glow or airy_soft_glow) else 10
    pw = max_w + pad * 2
    ph = total_h + pad * 2
    bg_init = (255, 255, 255, 0) if airy_soft_glow else (0, 0, 0, 0)
    patch = Image.new("RGBA", (pw, ph), bg_init)

    line_rects: List[Tuple[int, int, int, int]] = []
    cy = pad
    for w, h in zip(widths, heights):
        lx = (pw - w) // 2
        line_rects.append((lx, cy, lx + w, cy + h))
        cy += h + line_spacing

    if airy_soft_glow:
        halo_rgb = _lerp_rgb((255, 255, 255), glow_rgb, 0.22)
        # 關鍵：透明底必須填滿亮白 (halo_rgb, 0)，避免 Pillow GaussianBlur 對未預乘 RGBA 將 (0,0,0) 黑底混入半透明光暈造成灰黑髒邊！
        wide_layer = Image.new("RGBA", (pw, ph), (halo_rgb[0], halo_rgb[1], halo_rgb[2], 0))
        tight_layer = Image.new("RGBA", (pw, ph), (255, 255, 255, 0))
        wdraw = ImageDraw.Draw(wide_layer)
        tdraw_g = ImageDraw.Draw(tight_layer)
        cy = pad
        for ln, w, h, b in zip(lines, widths, heights, line_boxes):
            cx = (pw - w) // 2 - b[0]
            wdraw.text(
                (cx, cy - b[1]),
                ln,
                font=font,
                fill=(halo_rgb[0], halo_rgb[1], halo_rgb[2], 170),
                stroke_width=3,
                stroke_fill=(halo_rgb[0], halo_rgb[1], halo_rgb[2], 145),
            )
            tdraw_g.text(
                (cx, cy - b[1]),
                ln,
                font=font,
                fill=(255, 255, 255, 210),
                stroke_width=1,
                stroke_fill=(255, 255, 255, 180),
            )
            cy += h + line_spacing
        wide_layer = wide_layer.filter(ImageFilter.GaussianBlur(radius=9.5))
        tight_layer = tight_layer.filter(ImageFilter.GaussianBlur(radius=3.2))
        patch = Image.alpha_composite(patch, wide_layer)
        patch = Image.alpha_composite(patch, tight_layer)
    elif enable_glow:
        glow_layer = Image.new("RGBA", (pw, ph), (0, 0, 0, 0))
        gdraw = ImageDraw.Draw(glow_layer)
        cy = pad
        for ln, w, h, b in zip(lines, widths, heights, line_boxes):
            cx = (pw - w) // 2 - b[0]
            gdraw.text(
                (cx, cy - b[1]),
                ln,
                font=font,
                fill=(glow_rgb[0], glow_rgb[1], glow_rgb[2], 220),
                stroke_width=eff_stroke + 2,
                stroke_fill=(glow_rgb[0], glow_rgb[1], glow_rgb[2], 195),
            )
            cy += h + line_spacing
        glow_layer = glow_layer.filter(ImageFilter.GaussianBlur(radius=7))
        patch = Image.alpha_composite(patch, glow_layer)

    tdraw = ImageDraw.Draw(patch)
    cy = pad
    for ln, w, h, b in zip(lines, widths, heights, line_boxes):
        cx = (pw - w) // 2 - b[0]
        if not airy_soft_glow:
            tdraw.text((cx + 2, cy - b[1] + 2), ln, font=font, fill=(0, 0, 0, 165))
        tdraw.text(
            (cx, cy - b[1]),
            ln,
            font=font,
            fill=(text_rgb[0], text_rgb[1], text_rgb[2], 255),
            stroke_width=eff_stroke,
            stroke_fill=(10, 12, 24, 235) if eff_stroke > 0 else None,
        )
        cy += h + line_spacing

    return patch, pad, pad, line_rects


def _apply_alpha_scale(img_rgba: Image.Image, alpha_scale: float) -> Image.Image:
    if alpha_scale >= 0.995:
        return img_rgba
    if alpha_scale <= 0.005:
        return Image.new("RGBA", img_rgba.size, (0, 0, 0, 0))
    out = img_rgba.copy()
    lut = [min(255, max(0, int(i * alpha_scale))) for i in range(256)]
    out.putalpha(out.getchannel("A").point(lut))
    return out


def _safe_alpha_paste(canvas: Image.Image, patch: Image.Image, x: int, y: int) -> None:
    """安全進行 alpha_composite，自動裁切負座標或超出畫布邊界區域。"""
    cw, ch = canvas.size
    pw, ph = patch.size
    if x >= cw or y >= ch or x + pw <= 0 or y + ph <= 0:
        return
    src_x1 = max(0, -x)
    src_y1 = max(0, -y)
    src_x2 = min(pw, cw - x)
    src_y2 = min(ph, ch - y)
    if src_x2 <= src_x1 or src_y2 <= src_y1:
        return
    dst_x = max(0, x)
    dst_y = max(0, y)
    if src_x1 == 0 and src_y1 == 0 and src_x2 == pw and src_y2 == ph:
        canvas.alpha_composite(patch, (dst_x, dst_y))
    else:
        canvas.alpha_composite(patch.crop((src_x1, src_y1, src_x2, src_y2)), (dst_x, dst_y))


def _measure_text_width(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont) -> float:
    if not text:
        return 0.0
    try:
        return float(draw.textlength(text, font=font))
    except Exception:
        b = draw.textbbox((0, 0), text, font=font)
        return float(max(0, b[2] - b[0]))


def draw_cinema_letterbox_on_overlay(
    overlay: Image.Image,
    W: int,
    H: int,
    accent_rgb: Tuple[int, int, int] = (255, 255, 255),
) -> None:
    """繪製 2.35:1 電影寬銀幕上下黑邊（僅套用於橫式／方形畫布，直式 9:16 自動略過）。"""
    if H > W:
        return
    bar_h = max(14, int(round(H * 0.115)))
    draw = ImageDraw.Draw(overlay)
    draw.rectangle([0, 0, W, bar_h], fill=(4, 5, 9, 252))
    draw.rectangle([0, H - bar_h, W, H], fill=(4, 5, 9, 252))
    rim = (accent_rgb[0], accent_rgb[1], accent_rgb[2], 65)
    draw.line([(0, bar_h), (W, bar_h)], fill=rim, width=1)
    draw.line([(0, H - bar_h), (W, H - bar_h)], fill=rim, width=1)


def _space_editorial_title(txt: str) -> str:
    """清理海報標題前後空白（絕不插入 \u2009 等中文字型缺字 Unicode 空格，避免 Pillow 印出 ☒ 豆腐框）。"""
    return (txt or "").strip()


def draw_editorial_poster_on_overlay(
    overlay: Image.Image,
    W: int,
    H: int,
    t: float,
    song_title: str,
    poster_subtitle: str = "",
    brand_left: str = "",
    brand_right: str = "",
    font_title: Optional[ImageFont.ImageFont] = None,
    font_sub: Optional[ImageFont.ImageFont] = None,
    font_brand: Optional[ImageFont.ImageFont] = None,
    glow_rgb: Tuple[int, int, int] = (255, 245, 248),
    offset_x: int = 0,
    offset_y: int = 0,
    is_live_preview: bool = False,
) -> Optional[Tuple[int, int, int, int]]:
    """
    日系雜誌海報常駐排版層（Editorial Poster Overlay）：
      1. 左上角直排（縦書き）中文／日文創作者品牌字（0s 起常駐、無黑邊純白柔光）
      2. 右上角橫排外文品牌字（0s 起常駐、無黑邊純白柔光）
      3. 中下方黃金視覺點（9:16 預設 y≈64%，避開底部 18% Shorts 原生 UI）全程常駐「主歌名＋外文副標」（前 1.8s 柔和淡入）
    回傳主歌名區塊外框 (x1, y1, x2, y2) 供畫布滑鼠即時拖曳。
    """
    scale_k = min(W, H) / 1080.0
    if font_title is None:
        font_title = load_serif_font("", max(22, int(round(62 * scale_k))))
    if font_sub is None:
        font_sub = load_serif_font("", max(13, int(round(25 * scale_k))))
    if font_brand is None:
        font_brand = load_serif_font("", max(14, int(round(32 * scale_k))))

    # 1. 左上直排品牌字（縦書き tategaki）
    b_left = (brand_left or "").strip()
    if b_left:
        chars = [ch for ch in b_left if not ch.isspace()]
        if chars:
            b_sz = max(12, int(getattr(font_brand, "size", 24)))
            step_y = max(14, int(round(b_sz * 1.28)))
            pad = max(14, int(round(22 * scale_k)))
            vw = b_sz + pad * 2
            vh = step_y * len(chars) + pad * 2
            halo_c = _lerp_rgb((255, 255, 255), glow_rgb, 0.22)
            v_glow = Image.new("RGBA", (vw, vh), (halo_c[0], halo_c[1], halo_c[2], 0))
            v_core = Image.new("RGBA", (vw, vh), (255, 255, 255, 0))
            vg_draw = ImageDraw.Draw(v_glow)
            vc_draw = ImageDraw.Draw(v_core)
            for idx_c, ch in enumerate(chars):
                disp_ch = "｜" if ch in ("ー", "—", "－", "-", "~", "～") else ch
                bb = vc_draw.textbbox((0, 0), disp_ch, font=font_brand)
                cw, ch_h = bb[2] - bb[0], bb[3] - bb[1]
                cx = (vw - cw) // 2 - bb[0]
                cy_c = pad + idx_c * step_y + (b_sz - ch_h) // 2 - bb[1]
                vg_draw.text(
                    (cx, cy_c),
                    disp_ch,
                    font=font_brand,
                    fill=(halo_c[0], halo_c[1], halo_c[2], 190),
                    stroke_width=2,
                    stroke_fill=(halo_c[0], halo_c[1], halo_c[2], 160),
                )
                vc_draw.text((cx, cy_c), disp_ch, font=font_brand, fill=(255, 255, 255, 246))
            v_glow = v_glow.filter(ImageFilter.GaussianBlur(radius=max(2.4, 5.8 * scale_k)))
            v_merged = Image.alpha_composite(v_glow, v_core)
            lx = max(6, int(round(W * (0.095 if H > W else 0.055))) - vw // 2)
            ly = max(6, int(round(H * 0.075)) - pad // 2)
            _safe_alpha_paste(overlay, v_merged, lx, ly)

    # 2. 右上橫排外文／副品牌字
    b_right = (brand_right or "").strip()
    if b_right:
        rp, rpx, rpy, _ = _render_styled_text_patch(
            [b_right],
            font_brand,
            text_rgb=(255, 255, 255),
            glow_rgb=glow_rgb,
            enable_glow=True,
            stroke_width=0,
            airy_soft_glow=True,
        )
        rx = max(8, int(round(W * (0.945 if H > W else 0.955))) - (rp.width - rpx))
        ry = max(6, int(round(H * 0.068)) - rpy)
        _safe_alpha_paste(overlay, _apply_alpha_scale(rp, 0.94), rx, ry)

    # 3. 中下方全程常駐主歌名 ＋ 外文副標（前 1.8s 柔和淡入，之後常駐至片尾）
    raw_t = (song_title or "").strip()
    sub_t = (poster_subtitle or "").strip()
    if "||" in raw_t:
        p_a, p_b = split_bilingual(raw_t)
        raw_t = p_a.strip()
        if not sub_t:
            sub_t = p_b.strip()

    if not raw_t:
        return None

    if is_live_preview:
        alpha = 1.0
    else:
        u_in = max(0.0, min(1.0, (float(t) - 0.05) / 1.75))
        alpha = 1.0 - (1.0 - u_in) ** 3
        if alpha <= 0.015:
            return None

    draw_tmp = ImageDraw.Draw(overlay)
    max_w = int(W * (0.84 if H > W else 0.76))
    spaced_main = _space_editorial_title(raw_t)
    main_lines = wrap_text_lines(draw_tmp, spaced_main, font_title, max_w)[:2]
    if not main_lines:
        return None

    mp, mpx, mpy, _ = _render_styled_text_patch(
        main_lines,
        font_title,
        text_rgb=(255, 255, 255),
        glow_rgb=glow_rgb,
        enable_glow=True,
        stroke_width=0,
        line_spacing=max(6, int(round(10 * scale_k))),
        airy_soft_glow=True,
    )
    if alpha < 0.999:
        mp = _apply_alpha_scale(mp, alpha)

    sp = None
    spx = spy = 0
    if sub_t:
        sub_lines = wrap_text_lines(draw_tmp, sub_t, font_sub, max_w)[:2]
        if sub_lines:
            sp_raw, spx, spy, _ = _render_styled_text_patch(
                sub_lines,
                font_sub,
                text_rgb=(255, 255, 255),
                glow_rgb=glow_rgb,
                enable_glow=True,
                stroke_width=0,
                line_spacing=max(4, int(round(6 * scale_k))),
                airy_soft_glow=True,
            )
            sp = _apply_alpha_scale(sp_raw, alpha * 0.94)

    base_cx = W // 2 + int(offset_x)
    base_cy = int(round(H * (0.585 if H > W else 0.63))) + int(offset_y)
    # 保護底部 Shorts 原生 UI 安全區（預設不超過 82% 高度，若使用者刻意大幅往下拖仍保底不超出畫面）
    main_h = mp.height - mpy * 2
    sub_h = (sp.height - spy * 2 + max(6, int(round(12 * scale_k)))) if sp is not None else 0
    total_block_h = main_h + sub_h
    min_top = max(16, int(H * 0.08))
    max_top = max(min_top, H - total_block_h - max(24, int(H * (0.18 if (H > W and offset_y == 0) else 0.06))))
    top_y = max(min_top, min(max_top, base_cy - total_block_h // 2))

    mx = int(base_cx - mp.width // 2)
    my = int(top_y - mpy)
    _safe_alpha_paste(overlay, mp, mx, my)

    x1 = mx + mpx
    y1 = my + mpy
    x2 = mx + mp.width - mpx
    y2 = my + mp.height - mpy

    if sp is not None:
        gap = max(6, int(round(11 * scale_k)))
        sx_p = int(base_cx - sp.width // 2)
        sy_p = int(y2 + gap - spy)
        _safe_alpha_paste(overlay, sp, sx_p, sy_p)
        x1 = min(x1, sx_p + spx)
        x2 = max(x2, sx_p + sp.width - spx)
        y2 = max(y2, sy_p + sp.height - spy)

    pad_box = max(6, int(round(10 * scale_k)))
    return (max(0, x1 - pad_box), max(0, y1 - pad_box), min(W, x2 + pad_box), min(H, y2 + pad_box))


def draw_intro_title_card_on_overlay(
    overlay: Image.Image,
    W: int,
    H: int,
    t: float,
    song_title: str,
    font_title: ImageFont.ImageFont,
    font_sub: ImageFont.ImageFont,
    accent_rgb: Tuple[int, int, int] = (34, 211, 238),
    glow_rgb: Tuple[int, int, int] = (129, 140, 248),
    duration_sec: float = 4.2,
    eyebrow: str = "OFFICIAL LYRIC VIDEO",
    offset_x: int = 0,
    offset_y: int = 0,
    is_live_preview: bool = False,
) -> Optional[Tuple[int, int, int, int]]:
    """開場前 4 秒電影感歌名標題卡（柔和淡入＋主題發光分隔線＋平滑淡出，支援 X/Y 偏移並回傳外框供拖曳）。"""
    if not (song_title or "").strip():
        return None
    if is_live_preview:
        alpha = 1.0
        grow = 1.0
    else:
        if t < 0.0 or t > duration_sec:
            return None
        if t < 0.85:
            alpha = max(0.0, min(1.0, (t - 0.15) / 0.70))
        elif t > duration_sec - 0.90:
            alpha = max(0.0, min(1.0, (duration_sec - t) / 0.90))
        else:
            alpha = 1.0
        if alpha <= 0.02:
            return None
        grow = min(1.0, max(0.0, (t - 0.20) / 0.75))

    card = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(card)
    title_txt = song_title.strip()

    # 上方 1/3 區間（避免與底部歌詞或中央聲浪重疊），支援 X/Y 自訂偏移
    base_cx = W // 2 + int(offset_x)
    cy = int(H * (0.28 if H > W else 0.30)) + int(offset_y)
    max_w = int(W * 0.82)
    lines = wrap_text_lines(draw, title_txt, font_title, max_w)[:2]
    if not lines:
        return None

    # 眉標
    eb = draw.textbbox((0, 0), eyebrow, font=font_sub)
    ew = eb[2] - eb[0]
    eh = eb[3] - eb[1]
    ey = cy - eh - 22
    ex = base_cx - ew // 2
    draw.text(
        (ex, ey),
        eyebrow,
        font=font_sub,
        fill=(accent_rgb[0], accent_rgb[1], accent_rgb[2], int(225 * alpha)),
    )

    min_x, min_y = ex, ey
    max_x, max_y = ex + ew, ey + eh

    # 主歌名
    f_sz = int(getattr(font_title, "size", 46))
    line_step = int(f_sz * 1.24)
    cur_y = cy
    for ln in lines:
        lb = draw.textbbox((0, 0), ln, font=font_title)
        lw = lb[2] - lb[0]
        lh = lb[3] - lb[1]
        tx = base_cx - lw // 2
        draw.text((tx, cur_y + 3), ln, font=font_title, fill=(0, 0, 0, int(160 * alpha)))
        draw.text(
            (tx, cur_y),
            ln,
            font=font_title,
            fill=(255, 255, 255, int(252 * alpha)),
            stroke_width=2,
            stroke_fill=(glow_rgb[0], glow_rgb[1], glow_rgb[2], int(150 * alpha)),
        )
        min_x = min(min_x, tx)
        max_x = max(max_x, tx + lw)
        max_y = max(max_y, cur_y + lh + 4)
        cur_y += line_step

    # 底部發光細分隔線（隨進場平滑展開）
    half_line = int(min(W * 0.24, max(90, W * 0.14)) * (1.0 - (1.0 - grow) ** 3))
    ly = cur_y + 10
    if half_line > 4:
        draw.line(
            [(base_cx - half_line, ly), (base_cx + half_line, ly)],
            fill=(accent_rgb[0], accent_rgb[1], accent_rgb[2], int(215 * alpha)),
            width=max(2, int(round(2.5 * min(W, H) / 1080.0))),
        )
        min_x = min(min_x, base_cx - half_line)
        max_x = max(max_x, base_cx + half_line)
        max_y = max(max_y, ly + 6)

    overlay.alpha_composite(card)
    pad = max(8, int(round(12 * min(W, H) / 1080.0)))
    return (
        max(0, int(min_x - pad)),
        max(0, int(min_y - pad)),
        min(W, int(max_x + pad)),
        min(H, int(max_y + pad)),
    )


# ==================== 9:16 短影音右側「訂閱／按讚」動態引導引擎 ====================
_CTA_ICON_CACHE: "OrderedDict[tuple, Image.Image]" = OrderedDict()


def _get_cached_cta_icon(kind: str, size_px: int, color_rgb: Tuple[int, int, int]) -> Image.Image:
    """以 3x 超取樣繪製高質感抗鋸齒向量圖示（thumbs_up / heart / bell），避免 Windows PIL Emoji 缺字。"""
    sz = max(14, int(size_px))
    key = (kind, sz, tuple(int(c) for c in color_rgb))
    cached = _CTA_ICON_CACHE.get(key)
    if cached is not None:
        _CTA_ICON_CACHE.move_to_end(key)
        return cached

    S = sz * 3
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    fill = (int(color_rgb[0]), int(color_rgb[1]), int(color_rgb[2]), 255)

    if kind == "thumbs_up":
        # 精緻現代圓角按讚手勢（左側袖口 + 上舉大拇指 + 圓潤四指）
        cuff = [int(S * 0.11), int(S * 0.45), int(S * 0.27), int(S * 0.86)]
        d.rounded_rectangle(cuff, radius=max(2, int(S * 0.045)), fill=fill)

        # 手掌與大拇指輪廓
        palm_poly = [
            (int(S * 0.32), int(S * 0.46)),
            (int(S * 0.47), int(S * 0.20)),
            (int(S * 0.54), int(S * 0.13)),
            (int(S * 0.62), int(S * 0.17)),
            (int(S * 0.61), int(S * 0.29)),
            (int(S * 0.56), int(S * 0.41)),
            (int(S * 0.80), int(S * 0.41)),
            (int(S * 0.87), int(S * 0.48)),
            (int(S * 0.83), int(S * 0.78)),
            (int(S * 0.75), int(S * 0.86)),
            (int(S * 0.35), int(S * 0.86)),
            (int(S * 0.32), int(S * 0.80)),
        ]
        d.polygon(palm_poly, fill=fill)
        # 拇指頂端與指尖柔圓補角
        r_th = max(2, int(S * 0.065))
        d.ellipse([int(S * 0.55) - r_th, int(S * 0.18) - r_th, int(S * 0.55) + r_th, int(S * 0.18) + r_th], fill=fill)
        d.rounded_rectangle(
            [int(S * 0.32), int(S * 0.41), int(S * 0.87), int(S * 0.86)],
            radius=max(3, int(S * 0.11)),
            fill=fill,
        )
        # 拇指與手掌自然轉折斜切圓角
        d.polygon(
            [
                (int(S * 0.32), int(S * 0.48)),
                (int(S * 0.49), int(S * 0.17)),
                (int(S * 0.61), int(S * 0.19)),
                (int(S * 0.56), int(S * 0.45)),
            ],
            fill=fill,
        )

    elif kind == "heart":
        # 飽滿對稱愛心（雙圓 + 圓潤底部尖角）
        r = int(S * 0.22)
        cy_top = int(S * 0.38)
        cx_l = int(S * 0.34)
        cx_r = int(S * 0.66)
        d.ellipse([cx_l - r, cy_top - r, cx_l + r, cy_top + r], fill=fill)
        d.ellipse([cx_r - r, cy_top - r, cx_r + r, cy_top + r], fill=fill)
        d.polygon(
            [
                (int(S * 0.145), int(S * 0.46)),
                (int(S * 0.855), int(S * 0.46)),
                (int(S * 0.50), int(S * 0.88)),
            ],
            fill=fill,
        )

    elif kind == "bell":
        # YouTube 經典通知鈴鐺（頂部圓鈕 + 鐘身穹頂 + 寬下擺 + 底部鈴舌）
        # 頂部圓鈕
        r_top = max(2, int(S * 0.065))
        d.ellipse([S // 2 - r_top, int(S * 0.13) - r_top, S // 2 + r_top, int(S * 0.13) + r_top], fill=fill)
        # 鈴鐺上圓頂
        d.pieslice([int(S * 0.25), int(S * 0.18), int(S * 0.75), int(S * 0.68)], start=180, end=360, fill=fill)
        # 鈴鐺中段與微張下擺
        d.polygon(
            [
                (int(S * 0.25), int(S * 0.43)),
                (int(S * 0.75), int(S * 0.43)),
                (int(S * 0.81), int(S * 0.69)),
                (int(S * 0.19), int(S * 0.69)),
            ],
            fill=fill,
        )
        # 下擺圓角橫條
        d.rounded_rectangle(
            [int(S * 0.15), int(S * 0.65), int(S * 0.85), int(S * 0.76)],
            radius=max(2, int(S * 0.055)),
            fill=fill,
        )
        # 底部鈴舌半圓
        r_cl = max(2, int(S * 0.095))
        d.pieslice([S // 2 - r_cl, int(S * 0.77) - r_cl, S // 2 + r_cl, int(S * 0.77) + r_cl], start=0, end=180, fill=fill)

    out = img.resize((sz, sz), Image.Resampling.LANCZOS)
    if len(_CTA_ICON_CACHE) >= 64:
        _CTA_ICON_CACHE.popitem(last=False)
    _CTA_ICON_CACHE[key] = out
    return out


def _compute_short_cta_motion(
    t: float,
    duration: float,
    timing_key: str,
    is_live_preview: bool = False,
) -> Tuple[float, float]:
    """
    計算右側「訂閱／按讚」引導的 (alpha, slide_x_norm)：
      - ending（預設）：於短片最後 4 秒平滑滑入提醒；若在 9:16 暫停預覽則保持可見以便拖曳排版。
      - periodic：開頭亮相一次，之後每隔約 10.5 秒滑入顯示 4.5 秒。
      - always：開場 0.2s 後滑入並全程常駐。
    """
    dur = max(1.0, float(duration or 30.0))
    t_now = max(0.0, float(t))

    def _window_env(local_t: float, win_len: float, fade_in: float = 0.45, fade_out: float = 0.38) -> Tuple[float, float]:
        if local_t < 0.0 or local_t > win_len:
            return 0.0, 1.0
        if local_t < fade_in:
            u = max(0.0, min(1.0, local_t / max(0.05, fade_in)))
            ease = 1.0 - (1.0 - u) ** 3
            return ease, 1.0 - ease
        if fade_out > 0.01 and local_t > win_len - fade_out:
            u = max(0.0, min(1.0, (win_len - local_t) / max(0.05, fade_out)))
            return u * u * (3.0 - 2.0 * u), (1.0 - u) * 0.35
        return 1.0, 0.0

    if timing_key == "always":
        if t_now < 0.18:
            return (0.94, 0.0) if is_live_preview else (0.0, 1.0)
        u = min(1.0, (t_now - 0.18) / 0.48)
        ease = 1.0 - (1.0 - u) ** 3
        return ease, 1.0 - ease

    if timing_key == "periodic":
        best_a, best_sx = 0.0, 1.0
        # 每 10.5 秒出現 4.5 秒（0.8~5.3, 11.3~15.8, 21.8~26.3...）
        if t_now >= 0.8:
            cyc = (t_now - 0.8) % 10.5
            a_c, sx_c = _window_env(cyc, 4.5, fade_in=0.42, fade_out=0.38)
            if a_c > best_a:
                best_a, best_sx = a_c, sx_c
        # 結尾最後 4.5 秒補上一次收尾提醒（與週期視窗無縫取最大值，不閃爍）
        tail_start = max(0.0, dur - 4.5)
        if t_now >= tail_start:
            a_t, sx_t = _window_env(t_now - tail_start, dur - tail_start + 0.2, fade_in=0.42, fade_out=0.0)
            if a_t > best_a:
                best_a, best_sx = a_t, sx_t
        if best_a > 0.01:
            return best_a, best_sx
        return (0.92, 0.0) if is_live_preview else (0.0, 1.0)

    # 預設 ending：短片最後 4 秒滑入（若短片不足 5.5 秒則取最後 72% 區段）
    show_len = 4.0 if dur >= 5.5 else max(2.0, dur * 0.72)
    start_t = max(0.0, dur - show_len)
    if t_now >= start_t:
        a, sx = _window_env(t_now - start_t, dur - start_t + 0.5, fade_in=0.48, fade_out=0.0)
        return a, sx
    return (0.92, 0.0) if is_live_preview else (0.0, 1.0)


def _draw_bouncing_chevrons(
    draw: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    scale: float,
    t: float,
    rgb: Tuple[int, int, int],
    alpha: float,
) -> None:
    """繪製朝右輕快彈跳的雙箭頭 »，精準指向 YouTube Shorts 手機版右側按讚鈕。"""
    bounce = math.sin(t * 5.2) * 4.5 * scale
    arm = max(4.5, 8.2 * scale)
    lw = max(2, int(round(3.2 * scale)))
    gap = max(6.0, 11.0 * scale)
    for idx in range(2):
        phase = 0.58 + 0.42 * math.sin(t * 5.2 - idx * 0.95)
        a_i = int(max(0, min(255, 250 * alpha * phase)))
        ox = cx + bounce + (idx - 0.5) * gap
        pts = [
            (ox - arm * 0.50, cy - arm * 0.72),
            (ox + arm * 0.45, cy),
            (ox - arm * 0.50, cy + arm * 0.72),
        ]
        draw.line(pts, fill=(rgb[0], rgb[1], rgb[2], a_i), width=lw, joint="curve")


def _draw_bouncing_down_chevrons(
    draw: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    scale: float,
    t: float,
    rgb: Tuple[int, int, int],
    alpha: float,
) -> None:
    """繪製朝下輕快彈跳的雙箭頭 ⌄，精準指向 YouTube Shorts 手機版左下角訂閱鈕。"""
    bounce = math.sin(t * 5.2) * 4.5 * scale
    arm = max(5.0, 9.0 * scale)
    lw = max(2, int(round(3.4 * scale)))
    gap = max(6.5, 11.5 * scale)
    for idx in range(2):
        phase = 0.58 + 0.42 * math.sin(t * 5.2 - idx * 0.95)
        a_i = int(max(0, min(255, 252 * alpha * phase)))
        oy = cy + bounce + (idx - 0.5) * gap
        pts = [
            (cx - arm * 0.78, oy - arm * 0.45),
            (cx, oy + arm * 0.48),
            (cx + arm * 0.78, oy - arm * 0.45),
        ]
        draw.line(pts, fill=(rgb[0], rgb[1], rgb[2], a_i), width=lw, joint="curve")


def draw_beat_particles_on_overlay(
    overlay: Image.Image,
    W: int,
    H: int,
    t: float,
    particle_style: str = "none",
    accent_rgb: Tuple[int, int, int] = (99, 102, 241),
    glow_rgb: Tuple[int, int, int] = (56, 189, 248),
    beat_pulse: float = 0.0,
    is_chorus: bool = False,
) -> None:
    """
    節拍反應確定性粒子系統（純時間函數，6 核平行分段渲染跨邊界 100% 無縫銜接）：
      - snow：柔和飄雪與微光暈
      - embers：底部上升熾熱火星，隨重拍脈衝加速與提亮
      - petals：櫻花飄瓣斜向搖曳飄落
      - bokeh：大面積電影柔焦光斑，隨節拍呼吸放大發光
    """
    style_key = normalize_particle_style_key(particle_style)
    if style_key == "none":
        return

    draw = ImageDraw.Draw(overlay, "RGBA")
    scale = min(W, H) / 1080.0
    bp = max(0.0, min(1.0, float(beat_pulse or 0.0)))
    chorus_boost = 1.25 if is_chorus else 1.0
    count = 30 if style_key == "bokeh" else 48

    for i in range(count):
        # 確定性偽亂數種子（每顆粒子擁有固定相位、速度與尺寸）
        h1 = ((i * 2654435761) & 0xFFFFFFFF) / 4294967295.0
        h2 = (((i + 17) * 2246822519) & 0xFFFFFFFF) / 4294967295.0
        h3 = (((i + 43) * 3266489917) & 0xFFFFFFFF) / 4294967295.0
        h4 = (((i + 89) * 668265263) & 0xFFFFFFFF) / 4294967295.0

        if style_key == "snow":
            speed_y = 0.055 + h3 * 0.095
            y_norm = (h2 + t * speed_y) % 1.08 - 0.04
            x_norm = (h1 + math.sin(t * (0.7 + h4 * 1.1) + i) * 0.035 + t * (0.012 + 0.015 * h4)) % 1.06 - 0.03
            cx, cy = x_norm * W, y_norm * H
            rad = max(1.6, (2.2 + h3 * 4.4) * scale * (1.0 + 0.10 * bp))
            alpha = int(min(220, (95 + h4 * 105) * (0.88 + 0.18 * bp)))
            draw.ellipse([cx - rad * 2.1, cy - rad * 2.1, cx + rad * 2.1, cy + rad * 2.1], fill=(210, 235, 255, int(alpha * 0.24)))
            draw.ellipse([cx - rad, cy - rad, cx + rad, cy + rad], fill=(245, 250, 255, alpha))

        elif style_key == "embers":
            speed_y = 0.085 + h3 * 0.16
            y_norm = 1.05 - ((h2 + t * speed_y) % 1.12)
            sway = math.sin(t * (1.6 + h4 * 2.2) + i * 1.7) * 0.028
            x_norm = (h1 + sway + t * (h4 - 0.5) * 0.03) % 1.06 - 0.03
            cx, cy = x_norm * W, y_norm * H
            fade_top = max(0.0, min(1.0, y_norm * 1.35))
            rad = max(1.5, (1.8 + h3 * 3.8) * scale * (1.0 + 0.24 * bp))
            alpha = int(min(245, (120 + h4 * 115) * fade_top * (0.85 + 0.30 * bp)))
            if alpha <= 4:
                continue
            r_col = (255, int(120 + 100 * h4), int(35 + 45 * h3))
            draw.ellipse([cx - rad * 2.4, cy - rad * 2.4, cx + rad * 2.4, cy + rad * 2.4], fill=(255, 110, 30, int(alpha * 0.26)))
            draw.ellipse([cx - rad, cy - rad, cx + rad, cy + rad], fill=(r_col[0], r_col[1], r_col[2], alpha))

        elif style_key == "petals":
            speed_y = 0.06 + h3 * 0.09
            y_norm = (h2 + t * speed_y) % 1.08 - 0.04
            x_norm = (h1 + t * (0.035 + 0.025 * h4) + math.sin(t * (1.2 + h3) + i) * 0.045) % 1.08 - 0.04
            cx, cy = x_norm * W, y_norm * H
            rx = max(3.0, (4.2 + h3 * 5.6) * scale)
            ry = max(2.0, rx * (0.45 + 0.30 * abs(math.sin(t * 2.1 + i))))
            alpha = int(min(215, (110 + h4 * 90) * (0.88 + 0.20 * bp)))
            petal_rgb = (255, int(175 + 45 * h4), int(205 + 35 * h3))
            draw.ellipse([cx - rx, cy - ry, cx + rx, cy + ry], fill=(petal_rgb[0], petal_rgb[1], petal_rgb[2], alpha))

        elif style_key == "bokeh":
            speed_x = (h4 - 0.5) * 0.025
            speed_y = -0.015 - h3 * 0.028
            x_norm = (h1 + t * speed_x + math.sin(t * 0.45 + i) * 0.025) % 1.12 - 0.06
            y_norm = (h2 + t * speed_y) % 1.12 - 0.06
            cx, cy = x_norm * W, y_norm * H
            pulse_s = 1.0 + (0.24 * bp + 0.10 * math.sin(t * 1.4 + i))
            rad = max(10.0, (18.0 + h3 * 42.0) * scale * pulse_s)
            base_c = accent_rgb if (i % 2 == 0) else glow_rgb
            alpha = int(min(92, (24 + h4 * 36) * chorus_boost * (0.78 + 0.42 * bp)))
            draw.ellipse([cx - rad, cy - rad, cx + rad, cy + rad], fill=(base_c[0], base_c[1], base_c[2], alpha))
            inner_r = rad * 0.58
            draw.ellipse([cx - inner_r, cy - inner_r, cx + inner_r, cy + inner_r], fill=(255, 255, 255, int(alpha * 0.38)))


def blend_storyboard_frames(
    img_a: Image.Image,
    img_b: Image.Image,
    blend_ratio: float,
    transition: str = "crossfade",
) -> Image.Image:
    """
    分鏡卡點轉場引擎：
      - crossfade：柔和淡入淡出
      - flash_white：卡點閃白爆發切鏡
      - zoom_cut：動感縮放推拉轉場
      - slide_pan：橫移推鏡轉場
    """
    r = max(0.0, min(1.0, float(blend_ratio)))
    if r <= 0.005:
        return img_a
    if r >= 0.995:
        return img_b
    if img_b.size != img_a.size:
        img_b = img_b.resize(img_a.size, getattr(Image, "Resampling", Image).BILINEAR)
    if img_a.mode != img_b.mode:
        target_mode = "RGBA" if ("A" in img_a.mode or "A" in img_b.mode) else "RGB"
        if img_a.mode != target_mode:
            img_a = img_a.convert(target_mode)
        if img_b.mode != target_mode:
            img_b = img_b.convert(target_mode)
    tr_key = normalize_storyboard_transition_key(transition)
    if tr_key == "crossfade":
        return Image.blend(img_a, img_b, r)

    W, H = img_a.size
    if tr_key == "flash_white":
        base = Image.blend(img_a, img_b, r)
        flash = math.sin(math.pi * r) ** 1.5 * 0.82
        if flash > 0.01:
            white = Image.new(base.mode, (W, H), (255, 255, 255, 255) if base.mode == "RGBA" else (255, 255, 255))
            return Image.blend(base, white, min(0.88, flash))
        return base

    if tr_key == "prism_flash":
        # 日系稜鏡色差閃白切鏡（RGB 通道色散偏移 ＋ 柔粉青白炫光過場，與 GPU Shader u_trans_mode==4 對齊）
        fl = math.sin(math.pi * r) ** 1.45
        arr_a = np.asarray(img_a.convert("RGB"), dtype=np.float32)
        arr_b = np.asarray(img_b.convert("RGB"), dtype=np.float32)
        base_arr = arr_a * (1.0 - r) + arr_b * r
        dx = max(2, int(round(W * 0.024 * fl)))
        disp = np.empty_like(base_arr)
        disp[:, :, 0] = np.roll(base_arr[:, :, 0], dx, axis=1)
        disp[:, :, 1] = base_arr[:, :, 1]
        disp[:, :, 2] = np.roll(base_arr[:, :, 2], -dx, axis=1)
        fl_w = min(0.90, fl * 0.88)
        x_u = np.linspace(0.0, 2.0 * math.pi, W, dtype=np.float32)[None, :]
        y_u = np.linspace(0.0, 2.0 * math.pi, H, dtype=np.float32)[:, None]
        prism = np.empty((H, W, 3), dtype=np.float32)
        prism[:, :, 0] = 255.0
        prism[:, :, 1] = (0.95 + 0.05 * np.sin(x_u)) * 255.0
        prism[:, :, 2] = (0.97 + 0.03 * np.cos(y_u)) * 255.0
        mixed = np.clip(disp * (1.0 - fl_w) + prism * fl_w, 0.0, 255.0).astype(np.uint8)
        out_img = Image.fromarray(mixed)
        return out_img.convert(img_a.mode) if img_a.mode != "RGB" else out_img

    if tr_key == "zoom_cut":
        # 前半段快速放大 A，後半段由放大回彈定格到 B
        resample = getattr(Image, "Resampling", Image).BILINEAR
        z_a = 1.0 + 0.16 * r
        z_b = 1.0 + 0.16 * (1.0 - r)
        aw, ah = max(1, int(W / z_a)), max(1, int(H / z_a))
        ax, ay = (W - aw) // 2, (H - ah) // 2
        fa = img_a.crop((ax, ay, ax + aw, ay + ah)).resize((W, H), resample)
        bw, bh = max(1, int(W / z_b)), max(1, int(H / z_b))
        bx, by = (W - bw) // 2, (H - bh) // 2
        fb = img_b.crop((bx, by, bx + bw, by + bh)).resize((W, H), resample)
        return Image.blend(fa, fb, r)

    if tr_key == "slide_pan":
        # 平滑三次緩動左推橫移
        ease = r * r * (3.0 - 2.0 * r)
        dx = int(round(W * ease))
        out = Image.new(img_a.mode, (W, H))
        out.paste(img_a, (-dx, 0))
        out.paste(img_b, (W - dx, 0))
        return out

    return Image.blend(img_a, img_b, r)


def prepare_watermark_asset(
    image_path: str,
    target_width: int,
    opacity_pct: int = 75,
) -> Optional[Image.Image]:
    """
    載入並預縮放頻道 Logo / 浮水印 PNG/WebP/JPG（RGBA），依指定透明度調整 Alpha 通道。
    於渲染開始前預處理一次，渲染每幀僅做極速 alpha paste，幾乎零額外耗時。
    """
    path = (image_path or "").strip()
    if not path or not os.path.isfile(path):
        return None
    try:
        with Image.open(path) as im_raw:
            im = ImageOps.exif_transpose(im_raw).convert("RGBA")
        ow, oh = im.size
        if ow <= 0 or oh <= 0:
            return None
        tw = max(24, min(720, int(round(target_width))))
        th = max(16, int(round(oh * (tw / float(ow)))))
        if (tw, th) != (ow, oh):
            resample = getattr(Image, "Resampling", Image).LANCZOS
            im = im.resize((tw, th), resample)
        op = max(0.05, min(1.0, float(opacity_pct) / 100.0))
        if op < 0.999:
            r, g, b, a = im.split()
            a = a.point(lambda p: int(round(p * op)))
            im = Image.merge("RGBA", (r, g, b, a))
        return im
    except Exception:
        return None


_CTA_GLOW_CACHE: Dict[Tuple, Image.Image] = {}


def _get_cached_cta_glow(
    shape: str,
    size: Tuple[int, int],
    box: Tuple[int, int, int, int],
    radius: int,
    rgba: Tuple[int, int, int, int],
    blur_radius: float,
) -> Image.Image:
    key = (shape, size, box, int(radius), rgba, round(float(blur_radius), 1))
    hit = _CTA_GLOW_CACHE.get(key)
    if hit is not None:
        return hit
    gl = Image.new("RGBA", size, (0, 0, 0, 0))
    gd = ImageDraw.Draw(gl)
    if shape == "ellipse":
        gd.ellipse(list(box), fill=rgba)
    else:
        gd.rounded_rectangle(list(box), radius=int(radius), fill=rgba)
    gl = gl.filter(ImageFilter.GaussianBlur(radius=float(blur_radius)))
    if len(_CTA_GLOW_CACHE) >= 64:
        _CTA_GLOW_CACHE.clear()
    _CTA_GLOW_CACHE[key] = gl
    return gl


def draw_watermark_on_overlay(
    overlay: Image.Image,
    W: int,
    H: int,
    watermark_img: Optional[Image.Image],
    offset_x: int = 0,
    offset_y: int = 0,
) -> Optional[Tuple[int, int, int, int]]:
    """
    將頻道 Logo / 浮水印合成至覆蓋層，預設錨點位於右上角安全區（9:16 自動避開頂部狀態列），
    支援自由拖曳偏移並回傳實際邊界盒 (x1, y1, x2, y2)。
    """
    if watermark_img is None:
        return None
    wm_w, wm_h = watermark_img.size
    if wm_w <= 0 or wm_h <= 0:
        return None
    margin_x = max(14, int(round(W * 0.035)))
    margin_y = max(18, int(round(H * (0.085 if H > W else 0.04))))
    base_x = W - wm_w - margin_x
    base_y = margin_y
    px = max(0, min(max(0, W - wm_w), int(round(base_x + offset_x))))
    py = max(0, min(max(0, H - wm_h), int(round(base_y + offset_y))))
    overlay.alpha_composite(watermark_img, (px, py))
    return (px, py, px + wm_w, py + wm_h)


def draw_short_cta_on_overlay(
    overlay: Image.Image,
    W: int,
    H: int,
    t: float,
    duration: float,
    font_cta: ImageFont.ImageFont,
    cta_style: str = "youtube_red",
    cta_timing: str = "ending",
    accent_rgb: Tuple[int, int, int] = (34, 211, 238),
    glow_rgb: Tuple[int, int, int] = (129, 140, 248),
    offset_x: int = 0,
    offset_y: int = 0,
    sub_offset_x: int = 0,
    sub_offset_y: int = 0,
    beat_pulse: float = 0.0,
    is_live_preview: bool = False,
) -> Optional[Dict[str, Tuple[int, int, int, int]]]:
    """
    在 9:16 直式短影音繪製「YouTube Shorts 手機版雙點精準指向」動態引導元件（僅套用於直式 H > W）：
      1. 右側「👍 按讚 »」膠囊：位於手機版原生按讚鈕正左方 (x≈708..908, y≈0.52*H)，箭頭朝右指按讚鈕。
      2. 左下「🔔 訂閱 ⌄」膠囊：位於手機版左下角原生訂閱鈕正上方 (x≈262..494, y≈0.755*H)，箭頭朝下指訂閱鈕。
    兩顆引導膠囊皆回傳獨立互動命中框 {"like": bbox, "sub": bbox}，可在 9:16 預覽畫布各自拖曳微調！
    """
    if H <= W:
        return None

    style_key = normalize_short_cta_style_key(cta_style)
    timing_key = normalize_short_cta_timing_key(cta_timing)
    alpha, slide_norm = _compute_short_cta_motion(t, duration, timing_key, is_live_preview=is_live_preview)
    if alpha <= 0.02:
        return None

    s = min(W, H) / 1080.0
    pad = max(14, int(round(34 * s)))
    icon_base = max(18, int(round(40 * s)))
    rad = max(14, int(round(36 * s)))

    # 動態呼吸、愛心脈動與鈴鐺週期輕搖
    like_pulse = 1.0 + 0.055 * (0.5 + 0.5 * math.sin(t * 4.4)) + 0.045 * max(0.0, float(beat_pulse))
    ripple_u = (t * 0.65) % 1.0
    bell_cyc = t % 2.4
    bell_ringing = bell_cyc < 0.58
    if bell_ringing:
        bu = bell_cyc / 0.58
        bell_deg = math.sin(bu * math.pi * 6.0) * (1.0 - bu) * 12.0
    else:
        bell_deg = 0.0

    yt_red = (238, 20, 48)
    yt_coral = (255, 74, 106)

    def _draw_text_vcenter(d_obj: ImageDraw.ImageDraw, text: str, tx_center: int, ty_center: int, fill_rgba, stroke_rgba=(8, 10, 18, 225)):
        tb = d_obj.textbbox((0, 0), text, font=font_cta)
        tw = tb[2] - tb[0]
        th = tb[3] - tb[1]
        tx = tx_center - tw // 2 - tb[0]
        ty = ty_center - th // 2 - tb[1]
        sh = max(1, int(round(1.5 * s)))
        d_obj.text((tx + sh, ty + sh), text, font=font_cta, fill=(0, 0, 0, 160))
        d_obj.text((tx, ty), text, font=font_cta, fill=fill_rgba, stroke_width=max(1, int(round(1.8 * s))), stroke_fill=stroke_rgba)

    # ==================== 1. 右側「👍 按讚 »」引導（對應 YT 手機版右側按讚鈕） ====================
    like_w = max(84, int(round(200 * s)))
    like_h = max(34, int(round(78 * s)))
    like_base_cx = W - int(round(272 * s))
    like_base_cy = int(round(H * 0.52))
    like_cx = like_base_cx + int(round(offset_x)) - int(round(slide_norm * 54.0 * s))
    like_cy = like_base_cy + int(round(offset_y))
    lx1 = like_cx - like_w // 2
    ly1 = like_cy - like_h // 2
    lx2 = lx1 + like_w
    ly2 = ly1 + like_h

    lpw, lph = like_w + pad * 2, like_h + pad * 2
    l_patch = Image.new("RGBA", (lpw, lph), (0, 0, 0, 0))
    l_draw = ImageDraw.Draw(l_patch)
    bx0, by0, bx1, by1 = pad, pad, pad + like_w, pad + like_h
    mid_y = pad + like_h // 2

    if style_key == "youtube_red":
        gl = _get_cached_cta_glow("round", (lpw, lph), (bx0 - 2, by0 - 2, bx1 + 2, by1 + 2), rad, (255, 72, 104, 88), max(3.0, 9.0 * s))
        l_patch = Image.alpha_composite(l_patch, gl)
        l_draw = ImageDraw.Draw(l_patch)
        l_draw.rounded_rectangle(
            [bx0, by0, bx1, by1],
            radius=rad,
            fill=(14, 16, 26, 214),
            outline=(255, 86, 114, 200),
            width=max(1, int(round(2.2 * s))),
        )
        l_draw.line([(bx0 + rad, by0 + 1), (bx1 - rad, by0 + 1)], fill=(255, 255, 255, 78), width=max(1, int(round(1.4 * s))))
        ic_cx = bx0 + int(round(40 * s))
        rip_r = int(round((15 + 16 * ripple_u) * s))
        rip_a = int(round(145 * (1.0 - ripple_u) ** 1.6))
        if rip_a > 6:
            l_draw.ellipse([ic_cx - rip_r, mid_y - rip_r, ic_cx + rip_r, mid_y + rip_r], outline=(yt_coral[0], yt_coral[1], yt_coral[2], rip_a), width=max(1, int(round(2.0 * s))))
        th_icon = _get_cached_cta_icon("thumbs_up", max(16, int(round(icon_base * like_pulse))), (255, 255, 255))
        _safe_alpha_paste(l_patch, th_icon, ic_cx - th_icon.width // 2, mid_y - th_icon.height // 2)
        h_icon = _get_cached_cta_icon("heart", max(11, int(round(19 * s))), yt_coral)
        h_fy = int(round(math.sin(t * 4.4 + 0.8) * 3.0 * s))
        _safe_alpha_paste(l_patch, h_icon, ic_cx + int(round(14 * s)), mid_y - int(round(22 * s)) + h_fy)
        l_draw = ImageDraw.Draw(l_patch)
        _draw_text_vcenter(l_draw, "按讚", bx0 + int(round(108 * s)), mid_y, (255, 255, 255, 255))
        _draw_bouncing_chevrons(l_draw, bx1 - int(round(28 * s)), mid_y, s, t, (255, 130, 152), 1.0)

    elif style_key == "neon_glass":
        gl = _get_cached_cta_glow("round", (lpw, lph), (bx0 - 2, by0 - 2, bx1 + 2, by1 + 2), rad, (glow_rgb[0], glow_rgb[1], glow_rgb[2], 95), max(3.0, 9.0 * s))
        l_patch = Image.alpha_composite(l_patch, gl)
        l_draw = ImageDraw.Draw(l_patch)
        l_draw.rounded_rectangle(
            [bx0, by0, bx1, by1],
            radius=rad,
            fill=(10, 14, 28, 196),
            outline=(accent_rgb[0], accent_rgb[1], accent_rgb[2], 200),
            width=max(1, int(round(2.0 * s))),
        )
        ic_cx = bx0 + int(round(40 * s))
        th_icon = _get_cached_cta_icon("thumbs_up", max(16, int(round(icon_base * like_pulse))), accent_rgb)
        _safe_alpha_paste(l_patch, th_icon, ic_cx - th_icon.width // 2, mid_y - th_icon.height // 2)
        l_draw = ImageDraw.Draw(l_patch)
        _draw_text_vcenter(l_draw, "按讚", bx0 + int(round(108 * s)), mid_y, (255, 255, 255, 252))
        _draw_bouncing_chevrons(l_draw, bx1 - int(round(28 * s)), mid_y, s, t, accent_rgb, 1.0)

    else:
        ic_cx = bx0 + int(round(36 * s))
        r_g = max(10, int(round(26 * s)))
        gl = _get_cached_cta_glow("ellipse", (lpw, lph), (ic_cx - r_g, mid_y - r_g, ic_cx + r_g, mid_y + r_g), 0, (glow_rgb[0], glow_rgb[1], glow_rgb[2], 130), max(3.5, 9.5 * s))
        l_patch = Image.alpha_composite(l_patch, gl)
        th_icon = _get_cached_cta_icon("thumbs_up", max(16, int(round(icon_base * like_pulse))), (255, 255, 255))
        _safe_alpha_paste(l_patch, th_icon, ic_cx - th_icon.width // 2, mid_y - th_icon.height // 2)
        l_draw = ImageDraw.Draw(l_patch)
        _draw_text_vcenter(l_draw, "按讚", bx0 + int(round(104 * s)), mid_y, (255, 255, 255, 255))
        _draw_bouncing_chevrons(l_draw, bx1 - int(round(28 * s)), mid_y, s, t, accent_rgb, 1.0)

    if alpha < 0.995:
        l_patch = _apply_alpha_scale(l_patch, alpha)
    _safe_alpha_paste(overlay, l_patch, lx1 - pad, ly1 - pad)

    # ==================== 2. 左下「🔔 訂閱 ⌄」引導（對應 YT 手機版左下角訂閱鈕） ====================
    sub_w = max(96, int(round(232 * s)))
    sub_pill_h = max(34, int(round(78 * s)))
    arrow_extra_h = max(16, int(round(38 * s)))
    sub_total_h = sub_pill_h + arrow_extra_h

    sub_base_cx = int(round(W * 0.35))
    sub_base_cy = int(round(H * 0.755))
    sub_cx = sub_base_cx + int(round(sub_offset_x))
    sub_cy = sub_base_cy + int(round(sub_offset_y)) + int(round(slide_norm * 46.0 * s))
    sx1 = sub_cx - sub_w // 2
    sy1 = sub_cy - sub_total_h // 2
    sx2 = sx1 + sub_w
    sy2 = sy1 + sub_total_h

    spw, sph = sub_w + pad * 2, sub_total_h + pad * 2
    s_patch = Image.new("RGBA", (spw, sph), (0, 0, 0, 0))
    s_draw = ImageDraw.Draw(s_patch)
    px0, py0, px1, py1 = pad, pad, pad + sub_w, pad + sub_pill_h
    p_mid_y = pad + sub_pill_h // 2
    arrow_cx = pad + sub_w // 2
    arrow_cy = py1 + int(round(arrow_extra_h * 0.56))

    bell_icon = _get_cached_cta_icon("bell", icon_base, (255, 255, 255))
    bell_draw_img = bell_icon.rotate(bell_deg, resample=Image.Resampling.BICUBIC, expand=True) if abs(bell_deg) > 0.3 else bell_icon

    if style_key == "youtube_red":
        gl = _get_cached_cta_glow("round", (spw, sph), (px0 - 3, py0 - 3, px1 + 3, py1 + 3), rad, (255, 16, 48, 138), max(3.0, 9.5 * s))
        s_patch = Image.alpha_composite(s_patch, gl)
        s_draw = ImageDraw.Draw(s_patch)
        s_draw.rounded_rectangle(
            [px0, py0, px1, py1],
            radius=rad,
            fill=(yt_red[0], yt_red[1], yt_red[2], 244),
            outline=(255, 226, 232, 225),
            width=max(1, int(round(2.4 * s))),
        )
        sheen = Image.new("RGBA", (spw, sph), (0, 0, 0, 0))
        ImageDraw.Draw(sheen).rounded_rectangle(
            [px0 + max(2, int(round(4 * s))), py0 + max(2, int(round(4 * s))), px1 - max(2, int(round(4 * s))), py0 + int(round(sub_pill_h * 0.46))],
            radius=max(8, int(round(28 * s))),
            fill=(255, 255, 255, 42),
        )
        s_patch = Image.alpha_composite(s_patch, sheen)
        s_draw = ImageDraw.Draw(s_patch)
        s_draw.line([(px0 + rad, py0 + max(1, int(round(2 * s)))), (px1 - rad, py0 + max(1, int(round(2 * s))))], fill=(255, 255, 255, 140), width=max(1, int(round(1.5 * s))))

        bic_cx = px0 + int(round(44 * s))
        _safe_alpha_paste(s_patch, bell_draw_img, bic_cx - bell_draw_img.width // 2, p_mid_y - bell_draw_img.height // 2)
        s_draw = ImageDraw.Draw(s_patch)
        if bell_ringing:
            arc_r = int(round(21 * s))
            arc_a = int(round(215 * (1.0 - bell_cyc / 0.58)))
            s_draw.arc([bic_cx - arc_r - int(round(5 * s)), p_mid_y - arc_r, bic_cx + arc_r - int(round(5 * s)), p_mid_y + arc_r], start=145, end=215, fill=(255, 245, 245, arc_a), width=max(1, int(round(2.2 * s))))
            s_draw.arc([bic_cx - arc_r + int(round(5 * s)), p_mid_y - arc_r, bic_cx + arc_r + int(round(5 * s)), p_mid_y + arc_r], start=325, end=35, fill=(255, 245, 245, arc_a), width=max(1, int(round(2.2 * s))))
        _draw_text_vcenter(s_draw, "訂閱頻道", px0 + int(round(142 * s)), p_mid_y, (255, 255, 255, 255), stroke_rgba=(115, 6, 22, 230))
        _draw_bouncing_down_chevrons(s_draw, arrow_cx, arrow_cy, s, t + 0.5, (255, 108, 128), 1.0)

    elif style_key == "neon_glass":
        gl = _get_cached_cta_glow("round", (spw, sph), (px0 - 2, py0 - 2, px1 + 2, py1 + 2), rad, (glow_rgb[0], glow_rgb[1], glow_rgb[2], 100), max(3.0, 9.0 * s))
        s_patch = Image.alpha_composite(s_patch, gl)
        s_draw = ImageDraw.Draw(s_patch)
        s_draw.rounded_rectangle(
            [px0, py0, px1, py1],
            radius=rad,
            fill=(10, 14, 28, 198),
            outline=(glow_rgb[0], glow_rgb[1], glow_rgb[2], 205),
            width=max(1, int(round(2.0 * s))),
        )
        bic_cx = px0 + int(round(44 * s))
        _safe_alpha_paste(s_patch, bell_draw_img, bic_cx - bell_draw_img.width // 2, p_mid_y - bell_draw_img.height // 2)
        s_draw = ImageDraw.Draw(s_patch)
        _draw_text_vcenter(s_draw, "訂閱頻道", px0 + int(round(142 * s)), p_mid_y, (255, 255, 255, 252))
        _draw_bouncing_down_chevrons(s_draw, arrow_cx, arrow_cy, s, t + 0.5, glow_rgb, 1.0)

    else:
        bic_cx = px0 + int(round(40 * s))
        r_g = max(10, int(round(26 * s)))
        gl = _get_cached_cta_glow("ellipse", (spw, sph), (bic_cx - r_g, p_mid_y - r_g, bic_cx + r_g, p_mid_y + r_g), 0, (accent_rgb[0], accent_rgb[1], accent_rgb[2], 130), max(3.5, 9.5 * s))
        s_patch = Image.alpha_composite(s_patch, gl)
        _safe_alpha_paste(s_patch, bell_draw_img, bic_cx - bell_draw_img.width // 2, p_mid_y - bell_draw_img.height // 2)
        s_draw = ImageDraw.Draw(s_patch)
        _draw_text_vcenter(s_draw, "訂閱頻道", px0 + int(round(140 * s)), p_mid_y, (255, 255, 255, 255))
        _draw_bouncing_down_chevrons(s_draw, arrow_cx, arrow_cy, s, t + 0.5, accent_rgb, 1.0)

    if alpha < 0.995:
        s_patch = _apply_alpha_scale(s_patch, alpha)
    _safe_alpha_paste(overlay, s_patch, sx1 - pad, sy1 - pad)

    return {"like": (lx1, ly1, lx2, ly2), "sub": (sx1, sy1, sx2, sy2)}


def _apply_kinetic_transform(
    patch: Image.Image,
    scale: float,
) -> Image.Image:
    """為副歌高潮句套用流暢放大縮放（Kinetic Pop-in & Beat Punch）。"""
    if abs(scale - 1.0) < 0.008:
        return patch
    nw = max(4, int(round(patch.width * scale)))
    nh = max(4, int(round(patch.height * scale)))
    return patch.resize((nw, nh), Image.Resampling.BILINEAR)


def _draw_apple_music_scroll_subtitles(
    overlay: Image.Image,
    W: int,
    H: int,
    t: float,
    subtitles: List[Tuple[float, float, str]],
    active_idx: int,
    font_main: ImageFont.ImageFont,
    font_sub: ImageFont.ImageFont,
    font_preview: ImageFont.ImageFont,
    enable_glow: bool,
    glow_rgb: Tuple[int, int, int],
    anchor_cx: int,
    anchor_y: int,
    max_text_w: int,
    cache: Optional[SubtitleLayerCache],
    is_live_preview: bool,
    bd_key: str,
    is_chorus: bool = False,
    beat_pulse: float = 0.0,
) -> Optional[Tuple[int, int, int, int]]:
    """
    Apple Music 風格多行平滑滾動歌詞：
    - 同時顯示前後 4–5 句（-2, -1, 0, +1, +2），主唱句 100% 亮白微發光，上下句漸弱並帶景深柔焦
    - 換句時以 0.38s 三次方緩出（cubic ease-out）平滑上推，9:16 與 16:9 皆極具商業 MV 質感
    """
    demo_subs = [
        (0.0, 3.0, "上一句柔和漸隱景深"),
        (3.0, 6.0, "Apple Music 多行平滑滾動字幕 || 拖曳可調整整體高度"),
        (6.0, 9.0, "下一句平滑上推預告"),
        (9.0, 12.0, "遠景歌詞柔焦淡出"),
    ]
    if not subtitles:
        if not is_live_preview:
            return None
        use_subs = demo_subs
        cur_idx = 1
        sub_start = 0.0
    else:
        use_subs = subtitles
        cur_idx = active_idx
        if cur_idx == -1:
            # 間奏過渡：距離下一句 <= 0.45 秒時再柔滑進場預顯示，避免提早 1.8 秒卡在畫面上顯得不即時
            upcoming = next((i for i, (s_s, _, _) in enumerate(use_subs) if 0.0 < s_s - t <= 0.45), -1)
            if upcoming >= 0:
                cur_idx = upcoming
                sub_start = use_subs[upcoming][0]
            elif is_live_preview:
                cur_idx = 0
                sub_start = use_subs[0][0]
            else:
                return None
        else:
            sub_start = use_subs[cur_idx][0]

    draw_tmp = ImageDraw.Draw(overlay)
    f_main_sz = int(getattr(font_main, "size", 46))
    line_step = max(int(f_main_sz * (1.68 if H > W else 1.48)), 42)

    # 換句平滑上推緩動（0.38s cubic ease-out）
    dt = max(0.0, t - sub_start)
    scroll_prog = min(1.0, dt / 0.38)
    ease = 1.0 - (1.0 - scroll_prog) ** 3
    scroll_offset_y = int(round((1.0 - ease) * line_step * 0.72))

    # 垂直中心點：9:16 偏向畫面中下 52%，16:9 配合既有 anchor_y 並適度上提以完整避開 2.35:1 寬銀幕底部黑邊
    center_y = int(H * 0.52) + (anchor_y - int(H * 0.61)) if H > W else max(int(H * 0.34), min(int(H * 0.67), anchor_y - int(line_step * 0.65)))

    # 16:9 顯示 3 句（-1, 0, +1）避免撞到上方畫面與聲浪；9:16 直式顯示 5 句（-2..+2）發揮縱向沉浸感
    rel_range = (-2, -1, 0, 1, 2) if H > W else (-1, 0, 1)

    # 預先檢查主唱句是否有雙語副歌詞，若有則把後續行 (rel > 0) 自動往下讓位並一併納入底框包覆
    cur_raw_sub = split_bilingual(use_subs[cur_idx][2])[1] if 0 <= cur_idx < len(use_subs) else ""
    cur_sub_patch_info = None
    extra_below_shift = 0
    if cur_raw_sub:
        w_sub = wrap_text_lines(draw_tmp, cur_raw_sub, font_sub, max_text_w)[:1]
        if w_sub:
            skey = ("apple_sub", tuple(w_sub), int(getattr(font_sub, "size", 24)))
            sc = cache.get(skey) if cache else None
            if sc is None:
                sp_raw, spx, spy, _ = _render_styled_text_patch(w_sub, font_sub, (224, 232, 255), (16, 20, 38), False, stroke_width=2)
                sc = (sp_raw, spx, spy)
                if cache:
                    cache.put(skey, sc)
            cur_sub_patch_info = sc
            extra_below_shift = int(getattr(font_sub, "size", 24) * 1.35)

    all_x1, all_y1, all_x2, all_y2 = W, H, 0, 0
    rendered_items = []
    sub_draw_cmd = None

    for rel in rel_range:
        idx = cur_idx + rel
        if idx < 0 or idx >= len(use_subs):
            continue
        raw_clean, has_climax_tag = _strip_climax_marker(use_subs[idx][2])
        m_txt, _ = split_bilingual(raw_clean)
        if not m_txt:
            continue

        is_cur = (rel == 0)
        is_climax_cur = is_cur and (is_chorus or has_climax_tag)
        dist = abs(rel)
        if is_cur:
            use_font = font_main
            alpha = 0.88 + 0.12 * ease
            blur_r = 0.0
            rgb_txt = (255, 255, 255)
            glow_on = True if is_climax_cur else enable_glow
        elif dist == 1:
            use_font = font_preview
            alpha = 0.46 if rel > 0 else 0.36
            blur_r = 1.2
            rgb_txt = (218, 226, 246)
            glow_on = False
        else:
            use_font = font_sub
            alpha = 0.22 if rel > 0 else 0.16
            blur_r = 2.2
            rgb_txt = (196, 206, 232)
            glow_on = False

        wrapped = wrap_text_lines(draw_tmp, m_txt, use_font, max_text_w)
        if not wrapped:
            continue
        if not is_cur:
            wrapped = wrapped[:1]

        ckey = ("apple_line", tuple(wrapped), int(getattr(use_font, "size", 32)), rgb_txt, glow_rgb if glow_on else None, glow_on, blur_r, bd_key == "airy_glow")
        cached = cache.get(ckey) if cache else None
        if cached is None:
            is_airy = (bd_key == "airy_glow")
            p_raw, px, py, _ = _render_styled_text_patch(
                wrapped, use_font, rgb_txt, glow_rgb if (glow_on or is_airy) else (14, 18, 32),
                glow_on or is_airy, stroke_width=0 if is_airy else (2 if is_cur else 1), airy_soft_glow=is_airy,
            )
            if blur_r > 0.1:
                p_raw = p_raw.filter(ImageFilter.GaussianBlur(radius=blur_r))
            cached = (p_raw, px, py)
            if cache:
                cache.put(ckey, cached)

        patch_raw, pad_x, pad_y = cached
        patch = _apply_alpha_scale(patch_raw, alpha)

        shake_x = shake_y = 0
        if is_climax_cur:
            pop = 1.0 + 0.06 * math.sin(min(1.0, dt / 0.24) * math.pi) if dt < 0.24 else 1.0
            k_scale = min(1.22, (1.10 + 0.045 * float(beat_pulse)) * pop)
            patch = _apply_kinetic_transform(patch, k_scale)
            pad_x = int(round(pad_x * k_scale))
            pad_y = int(round(pad_y * k_scale))
            if beat_pulse > 0.58:
                amp = (float(beat_pulse) - 0.58) * 7.5
                shake_x = int(round(amp * math.sin(t * 41.0)))
                shake_y = int(round(amp * 0.65 * math.cos(t * 37.0)))

        target_cy = center_y + rel * line_step + scroll_offset_y + (extra_below_shift if rel > 0 else 0) + shake_y
        paste_x = int(anchor_cx - patch.width // 2) + shake_x
        paste_y = int(target_cy - patch.height // 2)
        if paste_y + patch.height < 8 or paste_y > H - 8:
            continue

        rendered_items.append((patch, paste_x, paste_y))
        if is_cur:
            all_x1 = min(all_x1, paste_x + pad_x)
            all_y1 = min(all_y1, paste_y + pad_y)
            all_x2 = max(all_x2, paste_x + patch.width - pad_x)
            all_y2 = max(all_y2, paste_y + patch.height - pad_y)
            if cur_sub_patch_info is not None:
                sp_raw, spx, spy = cur_sub_patch_info
                sp = _apply_alpha_scale(sp_raw, 0.90)
                sx = int(anchor_cx - sp.width // 2)
                sy = int(paste_y + patch.height - pad_y + 6 - spy)
                if sy + sp.height <= H - 8:
                    sub_draw_cmd = (sp, sx, sy)
                    all_x1 = min(all_x1, sx + spx)
                    all_x2 = max(all_x2, sx + sp.width - spx)
                    all_y2 = max(all_y2, sy + sp.height - spy)

    if not rendered_items:
        return None

    # 若使用者開啟底框，柔和完整包覆主唱句（含雙語副行）
    if bd_key != "none" and all_x2 > all_x1:
        bd_layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        bd_draw = ImageDraw.Draw(bd_layer)
        if bd_key == "frosted_pill":
            bd_draw.rounded_rectangle(
                [max(16, all_x1 - 30), max(12, all_y1 - 14), min(W - 16, all_x2 + 30), min(H - 12, all_y2 + 16)],
                radius=22,
                fill=(10, 12, 24, 138),
                outline=(glow_rgb[0], glow_rgb[1], glow_rgb[2], 95),
                width=2,
            )
        elif bd_key == "cinema_bar":
            bd_draw.rectangle([0, max(0, all_y1 - 16), W, min(H, all_y2 + 16)], fill=(6, 8, 16, 125))
        overlay.alpha_composite(bd_layer)

    for patch, paste_x, paste_y in rendered_items:
        _safe_alpha_paste(overlay, patch, paste_x, paste_y)
    if sub_draw_cmd is not None:
        _safe_alpha_paste(overlay, sub_draw_cmd[0], sub_draw_cmd[1], sub_draw_cmd[2])

    if all_x2 <= all_x1:
        return None
    return (all_x1 - 24, all_y1 - 16, all_x2 + 24, all_y2 + 16)


def resolve_section_subtitle_style(
    raw_text: str,
    is_chorus: bool,
    base_eff_key: str,
    has_word_timings: bool = False,
) -> Tuple[str, str, Optional[Tuple[int, int, int]]]:
    """
    段落級動態排版：依歌詞語意與音樂高潮自動切換字幕表現風格（零手動設定即可擺脫模板感）：
    - 口白／獨白（成對「」『』"" 或 [口白]/[spoken]） -> soft_fade 電影對白感＋暖金柔光
    - 副歌高潮（is_chorus 或句首 [!]/★） -> 若主風格為柔和敘事型，自動升級為 karaoke_sweep / bounce_pop
    - 主歌 -> 維持使用者選擇的 base_eff_key
    回傳：(effective_eff_key, section_kind, glow_override_or_None)
    """
    txt = (raw_text or "").strip()
    primary = split_bilingual(txt)[0].strip() if txt else ""
    clean_p, has_climax = _strip_climax_marker(primary)

    # 1. 口白／獨白偵測
    low_p = clean_p.lower()
    is_spoken = (
        (len(clean_p) >= 2 and (
            (clean_p.startswith("「") and clean_p.endswith("」"))
            or (clean_p.startswith("『") and clean_p.endswith("』"))
            or (clean_p.startswith("“") and clean_p.endswith("”"))
            or (clean_p.startswith('"') and clean_p.endswith('"'))
        ))
        or low_p.startswith(("[口白]", "[spoken]", "(口白)", "（口白）"))
    )
    if is_spoken:
        return "soft_fade", "spoken", (251, 191, 36)

    # 2. 副歌高潮自動升級動態風格
    if is_chorus or has_climax:
        if base_eff_key in ("soft_fade", "apple_scroll", "rolling_preview"):
            return ("karaoke_sweep" if has_word_timings else "bounce_pop"), "chorus", None
        return base_eff_key, "chorus", None

    return base_eff_key, "verse", None


def _bilingual_rgb(choice: str, accent_rgb: Tuple[int, int, int], plain=(224, 232, 255)) -> Tuple[int, int, int]:
    key = str(choice or "soft_white").strip().lower()
    if key == "accent" or "主題" in key:
        return accent_rgb
    if key == "warm_gold" or "暖金" in key:
        return (255, 224, 150)
    if key == "mint_cyan" or "薄荷" in key:
        return (165, 243, 252)
    return plain


def draw_subtitle_on_overlay(
    overlay: Image.Image,
    W: int,
    H: int,
    t: float,
    subtitles: List[Tuple[float, float, str]],
    word_timing_map: Dict,
    font_main: ImageFont.ImageFont,
    font_sub: ImageFont.ImageFont,
    font_preview: ImageFont.ImageFont,
    subtitle_effect: str,
    enable_glow: bool,
    accent_rgb: Tuple[int, int, int],
    sub_offset_x: int,
    sub_offset_y: int,
    cache: Optional[SubtitleLayerCache] = None,
    is_live_preview: bool = False,
    sub_backdrop: str = "無底框 (純淨柔光)",
    glow_rgb_override: Optional[Tuple[int, int, int]] = None,
    is_chorus: bool = False,
    beat_pulse: float = 0.0,
    enable_section_styles: bool = False,
    bilingual_sub_color: str = "soft_white",
) -> Optional[Tuple[int, int, int, int]]:
    """
    高質感 MV 字幕引擎（支援多行卡拉OK逐字掃光、雙語排版、底框風格、段落級動態切換與安全裁切）。
    """
    active_idx = -1
    for idx, (s_sec, e_sec, _) in enumerate(subtitles):
        if s_sec <= t < e_sec:
            active_idx = idx
            break

    eff_key = normalize_subtitle_effect_key(subtitle_effect)
    bd_key = normalize_sub_backdrop_key(sub_backdrop)

    # 段落級動態排版：依主歌／副歌／口白自動切換字幕動畫與光暈色調
    if enable_section_styles and active_idx >= 0:
        act_s, _, act_txt = subtitles[active_idx]
        def _wt_key_sec(k) -> Optional[float]:
            val = k[0] if (isinstance(k, (tuple, list)) and len(k) >= 1) else k
            try:
                return float(val)
            except (TypeError, ValueError):
                return None
        has_wt = bool(word_timing_map) and any(
            (ks is not None and abs(ks - float(act_s)) <= 0.15)
            for ks in (_wt_key_sec(k) for k in word_timing_map.keys())
        )
        eff_key, _sec_kind, sec_glow = resolve_section_subtitle_style(
            act_txt, is_chorus=is_chorus, base_eff_key=eff_key, has_word_timings=has_wt
        )
        if sec_glow is not None:
            glow_rgb_override = sec_glow

    # Apple Music 多行平滑滾動模式（專屬多行排版與平滑上推引擎）
    if eff_key == "apple_scroll":
        if H > W:
            max_text_w = int(W * 0.80)
            base_y = int(H * (0.805 if bd_key == "airy_glow" else 0.61))
        elif H == W:
            max_text_w = int(W * 0.82)
            base_y = int(H * 0.76)
        else:
            max_text_w = int(W * 0.72)
            base_y = int(H * 0.80)
        anchor_cx = W // 2 + sub_offset_x
        min_ay = max(24, int(H * 0.08))
        max_ay = H - max(36, int(H * 0.07))
        anchor_y = max(min_ay, min(max_ay, base_y + sub_offset_y))
        glow_rgb = glow_rgb_override if glow_rgb_override else (accent_rgb if accent_rgb != (255, 255, 255) else (129, 140, 248))
        return _draw_apple_music_scroll_subtitles(
            overlay=overlay,
            W=W,
            H=H,
            t=t,
            subtitles=subtitles,
            active_idx=active_idx,
            font_main=font_main,
            font_sub=font_sub,
            font_preview=font_preview,
            enable_glow=enable_glow,
            glow_rgb=glow_rgb,
            anchor_cx=anchor_cx,
            anchor_y=anchor_y,
            max_text_w=max_text_w,
            cache=cache,
            is_live_preview=is_live_preview,
            bd_key=bd_key,
            is_chorus=is_chorus,
            beat_pulse=beat_pulse,
        )

    if active_idx == -1:
        if not is_live_preview:
            return None
        if subtitles:
            active_idx = 0
            sub_start, sub_end, raw_text = subtitles[0]
            fade_alpha = 1.0
        else:
            sub_start, sub_end, raw_text = 0.0, 10.0, "Dreamer Studio 柔光字幕預覽 || 可直接拖曳調整位置"
            fade_alpha = 1.0
    else:
        sub_start, sub_end, raw_text = subtitles[active_idx]
        fade_alpha = compute_fade_alpha(t, sub_start, sub_end, fade_sec=0.18)

    if fade_alpha <= 0.01:
        return None

    clean_raw_text, has_climax_tag = _strip_climax_marker(raw_text)
    is_climax = bool(is_chorus or has_climax_tag)
    if is_climax:
        enable_glow = True

    main_text, sub_text = split_bilingual(clean_raw_text)
    if eff_key in LAYOUTS:
        whole = is_live_preview and t < sub_start
        words = word_timing_map.get((round(float(sub_start), 2), raw_text.strip())) if word_timing_map else None
        # 沒有逐字時間時，前七成時間就出完整句，留時間給人讀
        early = sub_start + (sub_end - sub_start) * 0.7
        drawn = draw_lyric_layout(
            eff_key, overlay, W, H, t, main_text, sub_text, font_main,
            len(main_text) + 1 if whole else _compute_karaoke_progress(t, sub_start, sub_end if words else early, main_text, words),
            fade_alpha, sub_offset_x, sub_offset_y, cache,
            glow_rgb_override or accent_rgb, enable_glow, accent_rgb, _bilingual_rgb(bilingual_sub_color, accent_rgb),
        )
        if drawn:
            return drawn
        eff_key = "soft_fade"
    # 9:16 直式留出左右安全邊距（避開 Reels/Shorts/TikTok 右側按讚列）；16:9 避開中央聲浪、左下進度條與右下黑膠
    if H > W:
        max_text_w = int(W * 0.78)
        base_y = int(H * (0.805 if bd_key == "airy_glow" else 0.61))
    elif H == W:
        max_text_w = int(W * 0.82)
        base_y = int(H * 0.76)
    else:
        max_text_w = int(W * 0.68)
        base_y = int(H * 0.80)
    draw_tmp = ImageDraw.Draw(overlay)
    wrapped_main = wrap_text_lines(draw_tmp, main_text, font_main, max_text_w)
    if not wrapped_main:
        return None

    anchor_cx = W // 2 + sub_offset_x
    # 防呆邊界保護：避免舊設定檔或過度拖曳把字幕推到畫面外看不見
    min_ay = max(24, int(H * 0.08))
    max_ay = H - max(36, int(H * 0.07))
    anchor_y = max(min_ay, min(max_ay, base_y + sub_offset_y))

    glow_rgb = glow_rgb_override if glow_rgb_override else (accent_rgb if accent_rgb != (255, 255, 255) else (129, 140, 248))
    ai_words = word_timing_map.get((round(float(sub_start), 2), raw_text.strip())) if word_timing_map else None

    is_airy_bd = (bd_key == "airy_glow")
    eff_stroke = 0 if is_airy_bd else 2

    # 1. 建構主歌詞圖層（支援單行與多行卡拉OK逐字掃光！）
    if eff_key == "karaoke_sweep":
        base_key = ("kara_base", tuple(wrapped_main), getattr(font_main, "size", 42), enable_glow, is_airy_bd)
        lit_key = ("kara_lit", tuple(wrapped_main), getattr(font_main, "size", 42), glow_rgb, enable_glow, is_airy_bd)
        base_item = cache.get(base_key) if cache else None
        lit_item = cache.get(lit_key) if cache else None
        if base_item is None:
            bp, bpx, bpy, b_rects = _render_styled_text_patch(
                wrapped_main, font_main, (235, 238, 248) if is_airy_bd else (188, 194, 214),
                glow_rgb if is_airy_bd else (25, 30, 50), is_airy_bd, stroke_width=eff_stroke, airy_soft_glow=is_airy_bd,
            )
            base_item = (_apply_alpha_scale(bp, 0.56), bpx, bpy, b_rects)
            if cache:
                cache.put(base_key, base_item)
        if lit_item is None:
            lit_item = _render_styled_text_patch(
                wrapped_main, font_main, (255, 255, 255), glow_rgb, enable_glow or is_airy_bd,
                stroke_width=eff_stroke, airy_soft_glow=is_airy_bd,
            )
            if cache:
                cache.put(lit_key, lit_item)

        base_patch, bpx, bpy, _ = base_item
        lit_patch, lpx, lpy, lit_rects = lit_item

        prog_chars = len(main_text) * 0.58 if (is_live_preview and active_idx == 0 and t < sub_start) else _compute_karaoke_progress(t, sub_start, sub_end, main_text, ai_words)

        combined = Image.new("RGBA", lit_patch.size, (0, 0, 0, 0))
        bx = (lit_patch.width - base_patch.width) // 2
        by = (lit_patch.height - base_patch.height) // 2
        _safe_alpha_paste(combined, base_patch, bx, by)

        # 逐行計算掃光範圍（完整支援單行與自動換行後的多行）
        char_cursor = 0
        for line_idx, (ln_text, rect) in enumerate(zip(wrapped_main, lit_rects)):
            ln_len = max(1, len(ln_text))
            local_prog = prog_chars - char_cursor
            end_cursor = char_cursor + len(ln_text)
            char_cursor = end_cursor + (1 if line_idx + 1 < len(wrapped_main) and main_text[end_cursor:end_cursor + 1] == " " else 0)

            band_y1 = 0 if line_idx == 0 else max(0, rect[1] - 10)
            band_y2 = lit_patch.height if line_idx == len(wrapped_main) - 1 else min(lit_patch.height, rect[3] + 10)

            if local_prog >= ln_len:
                strip = lit_patch.crop((0, band_y1, lit_patch.width, band_y2))
                _safe_alpha_paste(combined, strip, 0, band_y1)
            elif local_prog > 0:
                whole_c = int(local_prog)
                frac_c = local_prog - whole_c
                full_w = _measure_text_width(draw_tmp, ln_text, font_main)
                pref_w = _measure_text_width(draw_tmp, ln_text[:whole_c], font_main)
                next_w = _measure_text_width(draw_tmp, ln_text[whole_c:whole_c + 1], font_main) if whole_c < len(ln_text) else 0.0
                sweep_ratio = min(1.0, max(0.0, (pref_w + next_w * frac_c) / max(1.0, full_w)))
                clip_x = int(rect[0] + (rect[2] - rect[0]) * sweep_ratio)
                if clip_x > 0:
                    strip = lit_patch.crop((0, band_y1, min(lit_patch.width, clip_x), band_y2))
                    _safe_alpha_paste(combined, strip, 0, band_y1)

        main_patch, pad_x, pad_y = _apply_alpha_scale(combined, fade_alpha), lpx, lpy

    elif eff_key == "word_pop":
        prog_chars = len(main_text) if (is_live_preview and active_idx == 0 and t < sub_start) else _compute_karaoke_progress(t, sub_start, sub_end, main_text, ai_words)
        vis_cnt = max(1, min(len(main_text), int(prog_chars) + 1))
        wp_sub = main_text[:vis_cnt]
        wp_key = ("word_pop", wp_sub, max_text_w, getattr(font_main, "size", 42), glow_rgb, enable_glow)
        cached_wp = cache.get(wp_key) if cache else None
        if cached_wp is None:
            vis_lines = wrap_text_lines(draw_tmp, wp_sub, font_main, max_text_w)
            cached_wp = _render_styled_text_patch(vis_lines or [main_text[:1]], font_main, (255, 255, 255), glow_rgb, enable_glow, stroke_width=2)
            if cache:
                cache.put(wp_key, cached_wp)
        patch_raw, pad_x, pad_y, _ = cached_wp
        main_patch = _apply_alpha_scale(patch_raw, fade_alpha)

    elif eff_key == "bounce_pop":
        # 短影音爆款彈性跳字：進場 0.28s 過衝彈跳 + 粗深描邊 + 主題外發光
        b_key = ("bounce", tuple(wrapped_main), getattr(font_main, "size", 42), glow_rgb, enable_glow)
        cached = cache.get(b_key) if cache else None
        if cached is None:
            cached = _render_styled_text_patch(wrapped_main, font_main, (255, 255, 255), glow_rgb, True, stroke_width=3)
            if cache:
                cache.put(b_key, cached)
        patch_raw, pad_x, pad_y, _ = cached
        dt_in = max(0.0, t - sub_start)
        if dt_in < 0.28:
            u = dt_in / 0.28
            # 彈性過衝曲線：0.78 -> 1.14 -> 1.00
            b_scale = 0.78 + 0.22 * u + 0.16 * math.sin(u * math.pi)
        else:
            b_scale = 1.0 + 0.03 * float(beat_pulse)
        scaled_p = _apply_kinetic_transform(patch_raw, b_scale)
        pad_x = int(round(pad_x * b_scale))
        pad_y = int(round(pad_y * b_scale))
        main_patch = _apply_alpha_scale(scaled_p, fade_alpha)

    elif eff_key == "word_highlight":
        # TikTok / CapCut 爆款逐字高亮跳動：整句顯示柔白，當前唱到的字／詞以主題色發光高亮＋彈起
        prog_chars = len(main_text) * 0.45 if (is_live_preview and active_idx == 0 and t < sub_start) else _compute_karaoke_progress(t, sub_start, sub_end, main_text, ai_words)
        cur_c = max(0, min(max(0, len(main_text) - 1), int(prog_chars)))
        # 若為英文單字，將高亮範圍擴展到整個單字
        hl_s = cur_c
        hl_e = min(len(main_text), cur_c + 1)
        if hl_s < len(main_text) and main_text[hl_s].isascii() and main_text[hl_s].isalnum():
            while hl_s > 0 and main_text[hl_s - 1].isascii() and main_text[hl_s - 1].isalnum():
                hl_s -= 1
            while hl_e < len(main_text) and main_text[hl_e].isascii() and main_text[hl_e].isalnum():
                hl_e += 1
        wh_key = ("wh", tuple(wrapped_main), hl_s, hl_e, getattr(font_main, "size", 42), accent_rgb, glow_rgb, enable_glow)
        cached_wh = cache.get(wh_key) if cache else None
        if cached_wh is None:
            base_p, bpx, bpy, b_rects = _render_styled_text_patch(wrapped_main, font_main, (245, 248, 255), (12, 16, 32), False, stroke_width=3)
            lit_p, lpx, lpy, l_rects = _render_styled_text_patch(wrapped_main, font_main, accent_rgb, glow_rgb, True, stroke_width=3)
            comb = Image.new("RGBA", lit_p.size, (0, 0, 0, 0))
            _safe_alpha_paste(comb, base_p, (lit_p.width - base_p.width) // 2, (lit_p.height - base_p.height) // 2)
            cc = 0
            for li, (ln_t, rect) in enumerate(zip(wrapped_main, l_rects)):
                ln_start = cc
                ln_end = cc + len(ln_t)
                cc = ln_end + (1 if li + 1 < len(wrapped_main) and main_text[ln_end:ln_end + 1] == " " else 0)
                ov_s = max(hl_s, ln_start) - ln_start
                ov_e = min(hl_e, ln_end) - ln_start
                if ov_e > ov_s:
                    full_w = max(1.0, _measure_text_width(draw_tmp, ln_t, font_main))
                    x_s = _measure_text_width(draw_tmp, ln_t[:ov_s], font_main)
                    x_e = _measure_text_width(draw_tmp, ln_t[:ov_e], font_main)
                    # 句首句尾留光暈空間；句中只取這個字，不沾到左右的字
                    edge = max(4, int(getattr(font_main, "size", 42) * 0.3))
                    rx1 = max(0, int(round(rect[0] + (rect[2] - rect[0]) * (x_s / full_w))) - (edge if ov_s == 0 else 0))
                    rx2 = min(lit_p.width, int(round(rect[0] + (rect[2] - rect[0]) * (x_e / full_w))) + (edge if ov_e == len(ln_t) else 0))
                    ry1 = max(0, rect[1] - 12)
                    ry2 = min(lit_p.height, rect[3] + 12)
                    if rx2 > rx1 and ry2 > ry1:
                        tok_strip = lit_p.crop((rx1, ry1, rx2, ry2))
                        comb.paste((0, 0, 0, 0), (rx1, ry1, rx2, ry2))  # 移走原本的字，才不會疊出雙影
                        _safe_alpha_paste(comb, tok_strip, rx1, max(0, ry1 - 4))
            cached_wh = (comb, lpx, lpy, l_rects)
            if cache:
                cache.put(wh_key, cached_wh)
        patch_raw, pad_x, pad_y, _ = cached_wh
        main_patch = _apply_alpha_scale(patch_raw, fade_alpha)

    else:
        m_key = ("main", tuple(wrapped_main), getattr(font_main, "size", 42), glow_rgb, enable_glow, is_airy_bd)
        cached = cache.get(m_key) if cache else None
        if cached is None:
            cached = _render_styled_text_patch(
                wrapped_main, font_main, (255, 255, 255), glow_rgb, enable_glow or is_airy_bd,
                stroke_width=eff_stroke, airy_soft_glow=is_airy_bd,
            )
            if cache:
                cache.put(m_key, cached)
        patch_raw, pad_x, pad_y, _ = cached
        main_patch = _apply_alpha_scale(patch_raw, fade_alpha)

    # 預先計算雙語副歌詞 patch（支援獨立雙語譯文配色，方便底框一起包覆）
    spatch = None
    spx = spy = 0
    if sub_text:
        wrapped_sub = wrap_text_lines(draw_tmp, sub_text, font_sub, max_text_w)
        if wrapped_sub:
            sub_rgb = _bilingual_rgb(bilingual_sub_color, accent_rgb, (245, 248, 255) if is_airy_bd else (224, 232, 255))
            s_key = ("sub", tuple(wrapped_sub), getattr(font_sub, "size", 28), sub_rgb, is_airy_bd)
            scached = cache.get(s_key) if cache else None
            if scached is None:
                scached = _render_styled_text_patch(
                    wrapped_sub, font_sub, sub_rgb, glow_rgb if is_airy_bd else (20, 24, 48),
                    is_airy_bd, stroke_width=eff_stroke, airy_soft_glow=is_airy_bd,
                )
                if cache:
                    cache.put(s_key, scached)
            sp_raw, spx, spy, _ = scached
            spatch = _apply_alpha_scale(sp_raw, fade_alpha * 0.92)

    # 副歌高潮句 Kinetic Typography：進場彈性放大 + 重拍能量微震
    k_shake_x = k_shake_y = 0
    if is_climax:
        dt_in = max(0.0, t - sub_start)
        pop = 1.0 + 0.07 * math.sin(min(1.0, dt_in / 0.24) * math.pi) if dt_in < 0.24 else 1.0
        k_scale = min(1.24, (1.13 + 0.045 * float(beat_pulse)) * pop)
        main_patch = _apply_kinetic_transform(main_patch, k_scale)
        pad_x = int(round(pad_x * k_scale))
        pad_y = int(round(pad_y * k_scale))
        if beat_pulse > 0.55:
            amp = (float(beat_pulse) - 0.55) * 8.0
            k_shake_x = int(round(amp * math.sin(t * 41.0)))
            k_shake_y = int(round(amp * 0.65 * math.cos(t * 37.0)))

    paste_x = int(anchor_cx - main_patch.width // 2) + k_shake_x
    paste_y = int(anchor_y - main_patch.height // 2) + k_shake_y
    cur_bottom = paste_y + main_patch.height - pad_y

    content_x1 = paste_x + pad_x
    content_y1 = paste_y + pad_y
    content_x2 = paste_x + main_patch.width - pad_x
    content_y2 = cur_bottom

    sx = sy = 0
    if spatch is not None:
        sx = int(anchor_cx - spatch.width // 2)
        sy = int(cur_bottom + 8 - spy)
        content_x1 = min(content_x1, sx + spx)
        content_x2 = max(content_x2, sx + spatch.width - spx)
        content_y2 = max(content_y2, sy + spatch.height - spy)

    # 繪製可選字幕底框（微霧膠囊 / 電影漸層底條；僅配置緊湊局部 patch 避免全螢幕 8MB 配置與合成）
    if bd_key != "none":
        a_pill = int(148 * fade_alpha)
        a_border = int(95 * fade_alpha)
        if bd_key == "frosted_pill":
            rx1 = max(16, content_x1 - 30)
            ry1 = max(12, content_y1 - 14)
            rx2 = min(W - 16, content_x2 + 30)
            ry2 = min(H - 12, content_y2 + 16)
            bw = max(4, rx2 - rx1 + 4)
            bh = max(4, ry2 - ry1 + 4)
            bd_patch = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
            ImageDraw.Draw(bd_patch).rounded_rectangle(
                [2, 2, bw - 3, bh - 3],
                radius=22,
                fill=(10, 12, 24, a_pill),
                outline=(glow_rgb[0], glow_rgb[1], glow_rgb[2], a_border),
                width=2,
            )
            _safe_alpha_paste(overlay, bd_patch, rx1 - 2, ry1 - 2)
        elif bd_key == "cinema_bar":
            ry1 = max(0, content_y1 - 18)
            ry2 = min(H, content_y2 + 18)
            bh = max(4, ry2 - ry1 + 1)
            bd_patch = Image.new("RGBA", (W, bh), (6, 8, 16, int(135 * fade_alpha)))
            bd_draw = ImageDraw.Draw(bd_patch)
            bd_draw.line([(int(W * 0.12), 0), (int(W * 0.88), 0)], fill=(glow_rgb[0], glow_rgb[1], glow_rgb[2], int(85 * fade_alpha)), width=1)
            bd_draw.line([(int(W * 0.12), bh - 1), (int(W * 0.88), bh - 1)], fill=(glow_rgb[0], glow_rgb[1], glow_rgb[2], int(85 * fade_alpha)), width=1)
            _safe_alpha_paste(overlay, bd_patch, 0, ry1)

    _safe_alpha_paste(overlay, main_patch, paste_x, paste_y)
    if spatch is not None:
        _safe_alpha_paste(overlay, spatch, sx, sy)
        cur_bottom = sy + spatch.height - spy

    bbox_x1 = content_x1 - 20
    bbox_y1 = content_y1 - 10
    bbox_x2 = content_x2 + 20
    bbox_y2 = content_y2 + 10

    # 3. 上下句滾動預告
    if eff_key == "rolling_preview" and active_idx >= 0 and active_idx + 1 < len(subtitles):
        next_main, _ = split_bilingual(subtitles[active_idx + 1][2])
        wrapped_next = wrap_text_lines(draw_tmp, next_main, font_preview, max_text_w)
        if wrapped_next:
            p_key = ("prev", tuple(wrapped_next), getattr(font_preview, "size", 30))
            pcached = cache.get(p_key) if cache else None
            if pcached is None:
                pcached = _render_styled_text_patch(wrapped_next[:1], font_preview, (215, 222, 244), (15, 18, 32), False, stroke_width=1)
                if cache:
                    cache.put(p_key, pcached)
            ppatch, ppx, ppy, _ = pcached
            ppatch = _apply_alpha_scale(ppatch, fade_alpha * 0.48)
            px = int(anchor_cx - ppatch.width // 2)
            py = int(cur_bottom + 16 - ppy)
            if py + ppatch.height <= H - 8:
                _safe_alpha_paste(overlay, ppatch, px, py)

    return (bbox_x1, bbox_y1, bbox_x2, bbox_y2)


# ==================== 片尾收束特效引擎（電影級 CRT 電視關機 0.45s / 絲滑中心漩渦坍縮 0.60s） ====================
_VORTEX_GRID_CACHE: Dict[Tuple[int, int], Tuple[np.ndarray, np.ndarray]] = {}
_CRT_SCANLINE_CACHE: Dict[int, np.ndarray] = {}


def get_ending_effect_duration(ending_effect: str) -> float:
    """回傳片尾收束特效精準時長（秒）。"""
    key = normalize_ending_effect_key(ending_effect)
    if key == "crt_off":
        return 0.45
    if key == "vortex_collapse":
        return 0.60
    return 0.0


def _get_vortex_polar_grid(W: int, H: int) -> Tuple[np.ndarray, np.ndarray]:
    cached = _VORTEX_GRID_CACHE.get((W, H))
    if cached is not None:
        return cached
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    cx = (W - 1) * 0.5
    cy = (H - 1) * 0.5
    # 以較短邊正規化半徑，讓 16:9 與 9:16 都是正圓漩渦不橢圓變形
    norm_r = max(1.0, min(W, H) * 0.5)
    dx = (xx - cx) / norm_r
    dy = (yy - cy) / norm_r
    r = np.sqrt(dx * dx + dy * dy)
    theta = np.arctan2(dy, dx)
    if len(_VORTEX_GRID_CACHE) >= 6:
        _VORTEX_GRID_CACHE.clear()
    _VORTEX_GRID_CACHE[(W, H)] = (r, theta)
    return r, theta


def _get_crt_scanlines(H: int) -> np.ndarray:
    cached = _CRT_SCANLINE_CACHE.get(H)
    if cached is not None:
        return cached
    ys = np.arange(H, dtype=np.float32)
    # 細膩 CRT 掃描線週期紋理 (0..1)
    pat = (0.5 + 0.5 * np.cos(ys * (math.pi * 0.85)))[:, None, None]
    if len(_CRT_SCANLINE_CACHE) >= 8:
        _CRT_SCANLINE_CACHE.clear()
    _CRT_SCANLINE_CACHE[H] = pat
    return pat


def _bilinear_sample_rgb(
    src: np.ndarray,
    fx: np.ndarray,
    fy: np.ndarray,
) -> Tuple[np.ndarray, np.ndarray]:
    """
    純 NumPy 向量化 4-tap 雙線性內插取樣：徹底消除最近鄰取樣造成的旋轉鋸齒與像素跳動感！
    回傳 (sampled_float32_rgb, in_bounds_float32_mask)。
    """
    H, W = src.shape[:2]
    valid = (fx >= 0.0) & (fx <= (W - 1.001)) & (fy >= 0.0) & (fy <= (H - 1.001))
    fx_c = np.clip(fx, 0.0, float(W - 1))
    fy_c = np.clip(fy, 0.0, float(H - 1))

    x0 = np.floor(fx_c).astype(np.int32)
    y0 = np.floor(fy_c).astype(np.int32)
    x1 = np.minimum(x0 + 1, W - 1)
    y1 = np.minimum(y0 + 1, H - 1)

    wx = (fx_c - x0)[:, :, None]
    wy = (fy_c - y0)[:, :, None]

    c00 = src[y0, x0].astype(np.float32)
    c10 = src[y0, x1].astype(np.float32)
    c01 = src[y1, x0].astype(np.float32)
    c11 = src[y1, x1].astype(np.float32)

    top = c00 * (1.0 - wx) + c10 * wx
    bot = c01 * (1.0 - wx) + c11 * wx
    sampled = top * (1.0 - wy) + bot * wy
    return sampled, valid.astype(np.float32)


def apply_ending_effect_to_frame(
    frame_rgb: np.ndarray,
    t: float,
    effect_start: float,
    ending_effect: str,
) -> np.ndarray:
    """
    對 RGB 影格陣列 (H, W, 3) 套用電影級絲滑片尾收束特效：
      - crt_off (0.45s)：
          0.00~0.23s 磁偏轉失鎖垂直壓扁 + RGB 色差分離 + 掃描線 + 磷光輝光過曝
          0.23~0.39s 保留原畫面色帶的柔邊高壓電子束水平極速收縮 + 十字星芒輝光
          0.39~0.45s 中心磷光餘暉微光點柔順消散至純黑 #000000
      - vortex_collapse (0.60s)：
          0.00~0.60s 雙線性抗鋸齒流體差速漩渦 (0°->540°) + 輕微 RGB 色散 + 能量吸積光環 + 中心奇點星光吞噬
    """
    key = normalize_ending_effect_key(ending_effect)
    if key == "none":
        return frame_rgb

    dt = float(t) - float(effect_start)
    if dt < 0.0:
        return frame_rgb

    H, W = frame_rgb.shape[:2]

    if key == "crt_off":
        if dt >= 0.45:
            return np.zeros((H, W, 3), dtype=np.uint8)

        out = np.zeros((H, W, 3), dtype=np.float32)
        cy = (H - 1) * 0.5
        cx = (W - 1) * 0.5

        if dt <= 0.23:
            # 階段一：0.00~0.23s 絲滑 S-curve 垂直壓扁 + 磁偏轉水平微撐 + RGB 色差分離 + 掃描線
            u = max(0.0, min(1.0, dt / 0.23))
            # 平滑起步再急加速，避免第 1 幀突兀跳動
            s_curve = 0.5 * (1.0 - math.cos(math.pi * u))
            ease = 0.45 * s_curve + 0.55 * (u ** 2.6)

            cur_h = max(3, int(round(H * (1.0 - ease * 0.992))))
            # 模擬真實 CRT 垂直磁偏轉失效時水平略微撐寬 (1.00x -> 1.05x)
            stretch_w = max(W, int(round(W * (1.0 + 0.055 * math.sin(math.pi * u)))))
            img_src = Image.fromarray(frame_rgb)
            squashed = np.asarray(img_src.resize((stretch_w, cur_h), Image.Resampling.BILINEAR), dtype=np.float32)
            if stretch_w > W:
                sx0 = (stretch_w - W) // 2
                squashed = squashed[:, sx0 : sx0 + W, :]

            # 類比失鎖 RGB 色差分離（隨壓縮速度峰值出現）
            vel = math.sin(math.pi * u)
            chroma_px = int(round(max(1.0, W * 0.0075) * vel))
            if chroma_px > 0 and W > chroma_px * 2:
                r_ch = np.roll(squashed[:, :, 0], -chroma_px, axis=1)
                b_ch = np.roll(squashed[:, :, 2], chroma_px, axis=1)
                squashed[:, :, 0] = squashed[:, :, 0] * 0.45 + r_ch * 0.55
                squashed[:, :, 2] = squashed[:, :, 2] * 0.45 + b_ch * 0.55

            # 掃描線與電子束聚焦過曝（保留畫面原色與聲浪層次直到最後一刻才匯聚成白熱電子束）
            scan_pat = _get_crt_scanlines(cur_h)
            scan_strength = 0.28 * math.sin(math.pi * min(1.0, u * 1.05))
            squashed *= (1.0 - scan_strength + scan_strength * scan_pat)

            gain = 1.0 + 1.10 * (u ** 1.8)
            white_add = 255.0 * 0.48 * (u ** 3.2)
            # 上下邊緣 1~2px 柔和抗鋸齒羽化，消除硬截斷感
            if cur_h >= 6:
                edge_a = np.ones((cur_h, 1, 1), dtype=np.float32)
                edge_a[0] = 0.45
                edge_a[-1] = 0.45
                edge_a[1] = 0.82
                edge_a[-2] = 0.82
                squashed = np.clip(squashed * gain + white_add, 0.0, 255.0) * edge_a
            else:
                squashed = np.clip(squashed * gain + white_add, 0.0, 255.0)

            y0 = max(0, int(round(cy)) - cur_h // 2)
            y1 = min(H, y0 + cur_h)
            out[y0:y1, :, :] = squashed[: (y1 - y0), :, :]

            # 多層青白磷光輝光（越接近水平電子束越璀璨，無縫銜接階段二）
            if u > 0.25:
                halo_u = (u - 0.25) / 0.75
                halo_h = max(8, int(round(H * (0.045 * halo_u + 0.012))))
                hy0 = max(0, y0 - halo_h)
                hy1 = min(H, y1 + halo_h)
                ys = np.arange(hy0, hy1, dtype=np.float32)
                dist_y = np.maximum(0.0, np.abs(ys - cy) - cur_h * 0.42) / max(1.0, float(halo_h))
                glow_inner = np.exp(-(dist_y ** 1.35) * 4.5) * (150.0 * halo_u)
                glow_outer = np.exp(-dist_y * 2.1) * (58.0 * halo_u)
                glow_rgb = np.stack([
                    glow_inner * 0.80 + glow_outer * 0.45,
                    glow_inner * 0.96 + glow_outer * 0.78,
                    glow_inner * 1.00 + glow_outer * 1.00,
                ], axis=1)[:, None, :]
                out[hy0:hy1, :, :] += glow_rgb

            return np.clip(out, 0.0, 255.0).astype(np.uint8)

        if dt <= 0.39:
            # 階段二：0.23~0.39s 柔邊高壓電子束水平極速收縮 + 原畫面水平色彩殘影 + 中心十字星芒
            u = max(0.0, min(1.0, (dt - 0.23) / 0.16))
            ease = 0.35 * (0.5 * (1.0 - math.cos(math.pi * u))) + 0.65 * (u ** 2.3)
            half_w = max(2.0, (W * 0.5) * (1.0 - ease * 0.985))

            # 取出原畫面水平平均色彩帶，與高亮青白核心融合（比死白矩形有質感得多）
            mid_band = frame_rgb[max(0, H // 2 - max(2, H // 14)) : min(H, H // 2 + max(2, H // 14)), :, :]
            row_col = mid_band.mean(axis=0).astype(np.float32)  # (W, 3)
            beam_tint = np.clip(row_col * 0.35 + np.array([218.0, 244.0, 255.0], dtype=np.float32) * 0.78, 0.0, 255.0)

            xs = np.arange(W, dtype=np.float32)
            # Super-Gaussian 柔邊水平輪廓（零硬邊、收縮絲滑）
            dx_n = np.abs(xs - cx) / max(1.5, half_w)
            horiz_prof = np.exp(-(dx_n ** 6.0) * 1.35)
            energy_boost = 1.0 + 0.35 * math.sin(math.pi * u)

            halo_h = max(10, int(round(H * (0.042 * (1.0 - u * 0.55) + 0.012))))
            hy0 = max(0, int(round(cy)) - halo_h)
            hy1 = min(H, int(round(cy)) + halo_h + 1)
            ys = np.arange(hy0, hy1, dtype=np.float32)
            dy_px = np.abs(ys - cy)

            core_y = np.exp(-((dy_px / max(1.1, H * 0.0024)) ** 2.0))  # 細緻抗鋸齒亮白核心
            inner_y = np.exp(-(dy_px / max(2.5, halo_h * 0.28)) ** 1.3)
            outer_y = np.exp(-(dy_px / max(4.0, halo_h * 0.72)))

            strip = (
                core_y[:, None, None] * (beam_tint[None, :, :] * (1.18 * energy_boost))
                + inner_y[:, None, None] * np.array([150.0, 215.0, 255.0], dtype=np.float32)[None, None, :] * 0.78
                + outer_y[:, None, None] * np.array([65.0, 125.0, 225.0], dtype=np.float32)[None, None, :] * 0.42
            ) * horiz_prof[None, :, None]
            out[hy0:hy1, :, :] += strip

            # 中心匯聚十字星芒（隨水平收縮越亮，準備交棒給階段三餘暉光點）
            star_r = max(14, int(round(min(W, H) * (0.055 + 0.045 * u))))
            sy0, sy1 = max(0, int(round(cy)) - star_r), min(H, int(round(cy)) + star_r + 1)
            sx0, sx1 = max(0, int(round(cx)) - star_r * 2), min(W, int(round(cx)) + star_r * 2 + 1)
            gy, gx = np.mgrid[sy0:sy1, sx0:sx1].astype(np.float32)
            dd = np.sqrt(((gx - cx) / max(1.0, star_r * 0.26)) ** 2 + ((gy - cy) / max(1.0, star_r * 0.26)) ** 2)
            flare_core = np.exp(-(dd ** 1.45)) * (255.0 * (0.55 + 0.55 * u))
            flare_h = np.exp(-np.abs(gy - cy) * 0.65 - np.abs(gx - cx) / max(1.0, star_r * 0.9)) * (165.0 * (0.4 + 0.6 * u))
            flare_v = np.exp(-np.abs(gx - cx) * 0.65 - np.abs(gy - cy) / max(1.0, star_r * 0.55)) * (115.0 * u)
            f_tot = flare_core + flare_h + flare_v
            out[sy0:sy1, sx0:sx1, 0] += f_tot * 0.88
            out[sy0:sy1, sx0:sx1, 1] += f_tot * 0.97
            out[sy0:sy1, sx0:sx1, 2] += f_tot * 1.00
            return np.clip(out, 0.0, 255.0).astype(np.uint8)

        # 階段三：0.39~0.45s 中心磷光餘暉星點柔順消散至純黑（零突兀切斷）
        u3 = max(0.0, min(1.0, (dt - 0.39) / 0.06))
        decay = (1.0 - u3) ** 2.1
        dot_r = max(12, int(round(min(W, H) * 0.065 * (0.35 + 0.65 * (1.0 - u3)))))
        sy0, sy1 = max(0, int(round(cy)) - dot_r), min(H, int(round(cy)) + dot_r + 1)
        sx0, sx1 = max(0, int(round(cx)) - dot_r * 2), min(W, int(round(cx)) + dot_r * 2 + 1)
        gy, gx = np.mgrid[sy0:sy1, sx0:sx1].astype(np.float32)
        d_rad = np.sqrt(((gx - cx) / max(1.0, dot_r * 0.24)) ** 2 + ((gy - cy) / max(1.0, dot_r * 0.24)) ** 2)
        dot_glow = np.exp(-(d_rad ** 1.35)) * (265.0 * decay)
        anamorph = np.exp(-np.abs(gy - cy) * 0.75 - np.abs(gx - cx) / max(1.0, dot_r * 0.85)) * (150.0 * decay)
        tot = dot_glow + anamorph
        out[sy0:sy1, sx0:sx1, 0] = tot * 0.82
        out[sy0:sy1, sx0:sx1, 1] = tot * 0.96
        out[sy0:sy1, sx0:sx1, 2] = tot * 1.00
        return np.clip(out, 0.0, 255.0).astype(np.uint8)

    if key == "vortex_collapse":
        if dt >= 0.60:
            return np.zeros((H, W, 3), dtype=np.uint8)

        u = max(0.0, min(1.0, dt / 0.60))
        # 電影級平滑加速曲線（起步柔和不突兀、後段重力加速吸入奇點）
        s5 = u * u * u * (u * (u * 6.0 - 15.0) + 10.0)
        ease = 0.42 * s5 + 0.58 * (u ** 2.35)

        # 高速旋轉時以 0.5x~0.65x 內部解析度雙線性扭曲再雙線性放大：速度提升 4~6 倍，且帶來更絲滑的動態柔焦抗鋸齒！
        if max(W, H) > 1000:
            ws = 0.50
        elif max(W, H) > 520:
            ws = 0.65
        else:
            ws = 1.0
        if ws < 0.99:
            wW = max(120, int(round(W * ws)))
            wH = max(120, int(round(H * ws)))
            src_work = np.asarray(Image.fromarray(frame_rgb).resize((wW, wH), Image.Resampling.BILINEAR))
        else:
            wW, wH = W, H
            src_work = frame_rgb

        r, theta = _get_vortex_polar_grid(wW, wH)
        norm_r = max(1.0, min(wW, wH) * 0.5)
        cx = (wW - 1) * 0.5
        cy = (wH - 1) * 0.5

        # 只計算目前仍可見的包圍矩形區域（後半段大量純黑，再度加速！）
        max_r = math.hypot(wW * 0.5, wH * 0.5) / norm_r
        vis_r = max(0.0, (max_r + 0.14) * (1.0 - ease * 1.03))
        feather = max(0.10, 0.40 * (1.0 - u * 0.50))
        bound_px = int(math.ceil((vis_r + feather + 0.12) * norm_r))
        by0 = max(0, int(cy) - bound_px)
        by1 = min(wH, int(cy) + bound_px + 2)
        bx0 = max(0, int(cx) - bound_px)
        bx1 = min(wW, int(cx) + bound_px + 2)

        out_work = np.zeros((wH, wW, 3), dtype=np.uint8)
        if by1 <= by0 or bx1 <= bx0:
            return np.zeros((H, W, 3), dtype=np.uint8)

        r_sub = r[by0:by1, bx0:bx1]
        th_sub = theta[by0:by1, bx0:bx1]

        # 流體差速漩渦（內圈旋速高於外圈，形成優雅星系螺旋臂）+ 向心縮放 1.0x -> 0.0x
        scale = max(0.022, 1.0 - 0.978 * ease)
        r_src = r_sub / scale
        max_angle = math.radians(560.0) * (0.30 * s5 + 0.70 * (u ** 2.15))
        radial_falloff = 0.28 + 1.38 / (1.0 + 2.15 * (r_sub ** 1.35))
        swirl_ang = max_angle * radial_falloff
        theta_src = th_sub - swirl_ang

        # 4-tap 雙線性內插主取樣（絲滑無鋸齒、無像素跳動）
        fx = cx + r_src * np.cos(theta_src) * norm_r
        fy = cy + r_src * np.sin(theta_src) * norm_r
        warped, valid = _bilinear_sample_rgb(src_work, fx, fy)

        # 細膩 RGB 漩渦微色散（僅在旋轉動能高時微調 R/B 角度 ±2.8%，立體質感瞬間拉滿）
        disp = 0.032 * math.sin(math.pi * u) * max_angle
        if disp > 0.015:
            th_r = theta_src - disp * 0.45
            th_b = theta_src + disp * 0.45
            xr = np.clip(cx + r_src * np.cos(th_r) * norm_r, 0.0, float(wW - 1)).astype(np.int32)
            yr = np.clip(cy + r_src * np.sin(th_r) * norm_r, 0.0, float(wH - 1)).astype(np.int32)
            xb = np.clip(cx + r_src * np.cos(th_b) * norm_r, 0.0, float(wW - 1)).astype(np.int32)
            yb = np.clip(cy + r_src * np.sin(th_b) * norm_r, 0.0, float(wH - 1)).astype(np.int32)
            warped[:, :, 0] = warped[:, :, 0] * 0.62 + src_work[yr, xr, 0].astype(np.float32) * 0.38
            warped[:, :, 2] = warped[:, :, 2] * 0.62 + src_work[yb, xb, 2].astype(np.float32) * 0.38

        # 柔順純黑徑向吞噬遮罩
        vig = np.clip((vis_r - r_sub) / feather, 0.0, 1.0)
        vig = (vig * vig * (3.0 - 2.0 * vig)) * valid
        tail_fade = 1.0 - max(0.0, (u - 0.82) / 0.18) ** 2.2
        sub_out = warped * (vig * tail_fade)[:, :, None]

        # 緊貼漩渦實際收束半徑的吸積能量光環（隨 scale 同步內縮，不飄在黑邊外）
        if 0.18 < u < 0.94:
            rim_env = math.sin(((u - 0.18) / 0.76) * math.pi) ** 1.25
            rim_r = max(0.03, min(vis_r - feather * 0.35, scale * 1.02))
            rim_w = max(0.04, min(feather * 0.28, rim_r * 0.36))
            ring = np.exp(-(((r_sub - rim_r) / rim_w) ** 2.0)) * (0.62 + 0.38 * np.cos(th_sub * 3.0 + u * 16.0))
            mean_col = src_work[::6, ::6].mean(axis=(0, 1)).astype(np.float32)
            rim_rgb = np.clip(mean_col * 0.65 + np.array([110.0, 210.0, 255.0], dtype=np.float32) * 0.65, 90.0, 255.0)
            sub_out += (ring * (0.52 * rim_env))[:, :, None] * rim_rgb[None, None, :]

        # 中心奇點星芒爆發與柔順坍縮消散
        if 0.42 < u < 0.99:
            pulse = math.sin(((u - 0.42) / 0.57) * math.pi) ** 1.15
            core_sharp = 36.0 + 260.0 * ease
            core_glow = np.exp(-(r_sub ** 2) * core_sharp) * (235.0 * pulse)
            rot_th = th_sub - u * 8.5
            spikes = np.exp(-(r_sub ** 1.35) * (9.0 + 38.0 * ease)) * (np.abs(np.cos(rot_th * 2.0)) ** 10.0) * (140.0 * pulse)
            glow_sum = core_glow + spikes
            sub_out[:, :, 0] += glow_sum * 0.88
            sub_out[:, :, 1] += glow_sum * 0.96
            sub_out[:, :, 2] += glow_sum * 1.00

        out_work[by0:by1, bx0:bx1] = np.clip(sub_out, 0.0, 255.0).astype(np.uint8)
        if (wW, wH) != (W, H):
            return np.asarray(Image.fromarray(out_work).resize((W, H), Image.Resampling.BILINEAR))
        return out_work

    return frame_rgb


def get_default_layout_positions(
    W: int,
    H: int,
    cd_off_x: int,
    cd_off_y: int,
    pb_off_x: int,
    pb_off_y: int,
    wave_off_y: int,
    cd_diameter: int = 200,
):
    """依據 16:9 橫式、9:16 直式或 1:1 方形回傳各元件的協調基準座標。"""
    if H > W:
        # 9:16 短影音直式（避開 Shorts / Reels / TikTok 底部標題欄、右側互動按鈕，且兩行雙語膠囊與底部頻譜零碰觸）
        cd_x = (W - cd_diameter) // 2 + cd_off_x
        cd_y = int(H * 0.14) + cd_off_y
        pb_w = 520
        pb_x1 = (W - pb_w) // 2 + pb_off_x
        pb_y = int(H * 0.86) + pb_off_y
        wave_cy = int(H * 0.45) + wave_off_y
        wave_bot_y = int(H * 0.80) + wave_off_y
    elif H == W:
        # 1:1 方形專輯風
        cd_x = (W - cd_diameter) // 2 + cd_off_x
        cd_y = int(H * 0.14) + cd_off_y
        pb_w = 540
        pb_x1 = (W - pb_w) // 2 + pb_off_x
        pb_y = int(H * 0.91) + pb_off_y
        wave_cy = int(H * 0.56) + wave_off_y
        wave_bot_y = int(H * 0.86) + wave_off_y
    else:
        # 16:9 寬螢幕橫式（精準錯開左下進度條、中下字幕與右下黑膠，大唱片 260px 配環形聲浪也不裁切）
        cd_x = W - cd_diameter - 86 + cd_off_x
        cd_y = H - cd_diameter - 94 + cd_off_y
        pb_w = 340
        pb_x1 = 72 + pb_off_x
        pb_y = H - 62 + pb_off_y
        wave_cy = int(H * 0.50) + wave_off_y
        wave_bot_y = H - 135 + wave_off_y
    return cd_x, cd_y, pb_x1, pb_y, pb_w, wave_cy, wave_bot_y


class AudioPreviewPlayer:
    """
    跨套件零依賴即時播音器：
    - 優先使用 sounddevice 直接播放記憶體中的音訊陣列（零延遲、無暫存檔）
    - 若未安裝 sounddevice，自動無縫退回 Windows 內建 winmm.dll MCI 播音
    """
    def __init__(self):
        self.is_playing = False
        self.start_wall_time = 0.0
        self.start_audio_sec = 0.0
        self.duration = 0.0
        self._mci_alias = f"dreamer_{uuid.uuid4().hex[:8]}"
        self._mci_wav_path: Optional[str] = None
        self._mci_loaded_source: Optional[str] = None
        self._sd_data: Optional[np.ndarray] = None
        self._sd_sr: int = 22050

    @property
    def backend_name(self) -> str:
        return "SoundDevice 極速播音" if (HAS_SD is not False) else "Windows 內建 MCI 播音"

    def set_audio_data(self, source_path: str, mono_data: Optional[np.ndarray], sr: int, duration: float):
        self.stop()
        self._sd_data = mono_data
        self._sd_sr = sr
        self.duration = duration
        if source_path != self._mci_loaded_source:
            self._close_mci()
            self._mci_loaded_source = source_path

    def _mci_send(self, cmd: str) -> int:
        if sys.platform != "win32":
            return -1
        return ctypes.windll.winmm.mciSendStringW(cmd, None, 0, None)

    def _ensure_mci_loaded(self) -> bool:
        if not self._mci_loaded_source or not os.path.exists(self._mci_loaded_source):
            return False
        if self._mci_wav_path and os.path.exists(self._mci_wav_path):
            return True

        tmp_wav = os.path.join(tempfile.gettempdir(), f"dreamer_prev_{uuid.uuid4().hex[:8]}.wav")
        ffmpeg_exe = get_ffmpeg_exe()
        creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        try:
            proc = subprocess.run(
                [ffmpeg_exe, "-y", "-nostdin", "-i", self._mci_loaded_source, "-ac", "2", "-ar", "22050", "-acodec", "pcm_s16le", tmp_wav],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                creationflags=creationflags,
                timeout=120,
            )
        except subprocess.TimeoutExpired:
            try:
                if os.path.exists(tmp_wav):
                    os.remove(tmp_wav)
            except OSError:
                pass
            return False
        if proc.returncode != 0 or not os.path.exists(tmp_wav):
            return False

        self._mci_wav_path = tmp_wav
        rc = self._mci_send(f'open "{tmp_wav}" type waveaudio alias {self._mci_alias}')
        self._mci_send(f"set {self._mci_alias} time format milliseconds")
        return rc == 0

    def _close_mci(self):
        if self._mci_wav_path:
            try:
                self._mci_send(f"stop {self._mci_alias}")
                self._mci_send(f"close {self._mci_alias}")
            except Exception:
                pass
            try:
                if os.path.exists(self._mci_wav_path):
                    os.remove(self._mci_wav_path)
            except Exception:
                pass
            self._mci_wav_path = None

    def play(self, start_sec: float = 0.0) -> bool:
        self.stop()
        start_sec = max(0.0, min(start_sec, max(0.0, self.duration - 0.05)))

        _sd = _ensure_sounddevice()
        if _sd is not None and self._sd_data is not None and len(self._sd_data) > 0:
            try:
                idx = int(start_sec * self._sd_sr)
                seg = self._sd_data[idx:].astype(np.float32)
                if len(seg) > 0:
                    _sd.play(seg, self._sd_sr)
                    self.is_playing = True
                    self.start_audio_sec = start_sec
                    self.start_wall_time = time.perf_counter()
                    return True
            except Exception:
                pass

        if sys.platform == "win32" and self._ensure_mci_loaded():
            ms = int(start_sec * 1000)
            rc = self._mci_send(f"play {self._mci_alias} from {ms}")
            if rc == 0:
                self.is_playing = True
                self.start_audio_sec = start_sec
                self.start_wall_time = time.perf_counter()
                return True
        return False

    def stop(self):
        if HAS_SD and sd is not None:
            try:
                sd.stop()
            except Exception:
                pass
        if self._mci_wav_path:
            try:
                self._mci_send(f"stop {self._mci_alias}")
            except Exception:
                pass
        self.is_playing = False

    def current_time(self) -> float:
        if not self.is_playing:
            return self.start_audio_sec
        elapsed = time.perf_counter() - self.start_wall_time
        return min(self.duration, self.start_audio_sec + elapsed)

    def cleanup(self):
        self.stop()
        self._close_mci()
