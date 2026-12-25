# -*- coding: utf-8 -*-
"""
Dreamer Studio Pro — 無頭命令列自動化入口（100% 免費離線，零 PyQt6 依賴，絕不自動上傳 YouTube）。

支援四種自動化子命令：
  1. render    ：單曲高畫質 GPU MV 渲染（支援 GUI 模板、自動配色、掃漏詞、品管分流、多段 9:16 短片、縮圖、SRT、待審上架文案包）
  2. translate ：直連本機免費 Ollama / LM Studio 執行防跑版雙語／單語歌詞翻譯
  3. batch     ：資料夾級無人值守全自動產線（斷點續跑帳本、品管攔截匯出 .dsp.json 待審專案、自動組裝長合輯）
  4. compile   ：將多支單曲 MV 合成長片歌單合輯（極速直拼／淡黑／交叉淡化＋合併總 SRT＋精準章節時間軸＋待審上架文案包）

使用範例：
  .venv\\Scripts\\python.exe cli.py render --audio song.mp3 --bg cover.jpg --lyrics song.lrc --out out.mp4 --short --srt --thumb --yt-kit
  .venv\\Scripts\\python.exe cli.py translate --input song.lrc --output song_bi.lrc --model qwen2.5:7b
  .venv\\Scripts\\python.exe cli.py batch --input-dir D:\\Songs --output-dir D:\\MV_Out --align --short --srt --thumb --yt-kit --auto-compile
  .venv\\Scripts\\python.exe cli.py compile --input-dir D:\\MV_Out --out D:\\MV_Out\\精選歌單合輯.mp4 --title "深夜作業用歌單" --thumb --yt-kit
"""

import argparse
from functools import cache
import gc
import json
import os
from pathlib import Path
import re
import shutil
import sys
import time
from typing import Dict, List, Optional, Sequence, Tuple

from core.audio_io import load_audio_mono_ffmpeg
from core.automation_pipeline import (
    PresetError,
    load_preset_doc,
    qc_still_satisfied,
    referenced_files,
    apply_auto_theme_to_style_cfg,
    arrange_lyric_pictures,
    can_skip_cached_job,
    clip_mark,
    compile_mv_collection,
    compute_job_fingerprint,
    discard_review_project,
    discover_compilation_clips,
    evaluate_headless_qc,
    export_review_project_dsp,
    find_lyric_pictures,
    held_back_clips,
    load_batch_manifest,
    older_than_video,
    outdated_clip_mark,
    save_batch_manifest,
    short_style_cfg_from_preset_dict,
    style_cfg_from_preset_dict,
    unwrap_preset_settings,
    write_song_youtube_kit_files,
)
from core.audio_mixer import mix_to_temp_wav
from core.batch_watch import AlreadyRunning, FolderWatch, keep_awake, only_one, write_summary
from core.beat_analyzer import (
    analyze_audio_rhythm,
    suggest_multi_short_ranges,
    suggest_short_chorus_range,
)
from core.clip_track import clock_text
from core.config import (
    label_to_key,
    normalize_aspect_key,
    normalize_color_key,
    normalize_particle_style_key,
    normalize_wave_style_key,
)
from core.local_translator import translate_lyrics_text
from core.logging_utils import get_logger, setup_logging
from core.lyrics_ops import clean_filename, parse_lyrics_with_cache, slice_subtitles_and_words
from core.render_engine import probe_media_info, render_mv_video
from core.review_projects import (
    find_fixed_projects,
    main_range as fixed_main_range,
    missing_files,
    review_source,
    session_render_cfg,
    short_ranges as fixed_short_ranges,
)
from core.thumbnail import generate_youtube_thumbnail
from lyrics_aligner import format_srt, is_demucs_installed

logger = get_logger("cli")

AUDIO_EXTS = {".mp3", ".wav", ".flac", ".m4a", ".ogg", ".aac"}
VISUAL_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".mp4", ".mov", ".mkv", ".webm"}
LYRICS_EXTS = (".lrc", ".srt", ".txt")
LOSSLESS_FIRST = (".wav", ".flac", ".m4a", ".aac", ".ogg", ".mp3")
# 看不出歌名的音檔名稱，改用資料夾名稱
PLAIN_NAME = re.compile(
    r"(?:audio|song|track|music|untitled|output|master|final|mix|音樂|音檔|音訊|歌曲|未命名|無題)?[\s_\-(]*\d{0,3}\)?", re.IGNORECASE)


def _release_gpu_vram() -> None:
    """在 8GB VRAM 環境串行切換階段（對齊 → 翻譯 → 渲染）時主動釋放顯存。"""
    la_mod = sys.modules.get("lyrics_aligner")
    if la_mod is not None and hasattr(la_mod, "_evict_cuda_models"):
        try:
            la_mod._evict_cuda_models()
        except Exception:
            pass
    gc.collect()
    try:
        import torch

        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:
        pass


def build_default_style_cfg(
    *,
    aspect_ratio: str = "16:9",
    fps: int = 30,
    quality_mode: str = "hq",
    color_theme: str = "cyber_blue_pink",
    wave_style: str = "symmetric_neon",
    particle_style: str = "none",
    enable_gpu: bool = True,
    enable_loudnorm: bool = False,
    enable_subtitles: bool = True,
    preset_path: str = "",
    explicit_overrides: Optional[Dict] = None,
) -> Dict:
    """建立無頭渲染用的完整預設樣式設定，並正規化疊加工作室匯出的風格預設 JSON 或 .dsp.json。"""
    cfg: Dict = {
        "aspect_ratio": aspect_ratio,
        "fps": int(fps),
        "quality_mode": quality_mode,
        "enable_gpu": bool(enable_gpu),
        "wave_color": normalize_color_key(color_theme),
        "wave_style": normalize_wave_style_key(wave_style),
        "particle_style": normalize_particle_style_key(particle_style),
        "bg_motion": "breathe",
        "bg_dim": 25,
        "bg_blur": 0,
        "enable_vignette": True,
        "enable_scrim": True,
        "enable_cd": True,
        "cd_diameter": 200,
        "enable_wave": True,
        "enable_pb": True,
        "enable_subtitles": bool(enable_subtitles),
        "enable_glow": True,
        "enable_kinetic_chorus": True,
        "subtitle_effect": "karaoke_sweep",
        "sub_backdrop": "frosted_pill",
        "font_size": 56 if aspect_ratio == "16:9" else 48,
        "sub_offset_x": 0,
        "sub_offset_y": 0,
        "cd_offset_x": 0,
        "cd_offset_y": 0,
        "pb_offset_x": 0,
        "pb_offset_y": 0,
        "wave_offset_y": 0,
        "custom_font": "",
        "fade_sec": 0.0,
        "ending_effect": "none",
        "enable_loudnorm": bool(enable_loudnorm),
        "enable_letterbox": False,
        "enable_intro_card": False,
        "aligned_lines_cache": [],
    }
    if preset_path:
        cfg = style_cfg_from_preset_dict(load_preset_doc(preset_path), cfg)
        if explicit_overrides:
            cfg.update(explicit_overrides)
        else:
            cfg["enable_gpu"] = bool(enable_gpu)
    return cfg


def _build_cli_style_cfg(args: argparse.Namespace) -> Tuple[Dict, Optional[Dict]]:
    """從 CLI 參數組裝 style_cfg；若有載入 --preset，僅覆寫使用者明確指定的旗標，不洗掉模板原有配色與幀率。"""
    preset_doc: Optional[Dict] = load_preset_doc(args.preset) if getattr(args, "preset", "") else None

    overrides: Dict = {}
    if getattr(args, "aspect", None) is not None:
        overrides["aspect_ratio"] = args.aspect
    if getattr(args, "fps", None) is not None:
        overrides["fps"] = int(args.fps)
    if getattr(args, "fast", False):
        overrides["quality_mode"] = "fast"
    if getattr(args, "cpu", False):
        overrides["enable_gpu"] = False
    if getattr(args, "loudnorm", False):
        overrides["enable_loudnorm"] = True
    if getattr(args, "no_loudnorm", False):
        overrides["enable_loudnorm"] = False
    if getattr(args, "no_subtitles", False):
        overrides["enable_subtitles"] = False
    if getattr(args, "theme", None) is not None:
        overrides["wave_color"] = normalize_color_key(args.theme)
    if getattr(args, "wave", None) is not None:
        overrides["wave_style"] = normalize_wave_style_key(args.wave)
    if getattr(args, "particles", None) is not None:
        overrides["particle_style"] = normalize_particle_style_key(args.particles)
    renderer_choice = str(getattr(args, "renderer", "auto") or "auto").strip().lower()
    if renderer_choice == "remotion":
        overrides["use_remotion_renderer"] = True
    elif renderer_choice == "python":
        overrides["use_remotion_renderer"] = False
    if getattr(args, "remotion_template", None):
        overrides["remotion_template"] = args.remotion_template
    if getattr(args, "remotion_font", None):
        overrides["remotion_font"] = args.remotion_font

    cfg = build_default_style_cfg(
        aspect_ratio=args.aspect or "16:9",
        fps=int(args.fps if args.fps is not None else 30),
        quality_mode="fast" if args.fast else "hq",
        color_theme=args.theme or "cyber_blue_pink",
        wave_style=args.wave or "symmetric_neon",
        particle_style=args.particles or "none",
        enable_gpu=not args.cpu,
        enable_loudnorm=bool(getattr(args, "loudnorm", False) and not args.no_loudnorm),
        enable_subtitles=not args.no_subtitles,
        preset_path=args.preset or "",
        explicit_overrides=overrides if preset_doc else None,
    )
    if renderer_choice == "remotion":
        cfg["use_remotion_renderer"] = True
    elif renderer_choice == "python":
        cfg["use_remotion_renderer"] = False
    if getattr(args, "remotion_template", None):
        cfg["remotion_template"] = args.remotion_template
    if getattr(args, "remotion_font", None):
        cfg["remotion_font"] = args.remotion_font
    cfg["renderer_mode"] = renderer_choice
    return cfg, preset_doc


def _align_options(args: argparse.Namespace, preset_doc: Optional[Dict]) -> Dict:
    """對齊設定：命令列指定 > 模板內儲存的設定 > 工作室預設（中文、large-v3、人聲分離）。"""
    saved = unwrap_preset_settings(preset_doc)
    model = str(args.whisper_model or saved.get("align_model") or "large-v3").split()[0]
    language = args.language or label_to_key("align_lang", saved.get("align_lang"), "zh")
    separate = args.vocal_sep if args.vocal_sep is not None else bool(saved.get("align_vocal_sep", True))
    if args.align and separate and args.vocal_sep is None and not is_demucs_installed():
        separate = False
        print("⚠️ 未安裝 Demucs，這次不做人聲分離。執行「安裝進階套件.bat」後對齊會更準。", file=sys.stderr)
    return {"whisper_model": model, "language": language, "vocal_separation": bool(separate)}


def write_srt_file(subtitles: List[Tuple[float, float, str]], out_path: str) -> str:
    """將 (start, end, text) 陣列寫出為標準 UTF-8 SRT 字幕檔（雙語 || 自動轉上下兩行、防重疊）。"""
    out_p = Path(out_path)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    items = [{"start": float(s_t), "end": float(e_t), "text": str(txt)} for s_t, e_t, txt in subtitles]
    out_p.write_text(format_srt(items), encoding="utf-8")
    return str(out_p)


def _print_json(data) -> None:
    """輸出不是 UTF-8 時（例如導到檔案），非英文字寫成 \\uXXXX：任何編碼都讀得回一樣的內容。"""
    utf8 = (getattr(sys.stdout, "encoding", None) or "utf-8").lower().startswith("utf")
    print(json.dumps(data, ensure_ascii=not utf8, indent=2))


def _read_lyrics_file(path: Optional[str]) -> str:
    if not path or not os.path.isfile(path):
        return ""
    for enc in ("utf-8-sig", "utf-8", "cp950", "gb18030"):
        try:
            return Path(path).read_text(encoding=enc)
        except Exception:
            continue
    return Path(path).read_text(encoding="utf-8", errors="replace")


def render_single_song_pipeline(
    *,
    audio_path: str,
    visual_path: str,
    output_mp4: str,
    lyrics_path: Optional[str] = None,
    cd_cover_path: str = "",
    song_title: str = "",
    align: bool = False,
    detect_missing: bool = False,
    vocal_separation: bool = False,
    whisper_model: str = "large-v3",
    language: str = "auto",
    translate_model: str = "",
    translate_base_url: str = "http://localhost:11434/v1",
    translate_lang: str = "繁體中文（台灣慣用語）",
    translate_bilingual: bool = True,
    auto_theme: bool = False,
    preset_doc: Optional[Dict] = None,
    make_short: bool = False,
    shorts_count: int = 1,
    make_srt: bool = False,
    make_thumb: bool = False,
    make_yt_kit: bool = False,
    yt_kit_model: str = "",
    yt_kit_base_url: str = "http://localhost:11434/v1",
    enable_qc: bool = True,
    max_unmatched: int = 2,
    max_onset_doubts: int = 0,
    allow_ai_lyrics: bool = True,
    pictures: Sequence[str] = (),
    review_dir: str = "",
    register_review_in_library: bool = False,
    review_name: str = "",
    fixed: Optional[Dict] = None,
    style_cfg: Optional[Dict] = None,
    enable_parallel: bool = True,
    quiet: bool = False,
) -> Dict:
    """無頭單曲全流程管線（串行執行各階段，含渲染前自動品管閘門與 .dsp.json 待審分流，8GB VRAM 安全）。

    fixed：有人在工作室修好的待審專案（find_fixed_projects）。歌詞、時間與工作室裡改過的項目都照它，不再對時與翻譯。
    """
    audio_p = Path(audio_path).resolve()
    if not audio_p.is_file():
        raise FileNotFoundError(f"找不到音訊檔：{audio_p}")
    title = song_title.strip() or audio_p.stem
    raw_lyrics = _read_lyrics_file(lyrics_path)
    lyrics_expected = bool(raw_lyrics.strip() or align)
    instrumental = False
    aligned_cache: List[Dict] = []
    unmatched_indices: List[int] = []
    supplemented_indices: List[int] = []
    onset_doubts: List[int] = []
    onset_checked: Optional[bool] = None  # None：時間由歌詞檔指定，或沒有對時，不需要檢查
    lrc_distance = 0.0
    review_notes: List[str] = []
    did_align_or_translate = False
    cfg = dict(style_cfg or build_default_style_cfg())

    if fixed:
        song = fixed["session"]
        if not quiet:
            print(f"[review] 用你在工作室存的專案「{fixed['name']}」，不重新對時", flush=True)
        title = str(song.get("song_title") or "").strip() or title
        raw_lyrics = str(song.get("lyrics_text") or "")
        lyrics_expected = bool(raw_lyrics.strip())
        aligned_cache = list(song.get("aligned_lines_cache") or [])
        unmatched_indices = [int(x) for x in song.get("unmatched_lines") or ()]
        supplemented_indices = [int(x) for x in song.get("supplemented_lines") or ()]
        cd_cover_path = str(song.get("cd_cover_path") or "") or cd_cover_path
        cfg = style_cfg_from_preset_dict({"settings": fixed["changed"]}, cfg)
        preset_doc = {"settings": {**unwrap_preset_settings(preset_doc), **fixed["changed"]}}
        auto_theme = auto_theme and "wave_color" not in fixed["changed"]
        did_align_or_translate = True
        align, translate_model = False, ""

    # 階段 1：選配 AI 對齊＆掃漏詞（若無歌詞檔且開啟 --align，自動進入全曲 AI 人聲聽寫模式；跑完立即釋放 VRAM）
    if align:
        if detect_missing and raw_lyrics.strip():
            raise ValueError("有歌詞時不能同時對齊與掃漏詞，請移除 --detect-missing，完成後另用 AI 補漏詞。")
        eff_detect_missing = not raw_lyrics.strip()
        if not quiet:
            mode_note = "全曲聽寫" if not raw_lyrics.strip() else "強制對齊"
            print(f"[align] 正在執行 AI {mode_note}：{title} (model={whisper_model}, language={language}, 人聲分離={'開' if vocal_separation else '關'})", flush=True)
        import lyrics_aligner

        anchors = []
        timed_lrc = []
        if lyrics_path and Path(lyrics_path).suffix.lower() == ".lrc":
            timed_lrc = lyrics_aligner.timed_lrc_lines(raw_lyrics)
        if lyrics_path and Path(lyrics_path).suffix.lower() == ".srt" and raw_lyrics.strip():
            anchors = lyrics_aligner.parse_any_subtitles(raw_lyrics)
            if not anchors:
                raise ValueError("SRT 沒有有效的時間碼，請先檢查檔案。")
        res = lyrics_aligner.align_lyrics(
            media_path=str(audio_p),
            raw_lyrics="\n".join(t for _, _, t in anchors or timed_lrc) or raw_lyrics,
            model_size=whisper_model,
            language=language,
            vocal_separation=bool(vocal_separation),
            detect_missing=eff_detect_missing,
        )
        if anchors:
            res = lyrics_aligner.anchor_subtitles(res, anchors)
        elif timed_lrc:
            anchors, lrc_distance = lyrics_aligner.lrc_anchors(res, timed_lrc)
            res = lyrics_aligner.anchor_subtitles(res, anchors, check_ends=False)
        elif raw_lyrics.strip():
            onset_checked = bool(vocal_separation)
            if onset_checked:
                onset_doubts = [int(x) for x in (res.get("onset_review_indices") or [])]
            else:
                review_notes.append("沒有分離人聲，這首沒有檢查起唱時間")
        aligned_lines = list(res.get("lines") or [])
        instrumental = eff_detect_missing and not aligned_lines
        if instrumental:
            lyrics_expected = False
            review_notes.append("沒有歌詞檔，AI 也沒聽到人聲，當成純音樂")
        unmatched_indices = [int(x) for x in (res.get("unmatched_indices") or []) if int(x) > 0]
        supplemented_indices = [int(x) for x in (res.get("supplemented_indices") or []) if int(x) > 0]
        if aligned_lines:
            raw_lyrics = lyrics_aligner.format_for_app(aligned_lines)
            did_align_or_translate = True
        aligned_cache = aligned_lines
        _release_gpu_vram()

    # 階段 2：選配本機免費 LLM 防跑版翻譯
    if translate_model and raw_lyrics.strip():
        if not quiet:
            print(f"[translate] 本機免費翻譯中：{title} (model={translate_model})", flush=True)
        raw_lyrics, tr_cnt = translate_lyrics_text(
            raw_lyrics,
            target_lang_label=translate_lang,
            bilingual=translate_bilingual,
            base_url=translate_base_url,
            model=translate_model,
            song_title=title,
        )
        did_align_or_translate = True
        if not quiet:
            print(f"[translate] 完成 {tr_cnt} 句翻譯（時間軸 100% 保留）", flush=True)

    # 解析時間軸字幕與音訊時長
    subtitles = parse_lyrics_with_cache(raw_lyrics, aligned_cache) if raw_lyrics.strip() else []
    shots: List[Dict] = []
    picture_notes: List[str] = []

    @cache
    def song_rhythm() -> Tuple[Dict, float]:
        y_mono, seconds = load_audio_mono_ffmpeg(str(audio_p), sr=22050)
        return analyze_audio_rhythm(y_mono, sr=22050, duration=seconds), seconds

    if fixed:
        cfg.update(session_render_cfg(fixed["session"], float(probe_media_info(str(audio_p)).get("duration") or 0.0)))
        cfg["storyboard_items"] = []
        if fixed["own_pictures"]:
            visual_path, pictures = str(fixed["session"].get("visual_path") or ""), ()
            shots = cfg["storyboard_items"] = fixed["shots"]
    if pictures:
        song_sec = float(probe_media_info(str(audio_p)).get("duration") or 0.0)
        plan = arrange_lyric_pictures(
            pictures, subtitles, song_sec, visual_path if visual_path and os.path.isfile(visual_path) else "",
            title if visual_path and Path(visual_path).stem in (audio_p.stem, title) else "",
            lambda: song_rhythm()[0])
        shots, picture_notes = plan["items"], plan["notes"]
        review_notes += picture_notes
        visual_path = visual_path or plan["background"]
        if shots:
            cfg["storyboard_items"] = shots
        if not quiet:
            by = f"照歌詞排片：{len(pictures)} 個素材，放入 {plan['placed']} 句"
            if shots and not plan["placed"]:
                by = f"照歌曲段落排片：{len(pictures)} 個素材，{len(shots)} 個鏡頭"
            print(f"[pictures] {by}", flush=True)
            for note in picture_notes:
                print(f"   - {note}", flush=True)
    theme_info: Dict = {}
    if auto_theme and visual_path and os.path.isfile(visual_path):
        cfg, theme_info = apply_auto_theme_to_style_cfg(cfg, visual_path)
        if not quiet and theme_info.get("theme_label"):
            print(f"[theme] 依背景自動配對主題色：{theme_info['theme_label']} ({theme_info.get('theme_key')})", flush=True)
    cfg["aligned_lines_cache"] = aligned_cache

    short_ranges: List[Tuple[float, float, str]] = []
    short_visuals: Dict[int, str] = {}
    short_cfg = short_style_cfg_from_preset_dict(cfg, preset_doc)
    short_cfg["enable_prelude"] = False
    cfg["enable_short_cta"] = False  # Only the shorts have it.
    if make_short:
        rhythm, dur_sec = song_rhythm()
        n_shorts = max(1, int(shorts_count or 1))
        if n_shorts == 1:
            s0, s1 = suggest_short_chorus_range(rhythm, duration=dur_sec)
            short_ranges = [(s0, s1, "副歌精華")]
        else:
            short_ranges = suggest_multi_short_ranges(rhythm, duration=dur_sec, count=n_shorts)
    else:
        dur_sec = float(probe_media_info(str(audio_p)).get("duration") or 0.0)

    main_span: Tuple[float, Optional[float]] = (0.0, None)
    problems: List[str] = []
    if fixed:
        own_ranges = fixed_short_ranges(fixed, dur_sec) if make_short else []
        if own_ranges:
            short_ranges = [r[:3] for r in own_ranges]
            short_visuals = {n: r[3] for n, r in enumerate(own_ranges, start=1) if r[3]}
        try:
            main_span = fixed_main_range(fixed, dur_sec)
        except ValueError as exc:
            problems.append(f"[main_range] {exc}")
        lost = missing_files(fixed)
        if lost:
            problems.append(f"[project_files_missing] 專案用到的檔案不見了：{'、'.join(lost)}")
        if supplemented_indices and not allow_ai_lyrics:
            problems.append(f"[ai_lines_unchecked] 還有 {len(supplemented_indices)} 句 AI 補詞（青綠字）沒有確認。")

    out_mp4_p = Path(output_mp4).resolve()
    out_mp4_p.parent.mkdir(parents=True, exist_ok=True)
    outputs: Dict[str, object] = {
        "status": "ok",
        "title": title,
        "duration": round(float(dur_sec), 2),
        "main_mp4": None,
        "short_mp4": None,
        "short_mp4s": [],
        "srt": None,
        "subtitle_count": len(subtitles),
        "shot_count": len(shots),
        "picture_notes": picture_notes,
        "picture_report": None,
        "onset_checked": onset_checked,
        "instrumental": instrumental,
        "aligned_lrc": None,
        "thumbnail": None,
        "short_thumbnail": None,
        "youtube_kit_txt": None,
        "youtube_kit_json": None,
        "review_dsp_path": None,
        "qc_report_path": None,
        "qc": None,
        "fixed_project": fixed["path"] if fixed else None,
    }

    # 階段 2.5：渲染前自動品管閘門（未過關自動匯出 .dsp.json 進 needs_review/，不浪費算力渲染錯軸廢片）
    if enable_qc:
        primary_short_range = (short_ranges[0][0], short_ranges[0][1]) if short_ranges else (0.0, min(30.0, dur_sec))
        qc_res = evaluate_headless_qc(
            audio_path=str(audio_p),
            visual_path=visual_path,
            audio_duration=dur_sec,
            raw_lyrics=raw_lyrics,
            subtitles=subtitles,
            unmatched_indices=unmatched_indices,
            style_cfg=cfg,
            lyrics_expected=lyrics_expected and bool(cfg.get("enable_subtitles", True) or make_srt),
            include_short=make_short,
            short_range=primary_short_range,
            short_cfg=short_cfg,
            max_unmatched=max_unmatched,
            onset_doubts=onset_doubts,
            max_onset_doubts=max_onset_doubts,
            ai_lines=0 if fixed else len(supplemented_indices),
            allow_ai_lyrics=allow_ai_lyrics,
        )
        if lrc_distance > 0.5:
            qc_res["passed"] = False
            qc_res["blocking_reasons"].append(
                f"[lrc_times_off] LRC 的時間跟人聲普遍差 {lrc_distance:.1f} 秒，可能是別的版本。"
                "想讓 AI 重新對時，把 .lrc 改成 .txt 再跑一次。")
        if fixed:
            qc_res["ai_line_count"] = len(supplemented_indices)
            qc_res["blocking_reasons"] += problems
            qc_res["passed"] = not qc_res["blocking_reasons"]
        qc_res["warnings"] += review_notes
        outputs["qc"] = qc_res
        if not qc_res["passed"] and fixed:
            outputs["status"] = "needs_review"
            if not quiet:
                print(f"⚠️ 《{title}》的專案還不能出片，請在工作室處理完再存一次：", flush=True)
                for r_line in qc_res["blocking_reasons"]:
                    print(f"   - {r_line}", flush=True)
            return outputs
        if not qc_res["passed"]:
            eff_review_dir = review_dir.strip() if review_dir else str(out_mp4_p.parent / "needs_review")
            dsp_p, rep_p = export_review_project_dsp(
                review_dir=eff_review_dir,
                song_title=title,
                audio_path=str(audio_p),
                visual_path=visual_path,
                cd_cover_path=cd_cover_path,
                lyrics_text=raw_lyrics,
                aligned_lines_cache=aligned_cache,
                unmatched_indices=[*unmatched_indices, *onset_doubts],  # 都標紅，打開後能逐句跳過去聽
                supplemented_indices=supplemented_indices,
                style_cfg=cfg,
                raw_preset_doc=preset_doc,
                qc_result=qc_res,
                register_in_library=register_review_in_library,
                file_stem=review_name,
                storyboard_items=shots,
                media_paths=pictures,
                short_cfg=short_cfg,
                short_ranges=short_ranges,
                review_source=review_source(str(audio_p), lyrics_path or ""),
            )
            outputs["status"] = "needs_review"
            outputs["review_dsp_path"] = dsp_p
            outputs["qc_report_path"] = rep_p
            if not quiet:
                print(f"⚠️ [QC 攔截] 《{title}》未通過自動品管，已轉存待審專案：{dsp_p}", flush=True)
                for r_line in qc_res.get("blocking_reasons") or []:
                    print(f"   - {r_line}", flush=True)
            _release_gpu_vram()
            return outputs

    # 照歌詞排片有需要人看的地方才留紀錄
    picture_report = out_mp4_p.with_name(f"{out_mp4_p.stem}_排片待確認.txt")
    if picture_notes:
        picture_report.write_text("\n".join([f"{title}：照歌詞排片，請確認以下項目", "", *picture_notes]) + "\n", encoding="utf-8")
        outputs["picture_report"] = str(picture_report)
    else:
        picture_report.unlink(missing_ok=True)

    span_args: Dict[str, float] = {}
    out_subtitles, out_sec = subtitles, float(dur_sec)
    if main_span != (0.0, None):  # 主片裁過頭尾：字幕檔與文案的時間都從裁切後的開頭算起
        begin, end = main_span[0], main_span[1] or float(dur_sec)
        span_args = {"start_sec": begin, "end_sec": end}
        out_subtitles, out_sec = slice_subtitles_and_words(subtitles, {}, begin, end)[0], end - begin
        raw_lyrics = "\n".join(f"[{clock_text(s)}]{t}" for s, _, t in out_subtitles)
        outputs["duration"] = round(out_sec, 2)

    # 保存對齊／翻譯後的時間戳歌詞檔，方便後續留存或人工微調
    if did_align_or_translate and raw_lyrics.strip():
        lrc_saved_p = out_mp4_p.with_suffix(".lrc")
        lrc_saved_p.write_text(raw_lyrics, encoding="utf-8")
        outputs["aligned_lrc"] = str(lrc_saved_p)

    def _prog(pct: float, msg: str, _color: str = ""):
        if not quiet and int(pct) % 20 == 0:
            print(f"  [{pct:5.1f}%] {msg}", flush=True)

    resolved_vis = str(Path(visual_path).resolve()) if visual_path and os.path.exists(visual_path) else ""
    resolved_cd = str(Path(cd_cover_path).resolve()) if cd_cover_path and os.path.exists(cd_cover_path) else ""

    # 階段 3：渲染 16:9 主片（若啟用 Remotion 商業排版引擎則改走 Remotion）
    def _should_use_remotion(target_cfg: Dict) -> bool:
        if not target_cfg.get("use_remotion_renderer"):
            return False
        from core.remotion_bridge import is_remotion_available

        if is_remotion_available():
            return True
        if str(target_cfg.get("renderer_mode", "auto")) == "remotion":
            raise RuntimeError("已指定 --renderer remotion，但本機 Remotion 環境尚未就緒（請檢查 remotion_renderer/node_modules）。")
        if not quiet:
            print("[remotion] 本機 Remotion 尚未就緒，自動退回 Python 引擎渲染。", flush=True)
        return False

    def _with_remotion_dims(target_cfg: Dict) -> Dict:
        c = dict(target_cfg)
        ar = normalize_aspect_key(c.get("aspect_ratio", "16:9"))
        if ar == "9:16":
            c.setdefault("width", 1080)
            c.setdefault("height", 1920)
        else:
            c.setdefault("width", 1920)
            c.setdefault("height", 1080)
        return c

    mix: Optional[Dict] = None
    if fixed:
        mix = {**(fixed["changed"].get("audio_mix") or {}), "sfx": list(fixed["session"].get("sfx_items") or [])}
        cfg["prelude_source"] = str(audio_p)

    def _make(render, **call) -> str:
        """算一支影片；專案調過混音或放了音效時，換成混好的聲音。"""
        mixed = mix_to_temp_wav(str(audio_p), mix, visual_path, _prog) if mix else None
        try:
            return render(audio_path=mixed or str(audio_p), **call)
        finally:
            if mixed:
                Path(mixed).unlink(missing_ok=True)

    if not quiet:
        print(f"[render] 開始渲染主片：{out_mp4_p.name}", flush=True)
    if _should_use_remotion(cfg):
        from core.remotion_bridge import render_mv_with_remotion

        main_mp4 = _make(
            render_mv_with_remotion,
            visual_path=resolved_vis,
            song_title=title,
            full_subtitles=subtitles,
            style_cfg=_with_remotion_dims(cfg),
            output_path=str(out_mp4_p),
            progress_callback=lambda msg, pct: _prog(float(pct), msg),
            **span_args,
        )
    else:
        main_mp4 = _make(
            render_mv_video,
            visual_path=resolved_vis,
            cd_cover_path=resolved_cd,
            song_title=title,
            full_subtitles=subtitles,
            style_cfg=cfg,
            output_path=str(out_mp4_p),
            progress_callback=_prog,
            enable_parallel=enable_parallel,
            **span_args,
        )
    outputs["main_mp4"] = str(main_mp4)

    # 階段 4：選配 9:16 自動副歌短片（支援單支或多支不重疊精華段）
    preset_settings = unwrap_preset_settings(preset_doc)
    preset_short_vis = str(preset_settings.get("short_visual_path") or "").strip()
    resolved_short_vis = (
        str(Path(preset_short_vis).resolve())
        if preset_short_vis and os.path.exists(preset_short_vis)
        else resolved_vis
    )
    if resolved_short_vis != resolved_vis:
        short_cfg["storyboard_items"] = []  # 模板指定了短片專用背景

    short_mp4_list: List[str] = []
    if make_short and short_ranges:
        for idx_s, (s0, s1, _s_lbl) in enumerate(short_ranges, start=1):
            suffix_name = f"{out_mp4_p.stem}_shorts.mp4" if idx_s == 1 else f"{out_mp4_p.stem}_shorts_{idx_s}.mp4"
            short_out = out_mp4_p.with_name(suffix_name)
            clip_vis = short_visuals.get(idx_s) or resolved_short_vis
            clip_cfg = {**short_cfg, "storyboard_items": []} if idx_s in short_visuals else short_cfg
            if not quiet:
                print(f"[short #{idx_s}] 渲染 9:16 副歌短片 ({s0:.1f}s - {s1:.1f}s)：{short_out.name}", flush=True)
            if _should_use_remotion(clip_cfg):
                from core.remotion_bridge import render_mv_with_remotion

                short_mp4 = _make(
                    render_mv_with_remotion,
                    visual_path=clip_vis,
                    song_title=title,
                    full_subtitles=subtitles,
                    style_cfg=_with_remotion_dims(clip_cfg),
                    output_path=str(short_out),
                    start_sec=s0,
                    end_sec=s1,
                    progress_callback=lambda msg, pct: _prog(float(pct), msg),
                )
            else:
                short_mp4 = _make(
                    render_mv_video,
                    visual_path=clip_vis,
                    cd_cover_path=resolved_cd,
                    song_title=title,
                    full_subtitles=subtitles,
                    style_cfg=clip_cfg,
                    output_path=str(short_out),
                    start_sec=s0,
                    end_sec=s1,
                    stage_label=f"9:16 短片 #{idx_s}",
                    progress_callback=_prog,
                    enable_parallel=False,
                )
            short_mp4_list.append(str(short_mp4))
        outputs["short_mp4"] = short_mp4_list[0]
        outputs["short_mp4s"] = short_mp4_list

    # 階段 5：選配 .srt 與 1280×720 YouTube 縮圖
    if make_srt and subtitles:
        srt_out = out_mp4_p.with_suffix(".srt")
        outputs["srt"] = write_srt_file(out_subtitles, str(srt_out))
        for idx_s, sh_mp4 in enumerate(short_mp4_list):
            s0, s1, _ = short_ranges[idx_s]
            short_subs, _ = slice_subtitles_and_words(subtitles, {}, s0, s1)
            if short_subs:
                short_srt_out = Path(sh_mp4).with_suffix(".srt")
                sh_srt_written = write_srt_file(short_subs, str(short_srt_out))
                if idx_s == 0:
                    outputs["short_srt"] = sh_srt_written

    # 縮圖怎麼畫的也記進帳本，之後少了縮圖或才要縮圖時，不必重做影片
    look = {"song_title": title, "color_key": str(cfg.get("wave_color", "cyber_blue_pink"))}
    recipe = {"thumbnail": {**look, "visual_path": resolved_vis,
                            "output_path": str(out_mp4_p.with_name(f"{out_mp4_p.stem}_thumb.jpg"))}}
    if outputs.get("short_mp4"):
        recipe["short_thumbnail"] = {**look, "visual_path": resolved_short_vis, "width": 720, "height": 1280,
                                     "output_path": str(out_mp4_p.with_name(f"{out_mp4_p.stem}_shorts_cover.jpg"))}
    outputs["thumbnail_recipe"] = recipe
    if make_thumb:
        draw_missing_thumbnails(outputs)

    # 階段 6：選配本機待人工審核 YouTube 上架文案包（純檔案輸出，絕不自動連網上傳 YT）
    if make_yt_kit:
        primary_sr = (short_ranges[0][0], short_ranges[0][1]) if short_ranges else None
        checklist = {
            "16:9 主影片 (MP4)": str(outputs.get("main_mp4") or ""),
            "主片 CC 字幕 (.srt)": str(outputs.get("srt") or ""),
            "1280x720 橫式縮圖 (.jpg)": str(outputs.get("thumbnail") or ""),
            "9:16 Shorts 短片 (MP4)": ", ".join(short_mp4_list) if short_mp4_list else "",
            "720x1280 直式封面 (.jpg)": str(outputs.get("short_thumbnail") or ""),
        }
        kit_txt, kit_json, _ = write_song_youtube_kit_files(
            base_output_mp4=str(out_mp4_p),
            song_title=title,
            lyrics_text=raw_lyrics,
            duration=out_sec,
            short_range=primary_sr,
            llm_model=yt_kit_model,
            llm_base_url=yt_kit_base_url,
            files_checklist=checklist,
        )
        outputs["youtube_kit_txt"] = kit_txt
        outputs["youtube_kit_json"] = kit_json

    _release_gpu_vram()
    return outputs


def draw_missing_thumbnails(entry: Dict) -> List[str]:
    """照記下的畫法補上不存在的縮圖，回傳補了哪些。"""
    missing = [k for k in entry["thumbnail_recipe"] if not os.path.isfile(str(entry.get(k) or ""))]
    for key in missing:
        entry[key] = generate_youtube_thumbnail(**entry["thumbnail_recipe"][key])
    return missing


def discover_batch_songs(input_dir: str, default_bg: str = "", skipped: Optional[List[str]] = None) -> List[Dict]:
    """掃描資料夾內所有音訊檔，自動依同名配對歌詞檔、背景圖／影片與照歌詞命名的圖片。

    每首歌也可以自己一個子資料夾：裡面剛好一個音檔時就算一首歌，同名的 mp3 和 wav 也算同一首。
    skipped：收集因為有好幾首歌而略過的資料夾名稱。
    """
    root = Path(input_dir).resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"找不到輸入資料夾：{root}")

    def _songs_in(folder: Path) -> List[Path]:
        return [p for p in sorted(folder.iterdir())
                if p.is_file() and p.suffix.lower() in AUDIO_EXTS and not p.name.startswith((".", "~"))]

    songs = [(p, False) for p in _songs_in(root)]
    companions = {n.casefold() for p, _ in songs for n in (p.stem, p.stem + "_圖片")}
    for folder in sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith(".")):
        inside = [] if folder.name.casefold() in companions else _songs_in(folder)
        if len({p.stem.casefold() for p in inside}) == 1:  # 同一首的不同格式，取音質最好的
            songs.append((min(inside, key=lambda p: LOSSLESS_FIRST.index(p.suffix.lower())), True))
        elif inside:
            if skipped is not None:
                skipped.append(folder.name)
            print(f"⚠️ 略過資料夾「{folder.name}」：裡面有 {len(inside)} 個不同的音檔，一個資料夾只能放一首歌。", file=sys.stderr)
    stems = [p.stem.casefold() for p, _ in songs]

    jobs: List[Dict] = []
    used_names = set()
    for f, own_folder in songs:
        stem, home = f.stem, f.parent
        # 音檔名稱看不出歌名，或好幾個資料夾都用同一個名稱時，歌名用資料夾的
        plain = own_folder and (PLAIN_NAME.fullmatch(stem) or stems.count(stem.casefold()) > 1)
        title = home.name if plain else stem
        # 配對同名歌詞；自己一個資料夾時，唯一的歌詞檔不必同名
        lrc_match = ""
        for ext in LYRICS_EXTS:
            cand = home / f"{stem}{ext}"
            if cand.is_file():
                lrc_match = str(cand)
                break
        if own_folder and not lrc_match:
            texts = [p for p in home.iterdir() if p.is_file() and p.suffix.lower() in LYRICS_EXTS]
            if len(texts) == 1:
                lrc_match = str(texts[0])
        # 配對同名背景視覺
        vis_match = default_bg
        for cand in (home / f"{n}{ext}" for n in dict.fromkeys((stem, title)) for ext in sorted(VISUAL_EXTS)):
            if cand.is_file():
                vis_match = str(cand)
                break
        # 同名不同格式（歌.mp3、歌.wav）各自輸出，第二首起在檔名加上格式
        name, number = title, 1
        while clean_filename(name).lower() in used_names:
            number += 1
            name = f"{title} ({f.suffix[1:].lower()}{'' if number == 2 else f' {number - 1}'})"
        used_names.add(clean_filename(name).lower())
        jobs.append({
            "title": title,
            "name": name,
            "audio": str(f),
            "lyrics": lrc_match,
            "visual": vis_match,
            "pictures": find_lyric_pictures(str(f), own_folder, title),
        })
    return jobs


def _cmd_render(args: argparse.Namespace) -> int:
    cfg, preset_doc = _build_cli_style_cfg(args)
    align_opts = _align_options(args, preset_doc)
    res = render_single_song_pipeline(
        audio_path=args.audio,
        visual_path=args.bg or "",
        output_mp4=args.out,
        lyrics_path=args.lyrics,
        cd_cover_path=args.cd or "",
        song_title=args.title or "",
        align=args.align,
        detect_missing=args.detect_missing,
        **align_opts,
        translate_model=args.translate_model or "",
        translate_base_url=args.translate_url,
        translate_lang=args.translate_lang,
        translate_bilingual=not args.monolingual,
        auto_theme=args.auto_theme,
        preset_doc=preset_doc,
        make_short=args.short,
        shorts_count=args.shorts_count,
        make_srt=args.srt,
        make_thumb=args.thumb,
        make_yt_kit=args.yt_kit,
        yt_kit_model=args.yt_kit_model or "",
        yt_kit_base_url=args.translate_url,
        enable_qc=not args.skip_qc,
        max_unmatched=args.max_unmatched,
        max_onset_doubts=args.max_onset_doubts,
        review_dir=args.review_dir or "",
        register_review_in_library=args.register_review,
        style_cfg=cfg,
        enable_parallel=not args.no_parallel,
        quiet=args.json,
    )
    if args.json:
        _print_json(res)
    else:
        if res.get("status") == "needs_review":
            print(f"⚠️ 品管攔截（已輸出待審專案）：{res.get('review_dsp_path')}", file=sys.stderr)
        else:
            print(f"✅ 完成：{res['main_mp4']}")
    return 0 if res.get("status") == "ok" else 2


def _cmd_translate(args: argparse.Namespace) -> int:
    raw = _read_lyrics_file(args.input)
    if not raw.strip():
        raise ValueError(f"輸入歌詞檔為空或不存在：{args.input}")
    out_txt, cnt = translate_lyrics_text(
        raw,
        target_lang_label=args.lang,
        bilingual=not args.monolingual,
        base_url=args.base_url,
        model=args.model,
        song_title=args.title or Path(args.input).stem,
        chunk_size=args.chunk_size,
        progress_callback=(None if args.json else lambda m: print(m, flush=True)),
    )
    out_p = Path(args.output).resolve()
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_text(out_txt, encoding="utf-8")
    payload = {"input": str(Path(args.input).resolve()), "output": str(out_p), "translated_lines": cnt}
    if args.json:
        _print_json(payload)
    else:
        print(f"✅ 本機免費翻譯完成（{cnt} 句）：{out_p}")
    return 0


def _cmd_batch(args: argparse.Namespace) -> int:
    if args.watch is not None and args.json:
        raise PresetError("--watch 會一直執行，不能和 --json 一起用。")
    if not Path(args.input_dir).is_dir():
        raise FileNotFoundError(f"找不到輸入資料夾：{args.input_dir}")
    _build_cli_style_cfg(args)  # 模板有問題時，先停下來，不留下空的輸出資料夾
    out_dir = Path(args.output_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    with only_one(str(out_dir)):
        if args.watch is None:
            with keep_awake():
                return _batch_round(args)
        folder = FolderWatch(args.input_dir, str(out_dir), [args.review_dir or str(out_dir / "needs_review")])
        told: Dict[str, str] = {}  # 這次已經看過、還在等人處理的歌，不必每一輪都重新對時
        try:
            while True:
                before = folder.state()  # 製作途中放進來的，下一輪接著做
                with keep_awake():
                    _batch_round(args, told)
                args.force = False
                print(f"\n👀 監控中：{args.input_dir}　放入歌曲或修好待審專案就會自動製作。按 Ctrl+C 結束。", flush=True)
                folder.wait(before, max(1, args.watch), time.sleep)
        except KeyboardInterrupt:
            print("\n已停止監控。做到一半的歌下次會重新做，做好的不受影響。", flush=True)
            return 0


def _batch_round(args: argparse.Namespace, told: Optional[Dict[str, str]] = None) -> int:
    """跑完整個資料夾一次。told：監控時記住哪些歌還在等人處理（歌名 → 指紋）。"""
    cfg, preset_doc = _build_cli_style_cfg(args)
    align_opts = _align_options(args, preset_doc)
    skipped: List[str] = []
    jobs = discover_batch_songs(args.input_dir, default_bg=args.default_bg or "", skipped=skipped)
    out_dir = Path(args.output_dir).resolve()

    manifest_path = str(out_dir / "batch_manifest.json")
    manifest = load_batch_manifest(manifest_path)

    style_sig_dict = {k: v for k, v in cfg.items() if k != "aligned_lines_cache"}
    opts_sig = {
        "align": bool(args.align),
        "detect_missing": bool(args.detect_missing),
        "translate_model": str(args.translate_model or ""),
        "translate_lang": str(args.translate_lang),
        "bilingual": not bool(args.monolingual),
        "auto_theme": bool(args.auto_theme),
        "short": bool(args.short),
        "shorts_count": int(args.shorts_count),
        "style": style_sig_dict,
    }
    # 舊版帳本的指紋沒有語言與短片設定。使用者沒有另外指定語言時仍認得，免得改了預設值就整批重算。
    legacy_sig = None if args.language else {
        **opts_sig, "vocal_sep": bool(args.vocal_sep), "whisper_model": args.whisper_model or "large-v3-turbo"}
    opts_sig["align_options"] = align_opts if args.align else None
    if args.short:
        short_cfg = short_style_cfg_from_preset_dict(cfg, preset_doc)
        opts_sig["short_style"] = {k: v for k, v in short_cfg.items() if k != "aligned_lines_cache"}
        opts_sig["short_visual"] = str(unwrap_preset_settings(preset_doc).get("short_visual_path") or "")

    review_dir = args.review_dir or str(out_dir / "needs_review")
    fixed_dir = out_dir / "fixed_projects"  # 出片用過的專案留一份：之後在專案庫刪掉，也不必重新修
    fixed_projects = {} if args.ignore_reviews else find_fixed_projects([review_dir, str(fixed_dir)])

    results: List[Dict] = []
    green_clip_paths: List[str] = []

    for idx, job in enumerate(jobs, start=1):
        title, name = job["title"], job["name"]
        if not args.json:
            print(f"\n=== [{idx}/{len(jobs)}] {name} ===", flush=True)

        fixed = fixed_projects.get(review_source(job["audio"], job["lyrics"])) if fixed_projects else None
        style_files = referenced_files(opts_sig, fixed["changed"] if fixed else None)

        def _fingerprint(signature, style_files=style_files):
            return compute_job_fingerprint(
                audio_path=job["audio"],
                lyrics_path=job["lyrics"] or "",
                visual_path=job["visual"] or "",
                options_signature={**signature, "fixed": fixed["digest"]} if fixed else signature,
                pictures=[*job["pictures"], *(fixed["files"] if fixed else ()), *style_files],
            )

        fp = _fingerprint(opts_sig)
        prev_entry = manifest["items"].get(name)
        # 舊帳本沒有 clip_marks，指紋也沒有算進設定裡的檔案
        if prev_entry and "clip_marks" not in prev_entry and older_than_video(prev_entry, style_files) and (
                prev_entry.get("fingerprint") in [_fingerprint(sig, ()) for sig in (opts_sig, legacy_sig) if sig]):
            prev_entry["fingerprint"] = fp
            save_batch_manifest(manifest_path, manifest)
        recipe = (prev_entry or {}).get("thumbnail_recipe")
        if not args.force and can_skip_cached_job(
            prev_entry,
            expected_fingerprint=fp,
            has_lyrics=bool(job["lyrics"]),
            require_short=bool(args.short),
            require_srt=bool(args.srt),
            require_thumb=bool(args.thumb) and not recipe,  # 有畫法的，下面單獨補
            require_yt_kit=bool(args.yt_kit),
        ) and qc_still_satisfied(prev_entry, enable_qc=not args.skip_qc, max_unmatched=args.max_unmatched,
                               max_onset_doubts=args.max_onset_doubts, allow_ai_lyrics=args.allow_ai_lyrics,
                               has_lyrics=bool(job["lyrics"])):
            if not args.json:
                print(f"⏭ 已完成且素材未異動，由斷點帳本秒跳過：{prev_entry.get('main_mp4')}", flush=True)
            if args.thumb and recipe:
                try:
                    if draw_missing_thumbnails(prev_entry):
                        save_batch_manifest(manifest_path, manifest)
                        if not args.json:
                            print("🖼 只補做縮圖，影片沿用原本的", flush=True)
                except Exception:  # 影片沒問題，縮圖下次再補
                    logger.exception("補做縮圖失敗：%s", title)
                    print(f"⚠️ 縮圖沒有補成功，影片不受影響：{title}", file=sys.stderr)
            cached_res = {**prev_entry, "status": "skipped_cached"}
            results.append(cached_res)
            if prev_entry.get("main_mp4"):
                green_clip_paths.append(str(prev_entry["main_mp4"]))
            continue

        if told and told.get(name) == fp and prev_entry and prev_entry.get("status") == "needs_review":
            if not args.json:
                print("⏸ 還在等你處理，這一輪先不重做", flush=True)
            results.append(prev_entry)
            continue

        out_mp4 = out_dir / f"{clean_filename(name)}_MV.mp4"
        try:
            res = render_single_song_pipeline(
                audio_path=job["audio"],
                visual_path=job["visual"],
                output_mp4=str(out_mp4),
                lyrics_path=job["lyrics"] or None,
                song_title=title,
                align=args.align,
                detect_missing=args.detect_missing,
                **align_opts,
                translate_model=args.translate_model or "",
                translate_base_url=args.translate_url,
                translate_lang=args.translate_lang,
                translate_bilingual=not args.monolingual,
                auto_theme=args.auto_theme,
                preset_doc=preset_doc,
                make_short=args.short,
                shorts_count=args.shorts_count,
                make_srt=args.srt,
                make_thumb=args.thumb,
                make_yt_kit=args.yt_kit,
                yt_kit_model=args.yt_kit_model or "",
                yt_kit_base_url=args.translate_url,
                enable_qc=not args.skip_qc,
                max_unmatched=args.max_unmatched,
                max_onset_doubts=args.max_onset_doubts,
                allow_ai_lyrics=args.allow_ai_lyrics,
                pictures=job["pictures"],
                review_dir=review_dir,
                register_review_in_library=args.register_review,
                review_name=name,
                fixed=fixed,
                style_cfg=cfg,
                enable_parallel=not args.no_parallel,
                quiet=args.json,
            )
            entry_to_save = {**res, "fingerprint": fp}
            if fixed and res.get("status") != "ok":  # 待審檔還是上次那一份
                entry_to_save.update({k: prev_entry[k] for k in ("review_dsp_path", "qc_report_path") if (prev_entry or {}).get(k)})
            if res.get("status") == "ok":
                entry_to_save["main_mark"] = clip_mark(str(res.get("main_mp4") or ""))
                entry_to_save["clip_marks"] = [clip_mark(str(p)) for p in res.get("short_mp4s") or []]
            else:
                entry_to_save["outdated_mark"] = outdated_clip_mark(prev_entry)
            manifest["items"][name] = entry_to_save
            save_batch_manifest(manifest_path, manifest)
            results.append(res)
            if told is not None:
                told[name] = fp
            if res.get("status") == "ok":
                discard_review_project(prev_entry)
                if fixed and Path(fixed["path"]).parent != fixed_dir:
                    try:
                        fixed_dir.mkdir(exist_ok=True)
                        shutil.copy2(fixed["path"], fixed_dir / f"{clean_filename(name)}.dsp.json")
                    except OSError:  # 影片已經做好，少這一份只影響之後刪掉專案的情況
                        logger.warning("無法保留出片用的專案：%s", fixed["path"], exc_info=True)
            if res.get("status") == "ok" and res.get("main_mp4"):
                green_clip_paths.append(str(res["main_mp4"]))
        except Exception as exc:
            logger.exception("批次任務失敗：%s", title)
            err_entry = {"status": "error", "title": title, "error": str(exc), "fingerprint": fp,
                         "outdated_mark": outdated_clip_mark(prev_entry),
                         **{k: prev_entry[k] for k in ("review_dsp_path", "qc_report_path") if (prev_entry or {}).get(k)}}
            manifest["items"][name] = err_entry
            save_batch_manifest(manifest_path, manifest)
            results.append(err_entry)
            if not args.json:
                print(f"❌ 失敗 ({title})：{exc}", file=sys.stderr)

    compilation_res: Optional[Dict] = None
    comp_title = (args.compile_title or f"{Path(args.input_dir).resolve().name}_精選合輯").strip()
    comp_out_p = out_dir / f"{clean_filename(comp_title)}.mp4"
    nothing_new = told is not None and comp_out_p.is_file() and not any(r.get("status") == "ok" for r in results)
    if args.auto_compile and not nothing_new and len(green_clip_paths) >= max(1, int(args.compile_min_tracks)):
        if not args.json:
            print(f"\n🎬 [auto-compile] 正在組裝 {len(green_clip_paths)} 首綠燈單曲為長合輯：{comp_out_p.name}", flush=True)
        try:
            compilation_res = compile_mv_collection(
                clip_paths=green_clip_paths,
                output_mp4=str(comp_out_p),
                compilation_title=comp_title,
                transition_mode=args.compile_transition,
                transition_sec=args.compile_transition_sec,
                enable_loudnorm=bool(getattr(args, "loudnorm", False) and not args.no_loudnorm),
                use_gpu=not args.cpu,
                make_thumb=args.thumb,
                color_key=str(cfg.get("wave_color", "cyber_blue_pink")),
                make_yt_kit=True,
                quiet=args.json,
            )
            if str(comp_out_p) not in manifest["compilations"]:
                manifest["compilations"].append(str(comp_out_p))
                save_batch_manifest(manifest_path, manifest)
        except Exception as exc:
            logger.exception("自動組裝合輯失敗")
            compilation_res = {"status": "error", "error": str(exc)}
            if not args.json:
                print(f"❌ 合輯組裝失敗：{exc}", file=sys.stderr)

    ok_like = ("ok", "skipped_cached")
    all_passed = not skipped and all(r.get("status") in ok_like for r in results) and (
        compilation_res is None or compilation_res.get("status") != "error"
    )

    summary_path = write_summary(str(out_dir), results, skipped)
    if args.json:
        _print_json(
            {
                "total": len(jobs),
                "manifest_path": manifest_path,
                "results": results,
                "skipped_folders": skipped,
                "compilation": compilation_res,
            }
        )
    else:
        ok_cnt = sum(1 for r in results if r.get("status") in ok_like)
        waiting = [r["title"] for r in results if r.get("status") == "needs_review" and r.get("fixed_project")]
        rev_cnt = sum(1 for r in results if r.get("status") == "needs_review")
        err_cnt = sum(1 for r in results if r.get("status") == "error")
        print(f"\n🏁 批次產線結束：完成 {ok_cnt}/{len(jobs)}（待審分流 {rev_cnt} 首、錯誤 {err_cnt} 首）")
        if skipped:
            print(f"⚠️ 沒有製作的資料夾（裡面有好幾首歌）：{'、'.join(skipped)}")
        done = [r for r in results if r.get("status") in ok_like]
        unchecked = [r["title"] for r in done if r.get("onset_checked") is False]
        if unchecked:
            print(f"⚠️ 沒有分離人聲，這些歌沒有檢查起唱時間，請自己聽過：{'、'.join(unchecked)}")
        wordless = [r["title"] for r in done if r.get("instrumental")]
        if wordless:
            print(f"🎵 沒有歌詞檔，AI 也沒聽到人聲，當成純音樂出片：{'、'.join(wordless)}")
        used = [r["title"] for r in done if r.get("fixed_project")]
        if used:
            print(f"🛠 用你在工作室修好的專案出片：{'、'.join(used)}")
        if waiting:
            print(f"⚠️ 你存的專案還有地方沒處理完，這次沒有出片：{'、'.join(waiting)}")
        if rev_cnt > len(waiting):
            library = "。在工作室的「專案庫」修好並存檔，重跑批次就會用它出片" if args.register_review else ""
            print(f"📝 未通過品管的歌曲已存入：{review_dir}{library}")
        noted = [r["title"] for r in results if r.get("picture_report")]
        if noted:
            print(f"🖼 排片有項目要確認，請看同名的「_排片待確認.txt」：{'、'.join(noted)}")
        if compilation_res and compilation_res.get("output_path"):
            print(f"🎬 合輯已產出：{compilation_res['output_path']}")
        if summary_path:
            print(f"📋 總結：{summary_path}")
    return 0 if all_passed else 1


def _cmd_compile(args: argparse.Namespace) -> int:
    out_p = Path(args.out).resolve()
    clip_paths: List[str] = []
    if args.inputs:
        clip_paths.extend(str(Path(p).resolve()) for p in args.inputs)
    if args.input_dir:
        discovered = discover_compilation_clips(args.input_dir, exclude_paths=[str(out_p)])
        held = [os.path.basename(p) for p in held_back_clips(args.input_dir)]
        if held:
            print(f"⚠️ 沒有放進合輯（歌曲待審或失敗，這是之前的舊影片）：{'、'.join(held)}", file=sys.stderr)
        for dp in discovered:
            if dp not in clip_paths:
                clip_paths.append(dp)
    if not clip_paths:
        raise ValueError("請透過 --inputs 或 --input-dir 指定至少 1 支要合成合輯的 MV 檔案。")

    res = compile_mv_collection(
        clip_paths=clip_paths,
        output_mp4=str(out_p),
        compilation_title=args.title or out_p.stem,
        transition_mode=args.transition,
        transition_sec=args.transition_sec,
        enable_loudnorm=args.loudnorm,
        use_gpu=not args.cpu,
        make_thumb=args.thumb,
        cover_visual_path=args.cover or "",
        color_key=normalize_color_key(args.theme),
        make_yt_kit=not args.no_yt_kit,
        quiet=args.json,
    )
    if args.json:
        _print_json(res)
    else:
        print(f"✅ 長合輯組裝完成（共 {res['track_count']} 首）：{res['output_path']}")
        if res.get("youtube_kit_txt"):
            print(f"📝 待審核 YouTube 文案與章節：{res['youtube_kit_txt']}")
    return 0


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="dreamer-cli", description="Dreamer Studio Pro 無頭免費自動化 CLI（純本機出片與文案，不自動上傳 YT）")
    sub = p.add_subparsers(dest="command", required=True)

    def _add_render_opts(sp: argparse.ArgumentParser, max_unmatched: int = 2):
        sp.add_argument("--aspect", default=None, choices=["16:9", "9:16"], help="主片畫面比例（預設 16:9，或沿用 --preset）")
        sp.add_argument("--fps", type=int, default=None, help="輸出幀率（預設 30，或沿用 --preset）")
        sp.add_argument("--fast", action="store_true", help="極速品質模式")
        sp.add_argument("--cpu", action="store_true", help="強制停用 GPU 加速")
        sp.add_argument("--no-parallel", action="store_true", help="停用多核心分段平行渲染")
        sp.add_argument("--loudnorm", action="store_true", help="啟用 -14 LUFS 全曲固定線性增益響度標準化")
        sp.add_argument("--no-loudnorm", action="store_true", help="強制停用 -14 LUFS 響度標準化")
        sp.add_argument("--no-subtitles", action="store_true", help="主片不燒錄歌詞（僅留純淨畫面，仍可搭配 --srt 輸出 YouTube CC 字幕）")
        sp.add_argument("--theme", default=None, help="主題配色 key（留空沿用 --preset 或預設 cyber_blue_pink）")
        sp.add_argument("--auto-theme", action="store_true", help="依每首歌的背景圖／影片首幀自動取色配對最協調的主題色")
        sp.add_argument("--wave", default=None, help="聲浪樣式 key")
        sp.add_argument("--particles", default=None, help="節拍粒子樣式 (none/snow/embers/petals/bokeh)")
        sp.add_argument("--preset", default="", help="工作室匯出的風格預設 JSON 或 .dsp.json 模板路徑")
        sp.add_argument("--renderer", default="auto", choices=["auto", "python", "remotion"], help="渲染引擎：auto（依預設決定）/ python（原生 GPU/CPU）/ remotion（商業海報排版引擎）")
        sp.add_argument("--remotion-template", default="", choices=["", "luxury_card", "editorial_poster"], help="Remotion 模板：luxury_card（奢華金框播放卡＋動態字舞台）/ editorial_poster（全螢幕日系海報）")
        sp.add_argument("--remotion-font", default="", choices=["", "shippori_mincho", "wenkai_tc"], help="Remotion 藝術字體：shippori_mincho（商業明朝）/ wenkai_tc（古風霞鶩文楷）")
        sp.add_argument("--align", action="store_true", help="渲染前執行本機 Whisper AI 對齊（若無歌詞檔則自動全曲 AI 聽寫）")
        sp.add_argument("--detect-missing", action="store_true", help="僅適用於無歌詞的全曲聽寫，已有歌詞請分開操作")
        sp.add_argument("--vocal-sep", action=argparse.BooleanOptionalAction, default=None, help="AI 對齊前先以 Demucs 分離純人聲（預設開啟，或沿用 --preset；--no-vocal-sep 關閉）")
        sp.add_argument("--whisper-model", default=None, help="Whisper 模型大小（預設 large-v3，或沿用 --preset）")
        sp.add_argument("--language", default=None, choices=["auto", "zh", "en", "ja", "ko"], help="歌曲語言（預設 zh 中文，或沿用 --preset；auto 為自動偵測）")
        sp.add_argument("--translate-model", default="", help="本機 Ollama/LM Studio 翻譯模型名稱（留空不翻譯）")
        sp.add_argument("--translate-url", default="http://localhost:11434/v1", help="本機翻譯／文案 LLM 端點 URL")
        sp.add_argument("--translate-lang", default="繁體中文（台灣慣用語）", help="目標翻譯語言")
        sp.add_argument("--monolingual", action="store_true", help="僅輸出譯文（預設雙語對照）")
        sp.add_argument("--short", action="store_true", help="同時輸出 9:16 自動副歌短片")
        sp.add_argument("--shorts-count", type=int, default=1, help="搭配 --short 時，每首歌自動挑選幾段不重疊的 9:16 精華短片（預設 1，可設 2~3）")
        sp.add_argument("--srt", action="store_true", help="同時輸出 .srt 字幕檔")
        sp.add_argument("--thumb", action="store_true", help="同時輸出 1280x720 YouTube 封面縮圖（搭配 --short 時另產 720x1280 Shorts 直式封面）")
        sp.add_argument("--yt-kit", action="store_true", help="於本機同步產出待人工審核的 YouTube 上架文案包 (_youtube_kit.txt / .json，不自動上傳)")
        sp.add_argument("--yt-kit-model", default="", help="選配本機 Ollama/LM Studio 模型強化標題與簡介文案（留空走零延遲離線規則模板）")
        sp.add_argument("--skip-qc", action="store_true", help="略過渲染前自動品管閘門（預設開啟品管攔截以防算出錯軸廢片）")
        sp.add_argument("--max-unmatched", type=int, default=max_unmatched, help="自動品管允許的最大未匹配紅字行數（預設 %(default)s，超過即轉存 needs_review/*.dsp.json）")
        sp.add_argument("--max-onset-doubts", type=int, default=0, help="自動品管允許幾句「聽不出從哪裡開始唱」（預設 0，有一句就轉待審；需要人聲分離才會檢查）")
        sp.add_argument("--review-dir", default="", help="未通過品管之 .dsp.json 待審專案存放資料夾（預設 <輸出目錄>/needs_review）")
        sp.add_argument("--register-review", action="store_true", help="將未通過品管的待審專案同步註冊進 GUI「📁 專案庫」以便一鍵開啟微調")
        sp.add_argument("--json", action="store_true", help="以 JSON 格式輸出結果（便於外部腳本或 Agent 串接）")

    p_r = sub.add_parser("render", help="單曲無頭 MV 渲染")
    p_r.add_argument("--audio", required=True, help="輸入音訊檔路徑")
    p_r.add_argument("--bg", default="", help="背景圖片或影片路徑")
    p_r.add_argument("--cd", default="", help="黑膠 CD 封面圖路徑")
    p_r.add_argument("--lyrics", default="", help="歌詞檔路徑 (.lrc/.srt/.txt)")
    p_r.add_argument("--title", default="", help="歌曲名稱（預設使用音訊檔名）")
    p_r.add_argument("--out", required=True, help="輸出 MP4 路徑")
    _add_render_opts(p_r)
    p_r.set_defaults(func=_cmd_render)

    p_t = sub.add_parser("translate", help="本機免費防跑版歌詞翻譯（Ollama / LM Studio）")
    p_t.add_argument("--input", required=True, help="輸入歌詞檔 (.lrc/.txt)")
    p_t.add_argument("--output", required=True, help="輸出歌詞檔路徑")
    p_t.add_argument("--model", required=True, help="本機模型名稱（如 qwen2.5:7b）")
    p_t.add_argument("--base-url", default="http://localhost:11434/v1", help="OpenAI 相容端點 URL")
    p_t.add_argument("--lang", default="繁體中文（台灣慣用語）", help="目標語言")
    p_t.add_argument("--title", default="", help="歌名上下文")
    p_t.add_argument("--chunk-size", type=int, default=20, help="每批翻譯句數")
    p_t.add_argument("--monolingual", action="store_true", help="僅輸出譯文（預設雙語對照）")
    p_t.add_argument("--json", action="store_true", help="以 JSON 格式輸出結果")
    p_t.set_defaults(func=_cmd_translate)

    p_b = sub.add_parser("batch", help="資料夾級無人值守全自動產線（支援斷點續跑帳本、待審分流與自動合輯）")
    p_b.add_argument("--input-dir", required=True, help="待處理歌曲資料夾（自動同名配對音訊＋歌詞＋背景；「歌名_圖片」資料夾或每首歌自己的資料夾會照歌詞檔名排片）")
    p_b.add_argument("--output-dir", required=True, help="輸出資料夾")
    p_b.add_argument("--default-bg", default="", help="找不到同名背景時的預設背景圖／影片")
    p_b.add_argument("--force", action="store_true", help="忽略 batch_manifest.json 斷點續跑快取，強制全部重新渲染")
    p_b.add_argument("--auto-compile", action="store_true", help="批次單曲完成後，自動將所有綠燈主片組裝成一支長片歌單合輯＋總 SRT＋章節文案包")
    p_b.add_argument("--compile-title", default="", help="搭配 --auto-compile 時的合輯名稱（預設使用輸入資料夾名稱）")
    p_b.add_argument(
        "--compile-transition",
        default="stream_copy",
        choices=["stream_copy", "fade_black", "crossfade"],
        help="自動合輯轉場模式（預設 stream_copy 極速無損直拼）",
    )
    p_b.add_argument("--compile-transition-sec", type=float, default=1.0, help="合輯淡黑／交叉淡化秒數（預設 1.0）")
    p_b.add_argument("--compile-min-tracks", type=int, default=2, help="觸發自動合輯的最低綠燈單曲數（預設 2）")
    p_b.add_argument("--allow-ai-lyrics", action="store_true", help="沒有歌詞檔的歌，AI 聽寫的歌詞不必先看過就出片（預設轉待審）")
    p_b.add_argument("--watch", type=float, nargs="?", const=10, default=None, metavar="秒",
                     help="做完後繼續監控：放入新歌、換素材，或在工作室修好待審專案時，自動再跑（每 10 秒看一次，Ctrl+C 結束）")
    p_b.add_argument("--ignore-reviews", action="store_true", help="不採用在工作室修好存檔的待審專案，全部重新對時")
    _add_render_opts(p_b, max_unmatched=0)  # 沒有人在旁邊看，有一句紅字就轉待審
    p_b.set_defaults(func=_cmd_batch)

    p_c = sub.add_parser("compile", help="將多支已完成單曲 MV 組裝為長片歌單合輯（含合併 SRT、章節與待審 YouTube 文案包）")
    p_c.add_argument("--inputs", nargs="*", default=[], help="指定多支 MV 檔案路徑（依序串接）")
    p_c.add_argument("--input-dir", default="", help="或指定資料夾自動挑選單曲主片（自動排除 *_shorts.mp4 與既有合輯）")
    p_c.add_argument("--out", required=True, help="輸出合輯 MP4 路徑")
    p_c.add_argument("--title", default="", help="合輯標題（預設使用輸出檔名）")
    p_c.add_argument(
        "--transition",
        default="stream_copy",
        choices=["stream_copy", "fade_black", "crossfade"],
        help="過場模式：stream_copy（極速無損直拼）/ fade_black（淡黑）/ crossfade（視音訊交叉淡化）",
    )
    p_c.add_argument("--transition-sec", type=float, default=1.0, help="淡黑或交叉淡化秒數（預設 1.0）")
    p_c.add_argument("--loudnorm", action="store_true", help="啟用 -14 LUFS 跨曲響度統一")
    p_c.add_argument("--cpu", action="store_true", help="停用 NVENC 硬體編碼加速")
    p_c.add_argument("--thumb", action="store_true", help="同時產出 1280x720 合輯 YouTube 封面縮圖")
    p_c.add_argument("--cover", default="", help="自訂合輯封面底圖路徑（未指定時自動取首曲縮圖或首幀）")
    p_c.add_argument("--theme", default="cyber_blue_pink", help="合輯縮圖主題色 key")
    p_c.add_argument("--yt-kit", action="store_true", default=True, help="產出合輯待審核 YouTube 文案與章節包（預設開啟）")
    p_c.add_argument("--no-yt-kit", action="store_true", help="不產出合輯 YouTube 文案包")
    p_c.add_argument("--json", action="store_true", help="以 JSON 格式輸出結果")
    p_c.set_defaults(func=_cmd_compile)

    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    setup_logging()
    if getattr(sys.stdout, "errors", "") in ("strict", "surrogateescape"):  # Python 的預設值；導到檔案時是 Big5，寫不出的表情符號改成「?」，不中斷產線
        sys.stdout.reconfigure(errors="replace")
    parser = build_arg_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        return int(args.func(args))
    except (PresetError, AlreadyRunning) as exc:
        print(f"❌ {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
