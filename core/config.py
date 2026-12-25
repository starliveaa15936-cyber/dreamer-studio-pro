# -*- coding: utf-8 -*-
"""
Dreamer Studio Pro — 設定結構、英文內部鍵值（Enum / Key）與向後相容遷移層。

設計原則：
1. 內部儲存與程式邏輯統一使用穩定的英文 key 與整數像素，不再依賴中文字串比對。
2. UI 下拉選單仍顯示親切的繁體中文標籤，由本模組做雙向無縫轉換。
3. 完全向後相容舊版 dreamer_config.json 與使用者匯出的風格預設集（中文值自動無痛遷移）。
4. 拖曳座標以畫布實際像素範圍邊界限制，避免任何元件被拖出畫面外找不到。
"""

from core.credential_guard import public_data
import base64
import ctypes
import json
import os
import sys
import tempfile
from enum import Enum
from typing import Any, Dict, Optional, Tuple

from core.logging_utils import get_logger, get_writable_app_dir

logger = get_logger("config")

CONFIG_SCHEMA_VERSION = 2


class AspectKey(str, Enum):
    LANDSCAPE_16_9 = "16:9"
    PORTRAIT_9_16 = "9:16"
    SQUARE_1_1 = "1:1"


class WaveStyleKey(str, Enum):
    SYMMETRIC_NEON = "symmetric_neon"
    SILK_DUAL = "silk_dual"
    CIRCULAR_CD = "circular_cd"
    BOTTOM_SPECTRUM = "bottom_spectrum"
    CLASSIC_HORIZONTAL = "classic_horizontal"
    MINIMAL_LINE = "minimal_line"


class BgMotionKey(str, Enum):
    BREATHE = "breathe"
    BEAT_PULSE = "beat_pulse"
    CINEMA_PAN = "cinema_pan"
    STARDUST = "stardust"
    STATIC = "static"


class QualityKey(str, Enum):
    HQ = "hq"
    FAST = "fast"


# ==================== 英文 Key <-> 中文顯示標籤對照表 ====================

ASPECT_KEY_TO_LABEL: Dict[str, str] = {
    AspectKey.LANDSCAPE_16_9.value: "16:9 橫式 (1920x1080)",
    AspectKey.PORTRAIT_9_16.value: "9:16 直式 (1080x1920)",
    AspectKey.SQUARE_1_1.value: "1:1 方形 (1080x1080)",
}

WAVE_STYLE_KEY_TO_LABEL: Dict[str, str] = {
    WaveStyleKey.SYMMETRIC_NEON.value: "對稱霓虹光柱",
    WaveStyleKey.SILK_DUAL.value: "絲綢霓虹雙波",
    WaveStyleKey.CIRCULAR_CD.value: "圍繞 CD 環形聲浪",
    WaveStyleKey.BOTTOM_SPECTRUM.value: "底部頻譜柱形圖",
    WaveStyleKey.CLASSIC_HORIZONTAL.value: "經典水平聲浪",
    WaveStyleKey.MINIMAL_LINE.value: "極細紡錘白絲線",
}

COLOR_KEY_TO_LABEL: Dict[str, str] = {
    "pure_white": "純淨亮白",
    "electric_blue": "霓虹電光藍",
    "cyber_blue_pink": "賽博藍粉",
    "dreamy_purple": "夢幻霓紫",
    "aurora_emerald": "翡翠極光綠",
    "solar_gold": "烈陽璀璨金",
    "sakura_pink": "櫻花柔粉",
    "glacier_blue": "冰川銀藍",
}

SUB_EFFECT_KEY_TO_LABEL: Dict[str, str] = {
    "soft_fade": "柔光淡入淡出 (整句)",
    "karaoke_sweep": "卡拉OK 逐字掃光",
    "rolling_preview": "上下句滾動預告",
    "word_pop": "逐字打擊跳出",
    "apple_scroll": "Apple Music 多行滾動",
    "bounce_pop": "💥 彈性跳字 (短影音爆款)",
    "word_highlight": "🔥 逐字高亮跳動 (TikTok爆款)",
    "vertical_poem": "🖋️ 直書詩句 (由右至左)",
    "big_type": "🅰️ 滿版大字",
    "typewriter": "⌨️ 打字機",
}

BILINGUAL_COLOR_KEY_TO_LABEL: Dict[str, str] = {
    "soft_white": "柔白 (預設)",
    "accent": "跟隨主題色",
    "warm_gold": "暖金電影",
    "mint_cyan": "薄荷青光",
}

COLOR_GRADE_KEY_TO_LABEL: Dict[str, str] = {
    "none": "原色 (無調色)",
    "cyber_cool": "🌃 賽博冷藍",
    "warm_film": "🎞️ 暖金膠片",
    "jp_clean": "🌸 日系清透",
    "dark_cinema": "🎬 暗黑電影",
    "airy_bloom": "✨ 日系空氣柔焦 (Halation)",
}

SUB_BACKDROP_KEY_TO_LABEL: Dict[str, str] = {
    "none": "無底框 (純淨柔光)",
    "airy_glow": "✨ 日系無邊柔光 (無黑框)",
    "frosted_pill": "微霧膠囊底框",
    "cinema_bar": "電影漸層底條",
}

BG_MOTION_KEY_TO_LABEL: Dict[str, str] = {
    BgMotionKey.BREATHE.value: "呼吸微縮放 (推薦)",
    BgMotionKey.BEAT_PULSE.value: "節拍低音律動 (重拍微震)",
    BgMotionKey.CINEMA_PAN.value: "電影慢搖鏡頭 (循環運鏡)",
    BgMotionKey.STARDUST.value: "微光星塵漂浮 (呼吸＋光點)",
    BgMotionKey.STATIC.value: "靜止 (無動態)",
}

CD_SIZE_KEY_TO_LABEL: Dict[str, str] = {
    "small": "精巧 (160px)",
    "medium": "標準 (200px)",
    "large": "大唱片 (260px)",
}

QUALITY_KEY_TO_LABEL: Dict[str, str] = {
    QualityKey.HQ.value: "高畫質 (小檔清晰)",
    QualityKey.FAST.value: "極速渲染",
}

FPS_KEY_TO_LABEL: Dict[str, str] = {
    "24": "24fps (輕量)",
    "30": "30fps (推薦)",
    "60": "60fps (超順)",
}

ALIGN_LANG_KEY_TO_LABEL: Dict[str, str] = {
    "auto": "自動偵測",
    "zh": "zh (中文)",
    "en": "en (英文)",
    "ja": "ja (日文)",
    "ko": "ko (韓文)",
}

ENDING_EFFECT_KEY_TO_LABEL: Dict[str, str] = {
    "none": "無 (自然淡出)",
    "crt_off": "📺 CRT 電視關機 (0.45s)",
    "vortex_collapse": "🌀 中心漩渦坍縮 (0.60s)",
}

SHORT_CTA_STYLE_KEY_TO_LABEL: Dict[str, str] = {
    "youtube_red": "🔴 YouTube 經典紅白",
    "neon_glass": "✨ 霓虹毛玻璃",
    "minimal_glow": "🌟 極簡懸浮發光",
}

SHORT_CTA_TIMING_KEY_TO_LABEL: Dict[str, str] = {
    "ending": "僅在結尾提示 (最後 4 秒)",
    "periodic": "週期柔順滑入",
    "always": "全程常駐",
}

PARTICLE_STYLE_KEY_TO_LABEL: Dict[str, str] = {
    "none": "無粒子",
    "snow": "❄️ 飄雪微光",
    "embers": "🔥 熾熱火星 (重拍加速)",
    "petals": "🌸 櫻花飄瓣",
    "bokeh": "✨ 電影光斑 (節拍呼吸)",
}

STORYBOARD_TRANSITION_KEY_TO_LABEL: Dict[str, str] = {
    "crossfade": "柔和淡入淡出",
    "flash_white": "⚡ 閃白卡點切鏡",
    "prism_flash": "🌈 稜鏡色差閃白",
    "zoom_cut": "🔍 動感縮放轉場",
    "slide_pan": "🎞️ 橫移推鏡轉場",
}

_REGISTRIES: Dict[str, Dict[str, str]] = {
    "aspect_ratio": ASPECT_KEY_TO_LABEL,
    "wave_style": WAVE_STYLE_KEY_TO_LABEL,
    "wave_color": COLOR_KEY_TO_LABEL,
    "subtitle_effect": SUB_EFFECT_KEY_TO_LABEL,
    "sub_backdrop": SUB_BACKDROP_KEY_TO_LABEL,
    "short_sub_backdrop": SUB_BACKDROP_KEY_TO_LABEL,
    "bg_motion": BG_MOTION_KEY_TO_LABEL,
    "cd_size_label": CD_SIZE_KEY_TO_LABEL,
    "quality_mode": QUALITY_KEY_TO_LABEL,
    "output_fps": FPS_KEY_TO_LABEL,
    "align_lang": ALIGN_LANG_KEY_TO_LABEL,
    "ending_effect": ENDING_EFFECT_KEY_TO_LABEL,
    "short_cta_style": SHORT_CTA_STYLE_KEY_TO_LABEL,
    "short_cta_timing": SHORT_CTA_TIMING_KEY_TO_LABEL,
    "particle_style": PARTICLE_STYLE_KEY_TO_LABEL,
    "storyboard_transition": STORYBOARD_TRANSITION_KEY_TO_LABEL,
    "bilingual_sub_color": BILINGUAL_COLOR_KEY_TO_LABEL,
    "color_grade": COLOR_GRADE_KEY_TO_LABEL,
}

_REVERSE_REGISTRIES: Dict[str, Dict[str, str]] = {
    cat: {label: key for key, label in mapping.items()}
    for cat, mapping in _REGISTRIES.items()
}


def label_to_key(category: str, value: Any, default_key: str) -> str:
    """將 UI 中文標籤、舊版字串或已是英文的 key 統一轉成標準英文 key。"""
    if value is None:
        return default_key
    s = str(value).strip()
    if not s:
        return default_key

    mapping = _REGISTRIES.get(category, {})
    if s in mapping:
        return s

    rev = _REVERSE_REGISTRIES.get(category, {})
    if s in rev:
        return rev[s]

    # 針對舊設定值或部分字串做容錯對應
    if category == "output_fps":
        num = s.lower().replace("fps", "").split()[0].strip()
        if num in mapping:
            return num
    elif category == "quality_mode":
        return QualityKey.HQ.value if ("高畫質" in s or s.lower() == "hq") else QualityKey.FAST.value
    elif category == "bg_motion":
        if "靜止" in s or s.lower() == "static":
            return BgMotionKey.STATIC.value
        if "節拍" in s:
            return BgMotionKey.BEAT_PULSE.value
        if "慢搖" in s:
            return BgMotionKey.CINEMA_PAN.value
        if "星塵" in s:
            return BgMotionKey.STARDUST.value
        if "呼吸" in s:
            return BgMotionKey.BREATHE.value
    elif category == "align_lang":
        code = s.split()[0].strip().lower()
        if code in mapping:
            return code
        if "自動" in s:
            return "auto"
    elif category == "aspect_ratio":
        if "9:16" in s:
            return AspectKey.PORTRAIT_9_16.value
        if "1:1" in s:
            return AspectKey.SQUARE_1_1.value
        if "16:9" in s:
            return AspectKey.LANDSCAPE_16_9.value
    elif category == "ending_effect":
        sl = s.lower()
        if "crt" in sl or "電視" in s or "關機" in s:
            return "crt_off"
        if "vortex" in sl or "漩渦" in s or "坍縮" in s:
            return "vortex_collapse"
        return "none"
    elif category == "short_cta_style":
        sl = s.lower()
        if "neon" in sl or "毛玻璃" in s or "霓虹" in s:
            return "neon_glass"
        if "minimal" in sl or "極簡" in s or "懸浮" in s:
            return "minimal_glow"
        return "youtube_red"
    elif category == "short_cta_timing":
        sl = s.lower()
        if "always" in sl or "常駐" in s or "全程" in s:
            return "always"
        if "periodic" in sl or "週期" in s or "滑入" in s:
            return "periodic"
        return "ending"

    return default_key


def key_to_label(category: str, value: Any, default_label: str) -> str:
    """將英文 key 或舊版中文標籤統一還原成目前 UI 顯示標籤。"""
    if value is None:
        return default_label
    s = str(value).strip()
    if not s:
        return default_label
    mapping = _REGISTRIES.get(category, {})
    if s in mapping:
        return mapping[s]
    rev = _REVERSE_REGISTRIES.get(category, {})
    if s in rev:
        return s
    k = label_to_key(category, s, "")
    if k and k in mapping:
        return mapping[k]
    return default_label


def is_bg_motion_static(value: Any) -> bool:
    """以標準英文 key 判斷背景是否為靜止模式（相容英文 key 與中文標籤）。"""
    return label_to_key("bg_motion", value, BgMotionKey.BREATHE.value) == BgMotionKey.STATIC.value


def normalize_bg_motion_key(value: Any) -> str:
    return label_to_key("bg_motion", value, BgMotionKey.BREATHE.value)


def normalize_wave_style_key(value: Any) -> str:
    return label_to_key("wave_style", value, WaveStyleKey.SYMMETRIC_NEON.value)


def normalize_subtitle_effect_key(value: Any) -> str:
    return label_to_key("subtitle_effect", value, "soft_fade")


def normalize_sub_backdrop_key(value: Any) -> str:
    return label_to_key("sub_backdrop", value, "none")


def normalize_aspect_key(value: Any) -> str:
    return label_to_key("aspect_ratio", value, AspectKey.LANDSCAPE_16_9.value)


def normalize_color_key(value: Any) -> str:
    return label_to_key("wave_color", value, "pure_white")


def normalize_ending_effect_key(value: Any) -> str:
    return label_to_key("ending_effect", value, "none")


def normalize_short_cta_style_key(value: Any) -> str:
    return label_to_key("short_cta_style", value, "youtube_red")


def normalize_short_cta_timing_key(value: Any) -> str:
    return label_to_key("short_cta_timing", value, "ending")


def normalize_particle_style_key(value: Any) -> str:
    return label_to_key("particle_style", value, "none")


def normalize_storyboard_transition_key(value: Any) -> str:
    return label_to_key("storyboard_transition", value, "crossfade")


def normalize_bilingual_color_key(value: Any) -> str:
    return label_to_key("bilingual_sub_color", value, "soft_white")


def normalize_color_grade_key(value: Any) -> str:
    return label_to_key("color_grade", value, "none")


def is_high_quality_mode(value: Any) -> bool:
    """以標準英文 key 判斷是否為高畫質模式（相容英文 key 與中文標籤）。"""
    return label_to_key("quality_mode", value, QualityKey.HQ.value) == QualityKey.HQ.value


def parse_fps_value(value: Any, default: int = 30) -> int:
    """將 FPS 設定（如 30 / '30' / '30fps (推薦)'）轉為整數影格率。"""
    if isinstance(value, (int, float)):
        v = int(value)
        return v if v in (24, 30, 60) else default
    k = label_to_key("output_fps", value, str(default))
    try:
        return int(k)
    except Exception:
        return default


def parse_offset_px(val: Any) -> int:
    """解析整數像素偏移或舊版字串（如 '+84px'、'-1617px'、'0 (預設)'）。"""
    if isinstance(val, (int, float)):
        return int(round(val))
    try:
        cleaned = str(val).replace("px", "").replace("+", "").split()[0].strip()
        return int(round(float(cleaned)))
    except Exception:
        return 0


def format_offset_px(val: int) -> str:
    v = int(val)
    if v == 0:
        return "0 (預設)"
    return f"+{v}px" if v > 0 else f"{v}px"


def parse_font_size_int(val: Any, default: int = 50) -> int:
    if isinstance(val, (int, float)):
        return max(16, min(140, int(val)))
    try:
        return max(16, min(140, int(str(val).split()[0])))
    except Exception:
        return default


FONT_SIZES = ("34 (小)", "42 (適中)", "50 (標準)", "56 (大)", "68 (特大)")  # The choices for the wide video.


def match_font_size_label(size_int: int, available_labels) -> str:
    prefix = f"{int(size_int)} "
    for lbl in available_labels:
        if lbl.startswith(prefix) or lbl.strip() == str(int(size_int)):
            return lbl
    return str(int(size_int))


def clamp_element_offset(
    target: str,
    W: int,
    H: int,
    ox: int,
    oy: int,
    cd_diameter: int = 200,
) -> Tuple[int, int]:
    """
    依實際畫布解析度 (W, H) 限制拖曳偏移量，確保元件永遠保留在可視畫布內
    （例如 CD 可自由放到左上角或右上角，但絕不會被拖到畫布外消失）。
    """
    from mv_renderer import get_default_layout_positions

    base_cd_x, base_cd_y, base_pb_x1, base_pb_y, pb_w, base_wave_cy, _ = get_default_layout_positions(
        W, H, 0, 0, 0, 0, 0, cd_diameter=cd_diameter
    )
    margin = 12

    if target == "cd":
        min_x = margin - base_cd_x
        max_x = (W - cd_diameter - margin) - base_cd_x
        min_y = margin - base_cd_y
        max_y = (H - cd_diameter - margin) - base_cd_y
        return max(min_x, min(max_x, int(ox))), max(min_y, min(max_y, int(oy)))

    if target == "pb":
        min_x = margin - base_pb_x1
        max_x = (W - pb_w - margin) - base_pb_x1
        min_y = 40 - base_pb_y
        max_y = (H - 36) - base_pb_y
        return max(min_x, min(max_x, int(ox))), max(min_y, min(max_y, int(oy)))

    if target == "sub":
        max_x = int(W * 0.42)
        min_y = -int(H * 0.72)
        max_y = int(H * 0.22)
        return max(-max_x, min(max_x, int(ox))), max(min_y, min(max_y, int(oy)))

    if target == "wave":
        min_y = int(H * 0.08) - base_wave_cy
        max_y = int(H * 0.92) - base_wave_cy
        return 0, max(min_y, min(max_y, int(oy)))

    if target in ("cta", "cta_like"):
        # 9:16 YT 手機版右側按讚引導基準位置：原生按讚鈕左方 x≈808、y≈0.52*H
        base_cx = W - 272
        base_cy = int(H * 0.52)
        min_x = 110 - base_cx
        max_x = (W - 110) - base_cx
        min_y = int(H * 0.12) - base_cy
        max_y = int(H * 0.86) - base_cy
        return max(min_x, min(max_x, int(ox))), max(min_y, min(max_y, int(oy)))

    if target == "cta_sub":
        # 9:16 YT 手機版左下訂閱引導基準位置：原生訂閱鈕正上方 x≈0.35*W、y≈0.755*H
        base_cx = int(W * 0.35)
        base_cy = int(H * 0.755)
        min_x = 120 - base_cx
        max_x = (W - 120) - base_cx
        min_y = int(H * 0.14) - base_cy
        max_y = int(H * 0.88) - base_cy
        return max(min_x, min(max_x, int(ox))), max(min_y, min(max_y, int(oy)))

    if target == "intro_card":
        base_cy = int(H * (0.28 if H > W else 0.30))
        max_x = int(W * 0.40)
        min_y = int(H * 0.08) - base_cy
        max_y = int(H * 0.84) - base_cy
        return max(-max_x, min(max_x, int(ox))), max(min_y, min(max_y, int(oy)))

    return int(ox), int(oy)


def normalize_config_for_save(ui_dict: Dict[str, Any]) -> Dict[str, Any]:
    """將 UI 設定字典轉換為乾淨的 v2 英文 key + 整數偏移格式以便持久化。"""
    out = dict(ui_dict)
    out["schema_version"] = CONFIG_SCHEMA_VERSION
    defaults = {
        "aspect_ratio": AspectKey.LANDSCAPE_16_9.value,
        "wave_style": WaveStyleKey.SYMMETRIC_NEON.value,
        "wave_color": "cyber_blue_pink",
        "subtitle_effect": "karaoke_sweep",
        "sub_backdrop": "none",
        "short_sub_backdrop": "frosted_pill",
        "bg_motion": BgMotionKey.BREATHE.value,
        "cd_size_label": "medium",
        "quality_mode": QualityKey.HQ.value,
        "output_fps": "30",
        "align_lang": "auto",
        "ending_effect": "none",
        "short_cta_style": "youtube_red",
        "short_cta_timing": "ending",
        "particle_style": "none",
        "storyboard_transition": "crossfade",
    }
    for field, dkey in defaults.items():
        if field in ui_dict:
            out[field] = label_to_key(field, ui_dict[field], dkey)

    if "align_model" in ui_dict:
        out["align_model"] = str(ui_dict["align_model"]).split()[0].strip() or "medium"
    if "font_size" in ui_dict:
        out["font_size"] = parse_font_size_int(ui_dict["font_size"], 50)
    if "short_font_size" in ui_dict:
        out["short_font_size"] = parse_font_size_int(ui_dict["short_font_size"], 56)

    for k in ("cd_offset_x", "cd_offset_y", "wave_offset_y", "pb_offset_x", "pb_offset_y", "sub_offset_x", "sub_offset_y"):
        if k in ui_dict:
            out[k] = parse_offset_px(ui_dict[k])

    # 安全防呆：絕不把明文 API Key 寫進專案目錄的 dreamer_config.json（避免 OneDrive / 雲端硬碟同步外洩）
    out.pop("gemini_api_key", None)

    return out


def migrate_config_for_ui(raw_dict: Dict[str, Any]) -> Dict[str, Any]:
    """
    將 v1（中文標籤）或 v2（英文 key）設定檔統一轉為 UI 元件可直接套用的格式，
    確保所有舊版 dreamer_config.json 與風格預設集 100% 無痛載入。
    """
    if not isinstance(raw_dict, dict):
        return {}
    out = dict(raw_dict)
    default_labels = {
        "aspect_ratio": "16:9 橫式 (1920x1080)",
        "wave_style": "對稱霓虹光柱",
        "wave_color": "賽博藍粉",
        "subtitle_effect": "卡拉OK 逐字掃光",
        "sub_backdrop": "無底框 (純淨柔光)",
        "short_sub_backdrop": "微霧膠囊底框",
        "bg_motion": "呼吸微縮放 (推薦)",
        "cd_size_label": "標準 (200px)",
        "quality_mode": "高畫質 (小檔清晰)",
        "output_fps": "30fps (推薦)",
        "align_lang": "自動偵測",
        "ending_effect": "無 (自然淡出)",
        "short_cta_style": "🔴 YouTube 經典紅白",
        "short_cta_timing": "僅在結尾提示 (最後 4 秒)",
        "particle_style": "無粒子",
        "storyboard_transition": "柔和淡入淡出",
    }
    for field, dlabel in default_labels.items():
        if field in raw_dict:
            out[field] = key_to_label(field, raw_dict[field], dlabel)

    for k in ("cd_offset_x", "cd_offset_y", "wave_offset_y", "pb_offset_x", "pb_offset_y", "sub_offset_x", "sub_offset_y"):
        if k in raw_dict:
            out[k] = format_offset_px(parse_offset_px(raw_dict[k]))

    return out


def get_default_desktop_dir() -> str:
    """
    取得系統真實桌面資料夾（完整支援 Windows OneDrive 重新導向桌面，如 OneDrive\\桌面）。
    若桌面不存在則自動退回使用者家目錄，確保回傳的資料夾一定存在且可寫入。
    """
    if sys.platform == "win32":
        try:
            buf = ctypes.create_unicode_buffer(260)
            # CSIDL_DESKTOPDIRECTORY = 0x0010
            if ctypes.windll.shell32.SHGetFolderPathW(0, 0x0010, 0, 0, buf) == 0:
                win_desktop = (buf.value or "").strip()
                if win_desktop and os.path.isdir(win_desktop):
                    return win_desktop
        except Exception:
            logger.warning("查詢 Windows 真實桌面路徑失敗，改用候選目錄偵測", exc_info=True)

    home = os.path.expanduser("~")
    candidates = [
        os.path.join(home, "OneDrive", "桌面"),
        os.path.join(home, "OneDrive", "Desktop"),
        os.path.join(home, "Desktop"),
        os.path.join(home, "桌面"),
    ]
    for cand in candidates:
        if os.path.isdir(cand):
            return cand
    return home


def _is_protected_system_dir(path: str) -> bool:
    """防止輸出目錄意外指向系統關鍵目錄（如 C:\\Windows、Program Files 等）。"""
    try:
        norm = os.path.normcase(os.path.abspath(os.path.normpath(path)))
    except Exception:
        return False
    if os.name == "nt":
        sys_roots = []
        for env_k in ("WINDIR", "SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramData"):
            val = os.environ.get(env_k, "").strip()
            if val:
                sys_roots.append(os.path.normcase(os.path.abspath(os.path.normpath(val))))
        for root in sys_roots:
            if norm == root or norm.startswith(root + os.sep):
                return True
    else:
        for root in ("/etc", "/usr", "/bin", "/sbin", "/boot", "/sys", "/proc", "/System"):
            if norm == root or norm.startswith(root + "/"):
                return True
    return False


def resolve_valid_output_dir(path: str, create_if_missing: bool = False) -> str:
    """
    確保輸出資料夾有效：
    - 若 path 指向作業系統關鍵目錄，自動攔截並退回系統真實桌面（安全防呆）；
    - 若 path 已存在，直接沿用；
    - 若 path 是不存在的舊版預設 ~/Desktop（例如 Windows 開啟 OneDrive 桌面備份），
      自動修正為真實系統桌面，避免把影片存進不存在或使用者找不到的資料夾；
    - 其他自訂路徑若 create_if_missing=True 則自動建立，建立失敗時退回系統真實桌面。
    """
    raw = (path or "").strip()
    if not raw:
        return get_default_desktop_dir()
    if _is_protected_system_dir(raw):
        logger.warning("輸出目錄指向系統關鍵路徑（%s），基於安全保護自動改用系統桌面", raw)
        return get_default_desktop_dir()
    if os.path.isdir(raw):
        return raw

    legacy_desktop = os.path.normcase(os.path.normpath(os.path.join(os.path.expanduser("~"), "Desktop")))
    if os.path.normcase(os.path.normpath(raw)) == legacy_desktop:
        return get_default_desktop_dir()

    if create_if_missing:
        try:
            os.makedirs(raw, exist_ok=True)
            if os.path.isdir(raw):
                return raw
        except Exception:
            logger.warning("無法建立指定輸出資料夾 %s，自動改用系統桌面", raw, exc_info=True)

    return get_default_desktop_dir()


def get_local_secrets_path() -> str:
    """
    回傳本機機密設定檔路徑（強制位於 OneDrive / 專案資料夾之外，如 %LOCALAPPDATA%\\DreamerStudioPro\\secrets.json）。
    若測試環境設定 DREAMER_CONFIG_DIR，則隔離至該暫存目錄。
    """
    env_dir = os.environ.get("DREAMER_CONFIG_DIR", "").strip()
    if env_dir:
        os.makedirs(env_dir, exist_ok=True)
        return os.path.join(env_dir, "dreamer_secrets.json")
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        sec_dir = os.path.join(base, "DreamerStudioPro")
    else:
        sec_dir = os.path.join(os.path.expanduser("~"), ".config", "DreamerStudioPro")
    os.makedirs(sec_dir, exist_ok=True)
    return os.path.join(sec_dir, "secrets.json")


class _DPAPI_DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _protect_secret_str(plaintext: str) -> str:
    """在 Windows 以目前使用者的 DPAPI (CryptProtectData) 加密字串；無法加密時拒絕寫入。"""
    text = (plaintext or "").strip()
    if not text:
        return ""
    raw = text.encode("utf-8")
    if sys.platform == "win32":
        try:
            crypt32 = ctypes.windll.crypt32
            kernel32 = ctypes.windll.kernel32
            kernel32.LocalFree.argtypes = [ctypes.c_void_p]
            buf = ctypes.create_string_buffer(raw, len(raw))
            in_blob = _DPAPI_DATA_BLOB(len(raw), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
            out_blob = _DPAPI_DATA_BLOB()
            # CRYPTPROTECT_UI_FORBIDDEN = 0x01
            if crypt32.CryptProtectData(ctypes.byref(in_blob), None, None, None, None, 0x01, ctypes.byref(out_blob)):
                try:
                    enc = ctypes.string_at(out_blob.pbData, out_blob.cbData)
                finally:
                    kernel32.LocalFree(ctypes.cast(out_blob.pbData, ctypes.c_void_p))
                return "dpapi:" + base64.b64encode(enc).decode("ascii")
        except Exception:
            logger.warning("DPAPI 加密失敗，取消儲存", exc_info=True)
    return ""


def _unprotect_secret_str(encoded: str) -> str:
    """還原由 _protect_secret_str 加密的字串。"""
    val = (encoded or "").strip()
    if not val:
        return ""
    if val.startswith("dpapi:") and sys.platform == "win32":
        try:
            raw = base64.b64decode(val[6:].encode("ascii"))
            crypt32 = ctypes.windll.crypt32
            kernel32 = ctypes.windll.kernel32
            kernel32.LocalFree.argtypes = [ctypes.c_void_p]
            buf = ctypes.create_string_buffer(raw, len(raw))
            in_blob = _DPAPI_DATA_BLOB(len(raw), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
            out_blob = _DPAPI_DATA_BLOB()
            if crypt32.CryptUnprotectData(ctypes.byref(in_blob), None, None, None, None, 0x01, ctypes.byref(out_blob)):
                try:
                    dec = ctypes.string_at(out_blob.pbData, out_blob.cbData)
                finally:
                    kernel32.LocalFree(ctypes.cast(out_blob.pbData, ctypes.c_void_p))
                return dec.decode("utf-8", errors="ignore").strip()
        except Exception:
            logger.warning("DPAPI 解密失敗（可能跨帳號或憑證損毀）", exc_info=True)
            return ""
    if val.startswith("b64:"):
        try:
            return base64.b64decode(val[4:].encode("ascii")).decode("utf-8", errors="ignore").strip()
        except Exception:
            return ""
    return val


def save_gemini_api_key_secret(api_key: str) -> bool:
    """將 Gemini API Key 加密儲存在 OneDrive 之外的本機專屬機密檔（%LOCALAPPDATA%\\DreamerStudioPro\\secrets.json）。"""
    path = get_local_secrets_path()
    data = load_json_safe(path) or {}
    clean = (api_key or "").strip()
    if clean:
        encrypted = _protect_secret_str(clean)
        if not encrypted.startswith("dpapi:"):
            return False
        data["gemini_api_key_enc"] = encrypted
    else:
        data.pop("gemini_api_key_enc", None)
    data.pop("gemini_api_key", None)
    ok = save_json_atomic(path, data, compact=False, _private=True)
    if ok and sys.platform != "win32":
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    return ok


def load_gemini_api_key_secret(*, encrypted_only=False) -> str:
    """從本機加密機密檔讀取 Gemini API Key。"""
    path = get_local_secrets_path()
    data = load_json_safe(path)
    if not data:
        return ""
    enc = str(data.get("gemini_api_key_enc") or "").strip()
    if encrypted_only and not enc.startswith("dpapi:"):
        return ""
    if enc:
        return _unprotect_secret_str(enc)
    return str(data.get("gemini_api_key") or "").strip()


def get_config_paths(base_dir: Optional[str] = None) -> Tuple[str, str]:
    """回傳可寫入的 (config_path, session_path)。若設定 DREAMER_CONFIG_DIR 則強制隔離至指定目錄。"""
    env_dir = os.environ.get("DREAMER_CONFIG_DIR", "").strip()
    if env_dir:
        os.makedirs(env_dir, exist_ok=True)
        return os.path.join(env_dir, "dreamer_config.json"), os.path.join(env_dir, "dreamer_session.json")
    d = get_writable_app_dir(base_dir)
    return os.path.join(d, "dreamer_config.json"), os.path.join(d, "dreamer_session.json")


def load_json_safe(path: str) -> Optional[Dict[str, Any]]:
    if not path or not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except Exception:
        logger.exception("讀取 JSON 失敗：%s", path)
        return None


def save_json_atomic(path: str, data: Dict[str, Any], compact: bool = False, *, _private=False) -> bool:
    """以暫存檔原子取代方式寫入 JSON，防止當機造成設定檔損毀；compact=True 可大幅縮小 session 體積。"""
    try:
        parent = os.path.dirname(os.path.abspath(path))
        os.makedirs(parent, exist_ok=True)
        if not _private:
            data = public_data(data)
        fd, tmp_path = tempfile.mkstemp(prefix=".dreamer_tmp_", suffix=".json", dir=parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                if compact:
                    json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
                else:
                    json.dump(data, f, ensure_ascii=False, indent=2)
            os.replace(tmp_path, path)
            return True
        except Exception:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
            raise
    except Exception:
        logger.exception("寫入 JSON 失敗：%s", path)
        return False
