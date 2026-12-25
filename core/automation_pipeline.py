# -*- coding: utf-8 -*-
"""
Dreamer Studio Pro — 純本機無頭自動化產線核心模組（零 PyQt6 依賴，100% 離線免費，不自動上傳 YouTube）。

負責串接：
  1. GUI 風格預設集 (.json) / 專案檔 (.dsp.json) -> 渲染引擎 style_cfg / 9:16 short_cfg 正規化
  2. 背景圖片／影片首幀自動取色配對主題 (suggest_theme_from_image)
  3. 渲染前自動品管閘門 (Auto-QC Gate) 與未過關歌曲自動分流匯出 .dsp.json 待審專案
  4. 單曲與長片合輯之「待人工審核 YouTube 上架文案包」(.txt + .json) 本機寫出
  5. 資料夾級批次斷點續跑帳本 (batch_manifest.json) 與多曲長合輯無頭組裝
"""

from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
from typing import Callable, Dict, List, Optional, Sequence, Set, Tuple

from PIL import Image

from core import clip_track
from core.color_matcher import suggest_theme_from_image
from core.compilation import (
    build_compilation_chapters,
    format_chapter_timestamp,
    format_compilation_chapters_text,
    probe_compilation_clip,
    render_compilation_video,
)
from core.config import (
    label_to_key,
    load_json_safe,
    normalize_aspect_key,
    normalize_bg_motion_key,
    normalize_bilingual_color_key,
    normalize_color_grade_key,
    normalize_color_key,
    normalize_config_for_save,
    normalize_ending_effect_key,
    normalize_particle_style_key,
    normalize_short_cta_style_key,
    normalize_short_cta_timing_key,
    normalize_storyboard_transition_key,
    normalize_sub_backdrop_key,
    normalize_subtitle_effect_key,
    normalize_wave_style_key,
    parse_font_size_int,
    parse_fps_value,
    parse_offset_px,
    save_json_atomic,
)
from core.logging_utils import get_logger
from core.lyric_match import arrange, line_keys, match, name_keys, natural
from core.lyric_match import key as lyric_key
from core.lyrics_ops import clean_filename, format_mmss_short, strip_climax_marker
from core.preflight import run_export_preflight
from core.projects import ProjectLibrary
from core.safe_output import PART_MARK, REJECTED_MARK
from core.section_shots import spread
from core.shot_effects import loop_key
from core.thumbnail import generate_youtube_thumbnail
from core.youtube_kit import build_offline_youtube_kit, generate_youtube_kit_with_ollama

logger = get_logger("automation_pipeline")

_CD_DIAMETER_BY_KEY = {
    "small": 160,
    "medium": 200,
    "large": 260,
}

_SHORT_FILENAME_RE = re.compile(r"(_shorts?(?:_\d+)?|_canvas)$", re.IGNORECASE)


class PresetError(ValueError):
    """指定的風格模板不能用。"""


# 工作室的模板一定帶有這些設定；只要有任何一項就視為模板
_PRESET_KEYS = {
    "aspect_ratio", "aspect", "wave_style", "wave_color", "subtitle_effect", "sub_effect", "font_size", "bg_motion",
    "bg_dim", "particle_style", "output_fps", "fps", "quality_mode", "enable_wave", "enable_subtitles", "enable_cd",
    "use_remotion_renderer", "remotion_template", "wave_offset_y", "sub_offset_y",
}


def unwrap_preset_settings(raw_doc: Optional[Dict]) -> Dict:
    """從 GUI 匯出的 preset JSON 或 .dsp.json 取出 settings 字典，並嚴格剔除任何私密金鑰。"""
    if not isinstance(raw_doc, dict) or not raw_doc:
        return {}
    inner = raw_doc.get("settings")
    cfg = dict(inner) if isinstance(inner, dict) else dict(raw_doc)
    cfg.pop("gemini_api_key", None)
    return cfg


def _parse_cd_diameter(raw_val: object, default_px: int = 200) -> int:
    if isinstance(raw_val, (int, float)) and int(raw_val) > 0:
        return int(raw_val)
    s = str(raw_val or "").strip()
    if not s:
        return default_px
    norm_k = label_to_key("cd_size_label", s, "").lower()
    if norm_k in _CD_DIAMETER_BY_KEY:
        return _CD_DIAMETER_BY_KEY[norm_k]
    if "260" in s or "大" in s or s.lower() == "large":
        return 260
    if "160" in s or "小" in s or s.lower() == "small":
        return 160
    if "200" in s or "中" in s or s.lower() == "medium":
        return 200
    m = re.search(r"(\d{2,3})", s)
    if m:
        return int(m.group(1))
    return default_px


def _pick_offset_int(proj_cfg: Dict, primary_key: str, fallback_key: str = "") -> Optional[int]:
    raw_v = None
    if primary_key in proj_cfg:
        raw_v = proj_cfg[primary_key]
    elif fallback_key and fallback_key in proj_cfg:
        raw_v = proj_cfg[fallback_key]
    if raw_v is None:
        return None
    if isinstance(raw_v, (int, float)):
        return int(round(raw_v))
    return parse_offset_px(str(raw_v))


def style_cfg_from_preset_dict(raw_doc: Optional[Dict], fallback_cfg: Dict) -> Dict:
    """
    將 GUI 儲存的風格預設集 (dreamer_preset.json) 或專案檔 (.dsp.json) 正規化為渲染引擎專用 style_cfg。
    """
    cfg = dict(fallback_cfg or {})
    cfg.pop("gemini_api_key", None)
    proj_cfg = unwrap_preset_settings(raw_doc)
    if not proj_cfg:
        return cfg

    if "aspect_ratio" in proj_cfg:
        cfg["aspect_ratio"] = normalize_aspect_key(proj_cfg["aspect_ratio"])
    if "wave_style" in proj_cfg:
        cfg["wave_style"] = normalize_wave_style_key(proj_cfg["wave_style"])
    if "wave_color" in proj_cfg:
        cfg["wave_color"] = normalize_color_key(proj_cfg["wave_color"])
    if "font_size" in proj_cfg:
        cfg["font_size"] = parse_font_size_int(proj_cfg["font_size"], int(cfg.get("font_size", 56)))
    if "custom_font_path" in proj_cfg or "custom_font" in proj_cfg:
        raw_font = proj_cfg.get("custom_font_path") if "custom_font_path" in proj_cfg else proj_cfg.get("custom_font")
        cfg["custom_font"] = str(raw_font or "").strip()
    if "subtitle_effect" in proj_cfg:
        cfg["subtitle_effect"] = normalize_subtitle_effect_key(proj_cfg["subtitle_effect"])
    if "sub_backdrop" in proj_cfg:
        cfg["sub_backdrop"] = normalize_sub_backdrop_key(proj_cfg["sub_backdrop"])
    if "cd_size_label" in proj_cfg or "cd_diameter" in proj_cfg:
        raw_cd = proj_cfg.get("cd_size_label") if "cd_size_label" in proj_cfg else proj_cfg.get("cd_diameter")
        cfg["cd_diameter"] = _parse_cd_diameter(raw_cd, int(cfg.get("cd_diameter", 200)))
    if "bg_motion" in proj_cfg:
        cfg["bg_motion"] = normalize_bg_motion_key(proj_cfg["bg_motion"])
    if "video_loop_mode" in proj_cfg:
        cfg["video_loop_mode"] = loop_key(proj_cfg["video_loop_mode"])
    if "particle_style" in proj_cfg:
        cfg["particle_style"] = normalize_particle_style_key(proj_cfg["particle_style"])
    if "storyboard_transition" in proj_cfg:
        cfg["storyboard_transition"] = normalize_storyboard_transition_key(proj_cfg["storyboard_transition"])
    if "ending_effect" in proj_cfg:
        cfg["ending_effect"] = normalize_ending_effect_key(proj_cfg["ending_effect"])
    if "short_cta_style" in proj_cfg:
        cfg["short_cta_style"] = normalize_short_cta_style_key(proj_cfg["short_cta_style"])
    if "short_cta_timing" in proj_cfg:
        cfg["short_cta_timing"] = normalize_short_cta_timing_key(proj_cfg["short_cta_timing"])
    if "output_fps" in proj_cfg or "fps" in proj_cfg:
        raw_fps = proj_cfg.get("output_fps") if "output_fps" in proj_cfg else proj_cfg.get("fps")
        cfg["fps"] = parse_fps_value(raw_fps, int(cfg.get("fps", 30)))
    if "quality_mode" in proj_cfg:
        cfg["quality_mode"] = label_to_key("quality_mode", proj_cfg["quality_mode"], str(cfg.get("quality_mode", "hq")))
    if "bilingual_sub_color" in proj_cfg:
        cfg["bilingual_sub_color"] = normalize_bilingual_color_key(proj_cfg["bilingual_sub_color"])
    if "color_grade" in proj_cfg:
        cfg["color_grade"] = normalize_color_grade_key(proj_cfg["color_grade"])

    if "wave_width_pct" in proj_cfg:
        try:
            cfg["wave_width_pct"] = max(40, min(100, int(proj_cfg["wave_width_pct"])))
        except (TypeError, ValueError):
            pass

    for bool_k in (
        "enable_glow",
        "enable_section_styles",
        "enable_gpu",
        "enable_loudnorm",
        "enable_watermark",
        "enable_cd",
        "enable_wave",
        "enable_pb",
        "enable_subtitles",
        "enable_vignette",
        "enable_scrim",
        "enable_letterbox",
        "enable_intro_card",
        "enable_poster_overlay",
        "use_serif_font",
        "use_remotion_renderer",
        "enable_kinetic_chorus",
        "enable_ending_sfx",
        "enable_end_black_tail",
        "enable_beat_chroma",
    ):
        if bool_k in proj_cfg:
            cfg[bool_k] = bool(proj_cfg[bool_k])

    if "short_enable_cta" in proj_cfg or "enable_short_cta" in proj_cfg:
        cfg["enable_short_cta"] = bool(
            proj_cfg["short_enable_cta"] if "short_enable_cta" in proj_cfg else proj_cfg["enable_short_cta"]
        )

    for str_k in (
        "watermark_path",
        "ending_sfx_path",
        "intro_video_path",
        "outro_video_path",
        "poster_brand_left",
        "poster_brand_right",
        "brand_right_logo_path",
        "poster_subtitle",
        "remotion_template",
        "remotion_font",
    ):
        if str_k in proj_cfg:
            cfg[str_k] = str(proj_cfg.get(str_k) or "").strip()

    if "audio_mix" in proj_cfg and isinstance(proj_cfg.get("audio_mix"), dict):
        cfg["audio_mix"] = dict(proj_cfg["audio_mix"])

    for cfg_k, prim_k, fb_k in (
        ("bg_dim", "bg_dim", ""),
        ("bg_blur", "bg_blur", ""),
        ("watermark_size_pct", "watermark_size_pct", ""),
        ("watermark_opacity", "watermark_opacity", ""),
        ("watermark_offset_x", "watermark_offset_x_val", "watermark_offset_x"),
        ("watermark_offset_y", "watermark_offset_y_val", "watermark_offset_y"),
        ("cd_offset_x", "cd_offset_x", ""),
        ("cd_offset_y", "cd_offset_y", ""),
        ("wave_offset_y", "wave_offset_y", ""),
        ("pb_offset_x", "pb_offset_x", ""),
        ("pb_offset_y", "pb_offset_y", ""),
        ("sub_offset_x", "sub_offset_x", ""),
        ("sub_offset_y", "sub_offset_y", ""),
        ("short_cta_offset_x", "short_cta_offset_x_val", "short_cta_offset_x"),
        ("short_cta_offset_y", "short_cta_offset_y_val", "short_cta_offset_y"),
        ("short_cta_sub_offset_x", "short_cta_sub_offset_x_val", "short_cta_sub_offset_x"),
        ("short_cta_sub_offset_y", "short_cta_sub_offset_y_val", "short_cta_sub_offset_y"),
        ("intro_card_offset_x", "intro_card_offset_x_val", "intro_card_offset_x"),
        ("intro_card_offset_y", "intro_card_offset_y_val", "intro_card_offset_y"),
    ):
        val = _pick_offset_int(proj_cfg, prim_k, fb_k)
        if val is not None:
            cfg[cfg_k] = val

    cfg.pop("gemini_api_key", None)
    return cfg


def short_style_cfg_from_preset_dict(base_cfg: Dict, raw_doc: Optional[Dict] = None) -> Dict:
    """依主片 style_cfg 與選配 GUI preset 建立 9:16 短片獨立渲染 style_cfg。"""
    sc = dict(base_cfg or {})
    proj_cfg = unwrap_preset_settings(raw_doc)
    sc["aspect_ratio"] = "9:16"
    sc["enable_subtitles"] = True
    sc["font_size"] = min(int(sc.get("font_size", 52)), 48)
    sc["intro_video_path"] = ""
    sc["outro_video_path"] = ""

    if not proj_cfg:
        return sc

    if "short_font_size" in proj_cfg:
        sc["font_size"] = parse_font_size_int(proj_cfg["short_font_size"], sc["font_size"])
    if "short_sub_backdrop" in proj_cfg:
        sc["sub_backdrop"] = normalize_sub_backdrop_key(proj_cfg["short_sub_backdrop"])
    if "short_wave_style" in proj_cfg:
        sws = str(proj_cfg.get("short_wave_style") or "").strip()
        if sws and sws != "follow" and "跟隨" not in sws:
            sc["wave_style"] = normalize_wave_style_key(sws)
    if "short_enable_cd" in proj_cfg:
        sc["enable_cd"] = bool(proj_cfg["short_enable_cd"])
    if "short_enable_wave" in proj_cfg:
        sc["enable_wave"] = bool(proj_cfg["short_enable_wave"])
    if "short_enable_pb" in proj_cfg:
        sc["enable_pb"] = bool(proj_cfg["short_enable_pb"])
    if "short_enable_fade" in proj_cfg:
        sc["fade_sec"] = 0.8 if bool(proj_cfg["short_enable_fade"]) else 0.0
    if "short_enable_cta" in proj_cfg or "enable_short_cta" in proj_cfg:
        sc["enable_short_cta"] = bool(
            proj_cfg["short_enable_cta"] if "short_enable_cta" in proj_cfg else proj_cfg["enable_short_cta"]
        )
    if "short_cta_style" in proj_cfg:
        sc["short_cta_style"] = normalize_short_cta_style_key(proj_cfg["short_cta_style"])
    if "short_cta_timing" in proj_cfg:
        sc["short_cta_timing"] = normalize_short_cta_timing_key(proj_cfg["short_cta_timing"])
    if "short_use_remotion" in proj_cfg:
        sc["use_remotion_renderer"] = bool(proj_cfg["short_use_remotion"])
    if "short_remotion_template" in proj_cfg:
        sc["remotion_template"] = str(proj_cfg["short_remotion_template"] or "luxury_card").strip()
    if "short_remotion_font" in proj_cfg:
        sc["remotion_font"] = str(proj_cfg["short_remotion_font"] or "shippori_mincho").strip()
    if str(proj_cfg.get("short_brand_right") or "").strip():
        sc["poster_brand_right"] = str(proj_cfg["short_brand_right"]).strip()
    if "short_brand_logo_path" in proj_cfg:
        sc["brand_right_logo_path"] = str(proj_cfg.get("short_brand_logo_path") or "").strip()

    for cfg_k, prim_k in (
        ("cd_offset_x", "short_cd_offset_x_val"),
        ("cd_offset_y", "short_cd_offset_y_val"),
        ("pb_offset_x", "short_pb_offset_x_val"),
        ("pb_offset_y", "short_pb_offset_y_val"),
        ("sub_offset_x", "short_sub_offset_x_val"),
        ("sub_offset_y", "short_sub_offset_y_val"),
        ("wave_offset_y", "short_wave_offset_y_val"),
        ("watermark_offset_x", "short_watermark_offset_x_val"),
        ("watermark_offset_y", "short_watermark_offset_y_val"),
        ("short_cta_offset_x", "short_cta_offset_x_val"),
        ("short_cta_offset_y", "short_cta_offset_y_val"),
        ("short_cta_sub_offset_x", "short_cta_sub_offset_x_val"),
        ("short_cta_sub_offset_y", "short_cta_sub_offset_y_val"),
        ("intro_card_offset_x", "short_intro_card_offset_x_val"),
        ("intro_card_offset_y", "short_intro_card_offset_y_val"),
    ):
        val = _pick_offset_int(proj_cfg, prim_k)
        if val is not None:
            sc[cfg_k] = val

    return sc


def apply_auto_theme_to_style_cfg(style_cfg: Dict, visual_path: str) -> Tuple[Dict, Dict]:
    """依背景圖／影片首幀自動配對最協調的主題色，回傳 (updated_cfg, theme_info)。"""
    cfg = dict(style_cfg or {})
    if not visual_path or not os.path.isfile(visual_path):
        return cfg, {}
    info = suggest_theme_from_image(visual_path)
    theme_key = normalize_color_key(str(info.get("theme_key") or cfg.get("wave_color", "cyber_blue_pink")))
    cfg["wave_color"] = theme_key
    return cfg, dict(info)


def build_subtitles_with_line_numbers(
    lyrics_text: str,
    subtitles: Sequence[Tuple[float, float, str]],
) -> List[Tuple[float, float, str, int]]:
    """將已解析之 [(start, end, text), ...] 對應回歌詞文字 1-based 行號，供 Preflight 品管精準定位。"""
    import lyrics_aligner

    line_rows: List[Tuple[int, float, str]] = []
    for ln_no, raw_ln in enumerate((lyrics_text or "").splitlines(), start=1):
        ts = lyrics_aligner.extract_line_timestamp(raw_ln)
        if ts is not None:
            line_rows.append((ln_no, float(ts), raw_ln.strip()))

    out: List[Tuple[float, float, str, int]] = []
    used: Set[int] = set()
    for idx, (s_t, e_t, txt) in enumerate(subtitles or []):
        matched_ln = idx + 1
        for r_i, (ln_no, ts, _) in enumerate(line_rows):
            if r_i not in used and abs(ts - float(s_t)) <= 0.06:
                matched_ln = ln_no
                used.add(r_i)
                break
        out.append((float(s_t), float(e_t), str(txt), int(matched_ln)))
    return out


def find_lyric_pictures(audio_path: str, own_folder: bool = False, title: str = "") -> List[str]:
    """找出這首歌要照歌詞排的圖片與影片。資料夾名稱與電影前奏相同，取第一個有素材的。

    own_folder：這首歌自己一個資料夾，素材也可以直接放在音檔旁邊。
    """
    audio = Path(audio_path)
    names = [audio.stem + "_圖片", audio.stem]
    if own_folder:
        names += ["圖片", "images", "分鏡", "photos", "pictures", ""]
    # 音檔旁的同名檔是背景，「歌名_MV.mp4」這類是產出；「歌名_2.png」仍是第二次唱到的歌詞圖
    own = "|".join(re.escape(name) for name in {audio.stem, title or audio.stem})
    beside = re.compile(rf"(?:{own})(?:_(?!\d{{1,2}}$).*)?", re.IGNORECASE)
    for name in names:
        folder = audio.parent / name
        if not folder.is_dir():
            continue
        found = [
            str(p) for p in folder.iterdir()
            if p.is_file() and p.suffix.lower() in clip_track.IMAGES + clip_track.VIDEOS
            and not p.name.startswith((".", "~")) and (name or not beside.fullmatch(p.stem))
        ]
        if found:
            return sorted(found, key=natural)
    return []


_COVER = re.compile(r"封面|背景|底圖|cover|background|artwork|(?<![a-z])bg(?![a-z])", re.IGNORECASE)


def _opens(path: str) -> bool:
    try:
        if path.lower().endswith(clip_track.VIDEOS):
            from core.render_engine import probe_media_info

            info = probe_media_info(path)
            return bool(info["has_video"] and info["duration"] > 0)
        with Image.open(path) as im:
            im.verify()
        return True
    except Exception:
        return False


def arrange_lyric_pictures(
    pictures: Sequence[str],
    subtitles: Sequence[Tuple[float, float, str]],
    duration: float,
    background: str = "",
    title: str = "",
    rhythm: Optional[Callable[[], Dict]] = None,
) -> Dict:
    """照檔名把素材放到歌詞上，規則與工作室的「依歌詞檔名排片」相同。沒有人在旁邊確認，所以把不確定的都記下來。

    title：與歌名同名的背景圖，歌名剛好也是一句歌詞時會一併排到那一句。
    rhythm：取得節拍與副歌分析的函式。有給的話，檔名全都對不上歌詞時，改照歌曲段落輪流放圖。
    回傳 items（分鏡，沒有可排的素材時為空）、background、placed 與 notes。
    """
    lines = [(float(s), float(e), str(t)) for s, e, t in subtitles]
    texts = [strip_climax_marker(t)[0] for _, _, t in lines]
    left, broken = list(pictures), []
    name = lyric_key(title)
    if (name and background.lower().endswith(clip_track.IMAGES + clip_track.VIDEOS)
            and any(name in line_keys(t) for t in texts) and not any(name in dict(name_keys(p)) for p in left)):
        left.append(background)
    while True:
        picks, unused = match(left, texts)
        bad = [p for p in dict.fromkeys(p for p, _ in picks.values()) if not _opens(p)]
        if not bad:
            break
        broken += bad
        left = [p for p in left if p not in bad]

    chosen = {i: path for i, (path, _) in picks.items()}
    track, left_out = arrange([], lines, chosen, background, duration) if chosen else ([], {})
    shown = [s for s in track if not s.get("fill")]
    if shown and not background:
        # 沒有指定背景時，第一句之前用第一張圖，不留空底
        stills = [s["path"] for s in shown if s["path"].lower().endswith(clip_track.IMAGES)]
        background = (stills or [shown[0]["path"]])[0]
        for shot in track:
            if shot.get("fill"):
                shot["path"] = background
    if (len(track) > 1 and track[0].get("fill") and track[1]["path"] == background
            and background.lower().endswith(clip_track.IMAGES)):
        track[1]["start_sec"] = 0.0
        track = track[1:]
    clip_track.settle_transitions(track, 0.0, duration)

    notes = []
    for i, (path, sure) in sorted(picks.items()):
        where = f"{clip_track.clock_text(lines[i][0])}「{texts[i]}」"
        if i in left_out:
            notes.append(f"{where}沒有放入 {os.path.basename(path)}：{left_out[i]}")
        elif not sure:
            notes.append(f"{where}用了 {os.path.basename(path)}，檔名不完全相同或有別的檔案也符合，請確認")
    notes += [f"沒用到 {os.path.basename(p)}：{why}" for p, why in unused]
    notes += [f"沒用到 {os.path.basename(p)}：檔案無法讀取" for p in broken]
    loose = [p for p, _ in unused if not _COVER.search(Path(p).stem) and _opens(p)] if rhythm and not picks and duration >= 4 else []
    if len(loose) > 1:
        track = shown = spread(loose, duration, rhythm(), [s for s, _, _ in lines])
        clip_track.settle_transitions(track, 0.0, duration)
        used = {s["path"] for s in track}
        covers = [p for p, _ in unused if _COVER.search(Path(p).stem) and _opens(p)]
        background = background or (covers or [p for p in loose if p.lower().endswith(clip_track.IMAGES)] or loose)[0]
        notes = [f"圖片檔名都跟歌詞對不上，改照歌曲段落輪流放 {len(used)} 個素材"]
        notes += [f"沒用到 {os.path.basename(p)}：這首歌放不下這麼多" for p in loose if p not in used]
        notes += [f"沒用到 {os.path.basename(p)}：檔案無法讀取" for p in broken]
    elif not shown:
        spare = [] if background else [p for p, _ in unused if _opens(p)]
        if spare:
            covers = [p for p in spare if _COVER.search(Path(p).stem)]
            stills = [p for p in spare if p.lower().endswith(clip_track.IMAGES)]
            background = (covers or stills or spare)[0]
            notes = [n for n in notes if not n.startswith(f"沒用到 {os.path.basename(background)}：")]
        if len(pictures) > 1 or not spare:  # 只放一張圖就是要當背景，不必提醒
            used = f"，用「{os.path.basename(background)}」當整首的背景" if background else "，這支維持單一背景"
            notes.insert(0, ("圖片檔名都跟歌詞對不上" if lines else "沒有歌詞可以對照圖片") + used)
    return {"items": clip_track.serialize(track) if shown else [], "background": background,
            "placed": len(picks) - len(left_out), "notes": notes}


def evaluate_headless_qc(
    *,
    audio_path: str,
    visual_path: str,
    audio_duration: float,
    raw_lyrics: str,
    subtitles: Sequence[Tuple[float, float, str]],
    unmatched_indices: Sequence[int],
    style_cfg: Dict,
    lyrics_expected: bool = False,
    include_short: bool = False,
    short_range: Tuple[float, float] = (0.0, 30.0),
    short_cfg: Optional[Dict] = None,
    max_unmatched: int = 2,
    max_unmatched_ratio: float = 0.25,
    onset_doubts: Sequence[int] = (),
    max_onset_doubts: int = 0,
    ai_lines: int = 0,
    allow_ai_lyrics: bool = True,
) -> Dict:
    """
    無頭渲染前自動品管閘門（Auto-QC Gate）：
      - onset_doubts：對齊時聽不出人聲從哪裡開始的行號，超過 max_onset_doubts 句就攔截。
      - ai_lines：AI 聽寫、沒有人看過的句數；allow_ai_lyrics 為 False 時有一句就攔截。
      - 攔截缺檔、對齊崩潰（紅字超過門檻）、無有效時間軸字幕、或歌詞嚴重超出音訊長度。
      - 若 visual_path 留空（代表刻意使用內建極光漸層底板），不將空背景視為缺檔錯誤；但若有指定路徑卻不存在則攔截。
    """
    unmatched_set = {int(x) for x in (unmatched_indices or ()) if int(x) > 0}
    subs_with_ln = build_subtitles_with_line_numbers(raw_lyrics, subtitles)

    # 若未指定背景路徑（無頭支援內建暗夜極光底板），暫以 audio_path 佔位避免 preflight 誤報 missing_visual
    eff_visual = visual_path if visual_path else audio_path
    report = run_export_preflight(
        audio_path=audio_path,
        visual_path=eff_visual,
        audio_duration=float(audio_duration or 0.0),
        subtitles_with_ln=subs_with_ln,
        unmatched_lines=unmatched_set,
        style_cfg=style_cfg,
        include_main=True,
        include_short=include_short,
        short_range=short_range,
        short_cfg=short_cfg,
    )

    blocking: List[str] = []
    warnings: List[str] = []
    serialized_issues: List[Dict] = []

    for iss in report.issues:
        serialized_issues.append({
            "severity": iss.severity,
            "code": iss.code,
            "title": iss.title,
            "detail": iss.detail,
        })
        if iss.severity == "error":
            blocking.append(f"[{iss.code}] {iss.title}：{iss.detail}")
        else:
            warnings.append(f"[{iss.code}] {iss.title}：{iss.detail}")

    # 僅在歌詞「起始時間 s_t」本身超出音訊長度（該句完全不會出現）時才硬性攔截；
    # 標準 .lrc 最後一句無顯式結束時間、預設延伸 3~4 秒超過片尾屬正常現象，僅列為 warning 不誤殺正常歌曲。
    if float(audio_duration or 0.0) > 0.5:
        start_over = [
            (ln_no, s_t)
            for (s_t, _e_t, _txt, ln_no) in subs_with_ln
            if float(s_t) >= float(audio_duration) - 0.05
        ]
        if start_over:
            ln0, t0 = start_over[0]
            blocking.append(
                f"[lyrics_over_duration] 有 {len(start_over)} 句歌詞起始時間超過音樂總長（例如第 {ln0} 行於 {t0:.1f}s 開始，但音訊僅 {float(audio_duration):.1f}s）。"
            )

    if lyrics_expected and not subtitles:
        blocking.append("[no_valid_subtitles] 已提供歌詞或啟用 AI 對齊，但未產出任何有效時間軸字幕。")

    total_lines = max(len(subtitles), len([ln for ln in (raw_lyrics or "").splitlines() if ln.strip()]))
    unmatched_cnt = len(unmatched_set)
    if unmatched_cnt > int(max_unmatched):
        blocking.append(
            f"[too_many_unmatched] 未對上紅字共 {unmatched_cnt} 句（行號：{sorted(unmatched_set)}），超過自動放行上限 {max_unmatched} 句。"
        )
    elif total_lines >= 4 and max_unmatched_ratio > 0 and (unmatched_cnt / float(total_lines)) > float(max_unmatched_ratio):
        blocking.append(
            f"[high_unmatched_ratio] 未對上紅字比例達 {unmatched_cnt}/{total_lines} ({unmatched_cnt / total_lines:.0%})，超過門檻 {max_unmatched_ratio:.0%}。"
        )

    doubts = sorted({int(x) for x in (onset_doubts or ()) if int(x) > 0})
    if doubts:
        rows = {ln: (s_t, txt) for s_t, _e_t, txt, ln in subs_with_ln}
        named = [
            f"第 {ln} 行 {clip_track.clock_text(rows[ln][0])}「{strip_climax_marker(rows[ln][1])[0]}」" if ln in rows else f"第 {ln} 行"
            for ln in doubts
        ]
        text = f"[unclear_vocal_start] 有 {len(doubts)} 句聽不出從哪裡開始唱，字幕時間可能不準：{'、'.join(named)}。"
        (blocking if len(doubts) > int(max_onset_doubts) else warnings).append(text)

    if ai_lines:
        text = f"[ai_written_lyrics] 沒有歌詞檔，{ai_lines} 句歌詞都是 AI 聽寫的，還沒有人看過，用字和斷句可能有錯。"
        (warnings if allow_ai_lyrics else blocking).append(text)

    return {
        "passed": len(blocking) == 0,
        "blocking_reasons": blocking,
        "warnings": warnings,
        "issues": serialized_issues,
        "unmatched_count": unmatched_cnt,
        "onset_doubt_count": len(doubts),
        "ai_line_count": int(ai_lines),
        "total_lines": total_lines,
    }


# 算圖設定裡沒有的項目，算圖時就是用這些值。寫清楚才不會沿用工作室上一首歌的狀態
_ENGINE_DEFAULTS = {
    "wave_width_pct": 86, "storyboard_transition": "crossfade", "enable_section_styles": False,
    "enable_watermark": False, "watermark_path": "", "watermark_size_pct": 12, "watermark_opacity": 75,
    "watermark_offset_x": 0, "watermark_offset_y": 0, "intro_card_offset_x": 0, "intro_card_offset_y": 0,
    "enable_poster_overlay": False, "poster_brand_left": "", "poster_brand_right": "", "poster_subtitle": "",
    "use_serif_font": False, "use_remotion_renderer": False, "enable_ending_sfx": True, "ending_sfx_path": "",
    "enable_end_black_tail": False, "enable_beat_chroma": False, "intro_video_path": "", "outro_video_path": "",
}
_STUDIO_NAMES = {
    "fps": "output_fps", "custom_font": "custom_font_path",
    **{key: f"{key}_val" for key in ("watermark_offset_x", "watermark_offset_y", "intro_card_offset_x", "intro_card_offset_y")},
}
_STUDIO_LABELS = {"bilingual_sub_color": "柔白 (預設)", "color_grade": "原色 (無調色)", "video_loop_mode": "無縫柔化循環 (Crossfade)"}
# 屬於歌曲內容、由別的欄位表示，或只在算圖時有意義
_NOT_SETTINGS = {"aligned_lines_cache", "storyboard_items", "audio_mix", "renderer_mode", "enable_short_cta", "fade_sec", "cd_diameter"}
_SHORT_OFFSETS = ("cd_offset_x", "cd_offset_y", "pb_offset_x", "pb_offset_y", "sub_offset_x", "sub_offset_y", "wave_offset_y",
                  "watermark_offset_x", "watermark_offset_y", "intro_card_offset_x", "intro_card_offset_y")


def studio_settings(style_cfg: Dict, short_cfg: Optional[Dict] = None, preset_doc: Optional[Dict] = None,
                    short_ranges: Sequence[Sequence] = ()) -> Dict:
    """把這次實際算圖的設定寫成工作室的設定，打開專案看到的才會跟同批影片一樣。"""
    out = {**_STUDIO_LABELS, "short_visual_path": "", **unwrap_preset_settings(preset_doc)}
    for key, value in {**_ENGINE_DEFAULTS, **style_cfg}.items():
        if key not in _STUDIO_LABELS and key not in _NOT_SETTINGS and not key.startswith("short_cta"):
            out[_STUDIO_NAMES.get(key, key)] = value
    diameter = int(style_cfg.get("cd_diameter") or 200)
    out["cd_size_label"] = min(_CD_DIAMETER_BY_KEY, key=lambda size: abs(_CD_DIAMETER_BY_KEY[size] - diameter))
    if short_cfg:
        wave = short_cfg.get("wave_style")
        out.update({f"short_{key}_val": int(short_cfg.get(key) or 0) for key in _SHORT_OFFSETS})
        out.update({
            "short_font_size": short_cfg.get("font_size"),
            "short_sub_backdrop": short_cfg.get("sub_backdrop"),
            "short_wave_style": "follow" if wave == style_cfg.get("wave_style") else wave,
            "short_enable_cd": bool(short_cfg.get("enable_cd", True)),
            "short_enable_wave": bool(short_cfg.get("enable_wave", True)),
            "short_enable_pb": bool(short_cfg.get("enable_pb", True)),
            "short_enable_fade": float(short_cfg.get("fade_sec") or 0) > 0,
            "short_enable_cta": bool(short_cfg.get("enable_short_cta")),
            "short_use_remotion": bool(short_cfg.get("use_remotion_renderer")),
            "enable_dual_short": bool(short_ranges),
        })
        if short_ranges:
            out["short_start_str"], out["short_end_str"] = (format_mmss_short(sec) for sec in short_ranges[0][:2])
    return out


def _review_digest(session: Dict, settings: Dict) -> str:
    """待審專案內容指紋，用來分辨檔案是產線原樣寫出，還是之後有人改過。"""
    body = {k: v for k, v in session.items() if k != "review_digest"}
    raw = json.dumps([body, settings], sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _review_is_untouched(path: str) -> bool:
    """只有不存在、或內容仍與產線寫出時相同的待審檔才可覆寫；讀不懂或無指紋一律當作有人改過。"""
    if not os.path.exists(path):
        return True
    doc = load_json_safe(path)
    sess = doc.get("session") if isinstance(doc, dict) else None
    if not isinstance(sess, dict) or not sess.get("review_digest"):
        return False
    return sess["review_digest"] == _review_digest(sess, doc.get("settings") or {})


def export_review_project_dsp(
    *,
    review_dir: str,
    song_title: str,
    audio_path: str,
    visual_path: str,
    cd_cover_path: str,
    lyrics_text: str,
    aligned_lines_cache: Sequence[Dict],
    unmatched_indices: Sequence[int],
    supplemented_indices: Sequence[int],
    style_cfg: Dict,
    raw_preset_doc: Optional[Dict],
    qc_result: Dict,
    register_in_library: bool = False,
    file_stem: str = "",
    storyboard_items: Sequence[Dict] = (),
    media_paths: Sequence[str] = (),
    short_cfg: Optional[Dict] = None,
    short_ranges: Sequence[Sequence] = (),
    review_source: str = "",
) -> Tuple[str, str]:
    """
    將未通過自動品管的歌曲匯出為 100% 相容 GUI 的 `.dsp.json` 待審專案檔與品管報告（絕不浪費 GPU 渲染廢片）。
    回傳：(review_dsp_path, qc_report_path)
    """
    out_root = Path(review_dir).resolve()
    out_root.mkdir(parents=True, exist_ok=True)
    safe_stem = clean_filename(file_stem or song_title) or "Untitled"
    now_iso = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    merged_settings = studio_settings(style_cfg, short_cfg, raw_preset_doc, short_ranges)
    safe_settings = normalize_config_for_save(merged_settings)
    safe_settings.pop("gemini_api_key", None)

    session_payload = {
        "audio_path": str(Path(audio_path).resolve()) if audio_path else "",
        "visual_path": str(Path(visual_path).resolve()) if visual_path and os.path.exists(visual_path) else str(visual_path or ""),
        "cd_cover_path": str(Path(cd_cover_path).resolve()) if cd_cover_path and os.path.exists(cd_cover_path) else str(cd_cover_path or ""),
        "song_title": song_title,
        "lyrics_text": lyrics_text or "",
        "aligned_lines_cache": [dict(it) for it in (aligned_lines_cache or ())],
        "unmatched_lines": sorted({int(x) for x in (unmatched_indices or ()) if int(x) > 0}),
        "supplemented_lines": sorted({int(x) for x in (supplemented_indices or ()) if int(x) > 0}),
        "storyboard_paths": [str(it["path"]) for it in storyboard_items],
        "storyboard_items": [dict(it) for it in storyboard_items],
        "extra_short_clips": [{"start": round(float(s), 1), "end": round(float(e), 1), "label": str(name), "visual_path": ""}
                              for s, e, name in list(short_ranges)[1:]],
        # 工作室開著別首歌時，這些不寫就會留著那首的
        "main_range": ["00:00.0", "", False],
        "audio_mix": {},
    }
    if review_source:
        session_payload["review"] = {"source": review_source, "audio": session_payload["audio_path"], "reasons": [str(r) for r in qc_result.get("blocking_reasons") or []]}

    if media_paths:
        session_payload["media_paths"] = [str(p) for p in media_paths]

    # 經 JSON 往返後再算指紋，讀回比對才不會因 tuple / 數值型別不同而誤判
    session_payload = json.loads(json.dumps(session_payload, ensure_ascii=False, default=str))
    safe_settings = json.loads(json.dumps(safe_settings, ensure_ascii=False, default=str))
    session_payload["review_digest"] = _review_digest(session_payload, safe_settings)

    # 人工改過的待審專案絕不覆寫，新結果改存下一個編號
    library = ProjectLibrary() if register_in_library else None
    suffix, number = "", 1
    while True:
        dsp_path = out_root / f"{safe_stem}_待審{suffix}.dsp.json"
        proj_id = re.sub(r"[^\w\u4e00-\u9fff\-]+", "_", f"review_{safe_stem}")[: 42 - len(suffix)] + suffix
        if _review_is_untouched(str(dsp_path)) and (
            library is None or _review_is_untouched(library._resolve_project_path(proj_id))
        ):
            break
        number += 1
        suffix = f"_{number}"
    dsp_doc = {
        "schema_version": 1,
        "id": proj_id,
        "name": f"[待審] {song_title}",
        "updated_at": now_iso,
        "session": session_payload,
        "settings": safe_settings,
        "qc_summary": {
            "passed": False,
            "blocking_reasons": list(qc_result.get("blocking_reasons") or []),
            "warnings": list(qc_result.get("warnings") or []),
            "unmatched_count": int(qc_result.get("unmatched_count") or 0),
            "onset_doubt_count": int(qc_result.get("onset_doubt_count") or 0),
        },
    }

    if not save_json_atomic(str(dsp_path), dsp_doc, compact=False):
        raise OSError(f"無法寫入待審專案檔：{dsp_path}")

    report_txt_path = out_root / f"{safe_stem}_qc_report{suffix}.txt"
    lines = [
        f"Dreamer Studio Pro — 自動品管攔截報告 ({now_iso})",
        "=" * 60,
        f"歌曲名稱：{song_title}",
        f"音訊路徑：{session_payload['audio_path']}",
        f"待審專案：{dsp_path}",
        "",
        "【攔截原因（已跳過渲染，避免產出錯軸或異常廢片）】",
    ]
    for idx, r in enumerate(qc_result.get("blocking_reasons") or [], start=1):
        lines.append(f"  {idx}. {r}")
    if qc_result.get("warnings"):
        lines.extend(["", "【其他提醒事項】"])
        for idx, w in enumerate(qc_result.get("warnings") or [], start=1):
            lines.append(f"  {idx}. {w}")
    lines.extend([
        "",
        "【人工快速修復步驟】",
        "  1. 啟動 Dreamer Studio Pro 介面，於「📁 專案庫」載入「" + dsp_doc["name"] + "」。"
        + ("" if register_in_library else "（這次沒有加 --register-review，專案庫裡沒有這首。）"),
        "  2. 逐句聽標色的歌詞：對的按「標正常」或「保留」，不對的改好或刪掉，直到沒有紅字和青綠字。",
        "  3. 再到「📁 專案庫」按「將目前歌曲存為專案」，重跑批次就會直接用你存的那份出片，不再重新對時。",
        "  4. 音檔或歌詞檔換過之後，批次會改用新的檔案重新對時，不採用之前存的專案；你存的專案會保留。",
    ])
    if storyboard_items:
        lines.append("  5. 圖片沒動過時，批次會照修好的歌詞重新排。自己排過圖片，就用你排的。")
    report_txt_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    if register_in_library:
        try:
            library.save_project(
                name=f"[待審] {song_title}",
                session_payload=session_payload,
                settings_payload=safe_settings,
                project_id=proj_id,
            )
        except Exception:
            logger.warning("同步註冊待審專案至本機專案庫失敗（不影響 needs_review 檔案輸出）", exc_info=True)

    return str(dsp_path), str(report_txt_path)


def discard_review_project(entry: Optional[Dict]) -> bool:
    """這首歌後來通過品管時，收掉上次的待審檔。只要有人改過，不論是檔案或專案庫裡的那份，就全部保留。"""
    path = str((entry or {}).get("review_dsp_path") or "")
    doc = load_json_safe(path) if path and os.path.isfile(path) else None
    if not isinstance(doc, dict) or not _review_is_untouched(path):
        return False
    library, project = ProjectLibrary(), str(doc.get("id") or "")
    in_library = library._resolve_project_path(project) if project else ""
    if in_library and not _review_is_untouched(in_library):
        return False
    if in_library and os.path.exists(in_library):
        library.delete_project(project)
    for old in (path, str(entry.get("qc_report_path") or "")):
        try:
            if old:
                os.remove(old)
        except OSError:  # 檔案正開著：留下來不影響出片
            logger.warning("無法收掉已過關的待審檔：%s", old, exc_info=True)
    return True


def format_youtube_kit_review_text(
    kit: Dict[str, str],
    *,
    header_title: str,
    files_checklist: Optional[Dict[str, Optional[str]]] = None,
) -> str:
    """將 YouTube 上架文案整理成清楚易讀、方便人工審核複製貼上的純文字檔。"""
    parts = [
        f"Dreamer Studio Pro — YouTube 待審核上架文案包（本機產出，請審核後手動上傳）",
        "=" * 72,
        f"專案／曲名：{header_title}",
        f"生成模式  ：{kit.get('mode', 'offline')}",
        "",
        "─" * 72,
        "【1. YouTube 影片標題建議（請審核挑選）】",
        "─" * 72,
        str(kit.get("title") or "").strip(),
        "",
        "─" * 72,
        "【2. YouTube 資訊欄完整內文（含 00:00 時間軸章節＆乾淨歌詞）】",
        "─" * 72,
        str(kit.get("description") or "").strip(),
        "",
        "─" * 72,
        "【3. YouTube SEO 標籤（Tags，可直接複製貼入標籤欄）】",
        "─" * 72,
        str(kit.get("tags") or "").strip(),
    ]
    shorts_cap = str(kit.get("shorts_caption") or "").strip()
    if shorts_cap:
        parts.extend([
            "",
            "─" * 72,
            "【4. YouTube Shorts 直式短片標題／說明文案】",
            "─" * 72,
            shorts_cap,
        ])
    if files_checklist:
        present = [(k, v) for k, v in files_checklist.items() if v]
        if present:
            parts.extend([
                "",
                "─" * 72,
                "【5. 本機產出檔案清單（供手動上傳核對）】",
                "─" * 72,
            ])
            for label, fpath in present:
                parts.append(f"- {label}：{fpath}")
    return "\n".join(parts) + "\n"


def write_song_youtube_kit_files(
    *,
    base_output_mp4: str,
    song_title: str,
    lyrics_text: str,
    duration: float = 0.0,
    short_range: Optional[Tuple[float, float]] = None,
    llm_model: str = "",
    llm_base_url: str = "http://localhost:11434/v1",
    files_checklist: Optional[Dict[str, Optional[str]]] = None,
) -> Tuple[str, str, Dict[str, str]]:
    """於影片同目錄產出 `<stem>_youtube_kit.txt` 與 `<stem>_youtube_kit.json`（純本機、絕不自動上傳 YT）。"""
    out_p = Path(base_output_mp4).resolve()
    out_p.parent.mkdir(parents=True, exist_ok=True)

    if llm_model.strip():
        kit = generate_youtube_kit_with_ollama(
            song_title=song_title,
            lyrics_text=lyrics_text,
            base_url=llm_base_url,
            model=llm_model.strip(),
            duration=duration,
            short_range=short_range,
        )
    else:
        kit = build_offline_youtube_kit(
            song_title=song_title,
            lyrics_text=lyrics_text,
            duration=duration,
            short_range=short_range,
        )

    txt_path = out_p.with_name(f"{out_p.stem}_youtube_kit.txt")
    json_path = out_p.with_name(f"{out_p.stem}_youtube_kit.json")
    checklist = dict(files_checklist or {})
    txt_content = format_youtube_kit_review_text(kit, header_title=song_title, files_checklist=checklist)
    txt_path.write_text(txt_content, encoding="utf-8")

    json_payload = {
        **kit,
        "song_title": song_title,
        "duration": round(float(duration or 0.0), 2),
        "files": checklist,
    }
    save_json_atomic(str(json_path), json_payload, compact=False)
    return str(txt_path), str(json_path), kit


def build_compilation_youtube_kit(
    *,
    compilation_title: str,
    clips: Sequence[Dict],
    chapters_text: str,
    total_duration: float,
) -> Dict[str, str]:
    """為多曲長合輯產生待人工審核的 YouTube 標題、含精準章節的資訊欄內文與彙整 SEO 標籤。"""
    title_clean = (compilation_title or "精選音樂合輯").strip()
    track_names = [str(c.get("title") or "").strip() for c in (clips or ()) if str(c.get("title") or "").strip()]
    dur_label = format_chapter_timestamp(total_duration)
    yt_title = f"【歌單合輯】{title_clean}（共 {len(track_names)} 首・{dur_label} 無廣告連播）｜動態歌詞 MV Playlist"

    desc_lines = [
        f"🎧 《{title_clean}》精選動態歌詞 MV 歌單合輯（共收錄 {len(track_names)} 首作品，總長 {dur_label}）",
        "適合工作專注、深夜放鬆、通勤閱讀時循環聆聽。喜歡這份歌單歡迎按讚、訂閱並留言告訴我們你最愛哪一首！",
        "",
        (chapters_text or "").strip(),
        "",
        f"#{title_clean.replace(' ', '')} #歌單合輯 #Playlist #動態歌詞MV #原創音樂 #作業用BGM",
    ]

    tag_items: List[str] = [title_clean, "歌單合輯", "音樂合輯", "Playlist", "動態歌詞", "Lyric Video", "作業用BGM", "原創音樂"]
    for t_name in track_names[:15]:
        if t_name not in tag_items:
            tag_items.append(t_name)

    return {
        "title": yt_title,
        "description": "\n".join(ln for ln in desc_lines if ln is not None),
        "tags": ", ".join(tag_items),
        "shorts_caption": "",
        "mode": "offline_compilation",
    }


def _file_stat_token(path_str: str) -> str:
    if not path_str or not os.path.isfile(path_str):
        return ""
    st = os.stat(path_str)
    return f"{os.path.abspath(path_str)}|{st.st_size}|{st.st_mtime_ns}"


def compute_job_fingerprint(
    *,
    audio_path: str,
    lyrics_path: str,
    visual_path: str,
    cd_cover_path: str = "",
    options_signature: Dict,
    pictures: Sequence[str] = (),
) -> str:
    """計算單曲輸入素材與管線參數指紋；任一檔案內容／時間異動或設定變更即自動失效重算。"""
    h = hashlib.sha256()
    h.update(_file_stat_token(audio_path).encode("utf-8"))
    h.update(b"\x00")
    if lyrics_path and os.path.isfile(lyrics_path):
        h.update(Path(lyrics_path).read_bytes())
    h.update(b"\x00")
    h.update(_file_stat_token(visual_path).encode("utf-8"))
    h.update(b"\x00")
    h.update(_file_stat_token(cd_cover_path).encode("utf-8"))
    h.update(b"\x00")
    h.update(json.dumps(options_signature, sort_keys=True, ensure_ascii=False).encode("utf-8"))
    # 沒有歌詞圖片的歌維持原本的指紋，舊帳本才認得
    for path in pictures:
        h.update(b"\x00" + _file_stat_token(path).encode("utf-8"))
    return h.hexdigest()


def load_batch_manifest(manifest_path: str) -> Dict:
    data = load_json_safe(manifest_path)
    if not isinstance(data, dict):
        return {"schema_version": 1, "items": {}, "compilations": []}
    if not isinstance(data.get("items"), dict):
        data["items"] = {}
    if not isinstance(data.get("compilations"), list):
        data["compilations"] = []
    return data


def save_batch_manifest(manifest_path: str, manifest_doc: Dict) -> bool:
    manifest_doc["schema_version"] = 1
    manifest_doc["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    return save_json_atomic(manifest_path, manifest_doc, compact=False)


def referenced_files(*settings) -> List[str]:
    """設定裡提到的現有檔案（短片背景、浮水印、片頭片尾、字型…）。同檔名換了內容也要認得出來。"""
    found: set = set()

    def _look(value):
        if isinstance(value, dict):
            value = list(value.values())
        if isinstance(value, (list, tuple)):
            for item in value:
                _look(item)
        elif isinstance(value, str) and os.path.splitext(value)[1] and os.path.isfile(value):
            found.add(os.path.abspath(value))

    _look(settings)
    return sorted(found)


def older_than_video(entry: Dict, files: Sequence[str]) -> bool:
    """舊帳本沒有記設定裡的檔案：都比成品舊，就當成沒換過，不必整批重做。"""
    try:
        made = os.stat(str(entry.get("main_mp4") or "")).st_mtime
        # Windows 複製檔案會保留修改時間，所以也看建立時間
        return all(max(st.st_mtime, st.st_ctime) <= made for st in map(os.stat, files))
    except OSError:
        return False


def clip_is_intact(path: str, marks: Sequence[str] = ()) -> bool:
    """影片還能從頭播到尾。

    marks：批次做完時記下的識別。檔案沒動過就不必解碼；動過的可能是工作室重新輸出的版本，播得完就保留。
    """
    mark = clip_mark(path)
    if not mark or not os.path.getsize(path):
        return False
    if mark in marks:
        with open(path, "rb") as f:  # 斷電時大小會對，內容卻全是 0
            return any(f.read(4096))
    from core.render_engine import plays_to_the_end

    return plays_to_the_end(path)


def can_skip_cached_job(
    entry: Optional[Dict],
    *,
    expected_fingerprint: str,
    require_short: bool = False,
    require_srt: bool = False,
    require_thumb: bool = False,
    require_yt_kit: bool = False,
    has_lyrics: bool = False,
) -> bool:
    """確認帳本紀錄為已完成、指紋完全一致，且所有應產出的檔案都還在、影片也沒有損壞。"""
    if not isinstance(entry, dict) or entry.get("status") != "ok":
        return False
    if str(entry.get("fingerprint") or "") != expected_fingerprint:
        return False
    marks = [entry.get("main_mark"), *(entry.get("clip_marks") or [])]
    if not clip_is_intact(str(entry.get("main_mp4") or ""), marks):
        return False
    if require_short:
        sh_mp4 = str(entry.get("short_mp4") or "")
        if not all(clip_is_intact(p, marks) for p in dict.fromkeys([sh_mp4, *(entry.get("short_mp4s") or [])])):
            return False
    if require_srt:
        srt_p = str(entry.get("srt") or "")
        # 純音樂本來就沒有字幕檔；舊帳本沒有記句數，改看當時有沒有歌詞或對齊結果
        has_subtitles = entry.get("subtitle_count", has_lyrics or bool(entry.get("aligned_lrc")))
        if not os.path.isfile(srt_p) if srt_p else has_subtitles:
            return False
    if require_thumb:
        th_p = str(entry.get("thumbnail") or "")
        if not th_p or not os.path.isfile(th_p):
            return False
    if require_yt_kit:
        yk_p = str(entry.get("youtube_kit_txt") or "")
        if not yk_p or not os.path.isfile(yk_p):
            return False
    return True


def qc_still_satisfied(entry: Dict, *, enable_qc: bool, max_unmatched: int, max_onset_doubts: int = 0,
                       allow_ai_lyrics: bool = True, has_lyrics: bool = True) -> bool:
    """之前略過品管、或這次把標準調嚴時，舊成品要重新檢查。"""
    if not enable_qc:
        return True
    qc = entry.get("qc")
    if isinstance(qc, dict) and not allow_ai_lyrics:
        # 舊帳本沒有記 AI 句數：沒有歌詞檔卻有字幕，就是聽寫的
        if qc.get("ai_line_count", 0 if has_lyrics else entry.get("subtitle_count", bool(entry.get("aligned_lrc")))):
            return False
    return (isinstance(qc, dict) and int(qc.get("unmatched_count") or 0) <= int(max_unmatched)
            and int(qc.get("onset_doubt_count") or 0) <= int(max_onset_doubts))


def load_preset_doc(path: str) -> Dict:
    """讀取風格模板；找不到或內容不是模板時直接報錯，避免整批用錯風格。"""
    path = str(path).strip().strip('"')
    if not os.path.isfile(path):
        raise PresetError(f"找不到風格模板：{path}")
    settings = unwrap_preset_settings(doc := load_json_safe(path))
    if not settings.keys() & _PRESET_KEYS:
        raise PresetError(f"這個檔案不是有效的風格模板：{path}")
    return doc


def clip_mark(path: str) -> str:
    """認得出是不是批次當時做的那個檔案；之後由工作室重新輸出的同名影片會不一樣。"""
    if not path or not os.path.isfile(path):
        return ""
    st = os.stat(path)
    return f"{os.path.basename(path)}|{st.st_size}|{st.st_mtime_ns}"


def outdated_clip_mark(entry: Optional[Dict]) -> str:
    """這首歌這次沒有過關時，之前由批次做的那支影片。"""
    entry = entry or {}
    made = clip_mark(str(entry.get("main_mp4") or "")) if entry.get("status") == "ok" else ""
    return str(entry.get("main_mark") or entry.get("outdated_mark") or made)


def held_back_clips(input_dir: str) -> List[str]:
    """資料夾裡屬於待審或失敗歌曲的舊影片，不該再放進合輯。"""
    root = Path(input_dir).resolve()
    items = load_batch_manifest(str(root / "batch_manifest.json"))["items"].values()
    marks = {e.get("outdated_mark") for e in items if isinstance(e, dict) and e.get("status") != "ok"} - {None, ""}
    return [str(p) for p in sorted(root.iterdir()) if marks and clip_mark(str(p)) in marks]


def discover_compilation_clips(
    input_dir: str,
    *,
    exclude_paths: Sequence[str] = (),
) -> List[str]:
    """
    從輸出資料夾自動挑選可組裝進 16:9 長合輯的單曲主片：
      1. 嚴格排除 *_shorts.mp4 / *_short.mp4 / *_canvas.mp4 等直式短片
      2. 嚴格排除目標輸出檔與 batch_manifest.json 曾記錄過的既有合輯 MP4（防止把舊合輯疊進新合輯）
         以及待審或失敗歌曲留下的舊影片
      3. 若資料夾內有標準 `*_MV.mp4` 主片，優先只挑 `*_MV.mp4`；否則挑選所有非直式橫片 MP4。
    """
    root = Path(input_dir).resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"找不到合輯輸入資料夾：{root}")

    excluded_abs: Set[str] = {str(Path(p).resolve()) for p in (exclude_paths or ()) if p}
    manifest_p = root / "batch_manifest.json"
    if manifest_p.is_file():
        m_doc = load_batch_manifest(str(manifest_p))
        for comp_p in m_doc.get("compilations") or []:
            if comp_p:
                excluded_abs.add(str(Path(comp_p).resolve()))
        excluded_abs.update(held_back_clips(str(root)))

    candidates: List[Path] = []
    for f in sorted(root.iterdir()):
        if not f.is_file() or f.suffix.lower() not in {".mp4", ".mkv", ".mov"}:
            continue
        if str(f.resolve()) in excluded_abs:
            continue
        if _SHORT_FILENAME_RE.search(f.stem) or f.stem.endswith((PART_MARK, REJECTED_MARK)):
            continue
        candidates.append(f)

    mv_suffixed = [f for f in candidates if f.stem.lower().endswith("_mv")]
    chosen = mv_suffixed if mv_suffixed else candidates
    return [str(f.resolve()) for f in chosen]


def compile_mv_collection(
    *,
    clip_paths: Sequence[str],
    output_mp4: str,
    compilation_title: str = "",
    transition_mode: str = "stream_copy",
    transition_sec: float = 1.0,
    loop_count: int = 1,
    enable_loudnorm: bool = False,
    use_gpu: bool = False,
    merge_subtitles_srt: bool = False,
    make_thumb: bool = False,
    cover_visual_path: str = "",
    color_key: str = "cyber_blue_pink",
    make_yt_kit: bool = True,
    quiet: bool = False,
) -> Dict:
    """將多支單曲主片組裝為長合輯 MP4，並同步產出章節時間軸、縮圖與待審 YouTube 文案包。"""
    if not clip_paths:
        raise ValueError("沒有可用的單曲 MV 檔案可供組裝合輯。")

    out_p = Path(output_mp4).resolve()
    out_p.parent.mkdir(parents=True, exist_ok=True)
    title = (compilation_title or out_p.stem).strip()

    probed_clips = [probe_compilation_clip(str(Path(p).resolve())) for p in clip_paths]

    def _prog(pct: float, msg: str):
        if not quiet and int(pct) % 25 == 0:
            print(f"  [compile {pct:5.1f}%] {msg}", flush=True)

    comp_res = render_compilation_video(
        clips=probed_clips,
        output_path=str(out_p),
        compilation_title=title,
        transition_mode=transition_mode,
        transition_sec=transition_sec,
        loop_count=loop_count,
        enable_loudnorm=enable_loudnorm,
        use_gpu=use_gpu,
        write_chapters_txt=True,
        merge_subtitles_srt=merge_subtitles_srt,
        progress_callback=_prog,
    )

    thumb_out: Optional[str] = None
    if make_thumb:
        src_vis = cover_visual_path
        if not src_vis or not os.path.isfile(src_vis):
            # 優先尋找第一首歌旁邊的 *_thumb.jpg 或直接以合輯首支影片提取畫面
            first_clip_p = Path(probed_clips[0]["path"])
            cand_jpg = first_clip_p.with_name(f"{first_clip_p.stem}_thumb.jpg")
            src_vis = str(cand_jpg) if cand_jpg.is_file() else str(first_clip_p)
        thumb_target = out_p.with_name(f"{out_p.stem}_thumb.jpg")
        thumb_out = generate_youtube_thumbnail(
            visual_path=src_vis,
            output_path=str(thumb_target),
            song_title=title,
            color_key=color_key,
        )

    kit_txt_out: Optional[str] = None
    kit_json_out: Optional[str] = None
    if make_yt_kit:
        _, total_dur = build_compilation_chapters(
            probed_clips,
            transition_mode=comp_res["mode_used"],
            transition_sec=transition_sec,
            loop_count=loop_count,
        )
        chapters_txt = comp_res.get("chapters_text") or format_compilation_chapters_text(
            probed_clips,
            compilation_title=title,
            transition_mode=comp_res["mode_used"],
            transition_sec=transition_sec,
            loop_count=loop_count,
        )
        kit = build_compilation_youtube_kit(
            compilation_title=title,
            clips=probed_clips,
            chapters_text=chapters_txt,
            total_duration=total_dur,
        )
        checklist = {
            "合輯主影片 (MP4)": comp_res["output_path"],
            "時間軸章節 (.txt)": comp_res.get("chapters_path"),
            "合輯封面縮圖 (.jpg)": thumb_out,
        }
        if comp_res.get("srt_path"):
            checklist["合併總字幕 (.srt)"] = comp_res.get("srt_path")
        txt_p = out_p.with_name(f"{out_p.stem}_youtube_kit.txt")
        json_p = out_p.with_name(f"{out_p.stem}_youtube_kit.json")
        txt_p.write_text(
            format_youtube_kit_review_text(kit, header_title=title, files_checklist=checklist),
            encoding="utf-8",
        )
        save_json_atomic(
            str(json_p),
            {
                **kit,
                "compilation_title": title,
                "track_count": comp_res["track_count"],
                "total_duration": round(float(comp_res["total_duration"]), 2),
                "files": checklist,
            },
            compact=False,
        )
        kit_txt_out = str(txt_p)
        kit_json_out = str(json_p)

    return {
        **comp_res,
        "thumbnail_path": thumb_out,
        "youtube_kit_txt": kit_txt_out,
        "youtube_kit_json": kit_json_out,
    }
