# -*- coding: utf-8 -*-
"""
Dreamer Studio Pro — 無頭命令列自動化入口（100% 免費離線，零 PyQt6 依賴）。

支援三種自動化子命令：
  1. render    ：單曲高畫質 GPU MV 渲染（選配 9:16 自動副歌短片、1280×720 縮圖、.srt 字幕）
  2. translate ：直連本機免費 Ollama / LM Studio 執行防跑版雙語／單語歌詞翻譯
  3. batch     ：資料夾級無人值守全自動產線（自動配對音訊＋歌詞＋背景，串行對齊→翻譯→雙輸出，8GB VRAM 安全）

使用範例：
  .venv\\Scripts\\python.exe cli.py render --audio song.mp3 --bg cover.jpg --lyrics song.lrc --out out.mp4 --short --srt --thumb
  .venv\\Scripts\\python.exe cli.py translate --input song.lrc --output song_bi.lrc --model qwen2.5:7b
  .venv\\Scripts\\python.exe cli.py batch --input-dir D:\\Songs --output-dir D:\\MV_Out --align --short --srt --thumb
"""

import argparse
import gc
import json
import os
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from core.audio_io import load_audio_mono_ffmpeg
from core.beat_analyzer import analyze_audio_rhythm, suggest_short_chorus_range
from core.config import load_json_safe, normalize_color_key
from core.local_translator import translate_lyrics_text
from core.logging_utils import get_logger, setup_logging
from core.lyrics_ops import clean_filename, parse_lyrics_with_cache, slice_subtitles_and_words
from core.render_engine import render_mv_video
from core.thumbnail import generate_youtube_thumbnail
from lyrics_aligner import format_srt

logger = get_logger("cli")

AUDIO_EXTS = {".mp3", ".wav", ".flac", ".m4a", ".ogg", ".aac"}
VISUAL_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".mp4", ".mov", ".mkv", ".webm"}
LYRICS_EXTS = (".lrc", ".srt", ".txt")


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
) -> Dict:
    """建立無頭渲染用的完整預設樣式設定，並可疊加工作室匯出的風格預設 JSON。"""
    cfg: Dict = {
        "aspect_ratio": aspect_ratio,
        "fps": int(fps),
        "quality_mode": quality_mode,
        "enable_gpu": bool(enable_gpu),
        "wave_color": normalize_color_key(color_theme),
        "wave_style": wave_style,
        "particle_style": particle_style,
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
    if preset_path and os.path.isfile(preset_path):
        loaded = load_json_safe(preset_path)
        if isinstance(loaded, dict):
            cfg.update(loaded)
            cfg["aspect_ratio"] = aspect_ratio
            cfg["fps"] = int(fps)
            cfg["quality_mode"] = quality_mode
            cfg["enable_gpu"] = bool(enable_gpu)
    return cfg


def write_srt_file(subtitles: List[Tuple[float, float, str]], out_path: str) -> str:
    """將 (start, end, text) 陣列寫出為標準 UTF-8 SRT 字幕檔（雙語 || 自動轉上下兩行、防重疊）。"""
    out_p = Path(out_path)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    items = [{"start": float(s_t), "end": float(e_t), "text": str(txt)} for s_t, e_t, txt in subtitles]
    out_p.write_text(format_srt(items), encoding="utf-8")
    return str(out_p)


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
    whisper_model: str = "large-v3-turbo",
    translate_model: str = "",
    translate_base_url: str = "http://localhost:11434/v1",
    translate_lang: str = "繁體中文（台灣慣用語）",
    translate_bilingual: bool = True,
    make_short: bool = False,
    make_srt: bool = False,
    make_thumb: bool = False,
    style_cfg: Optional[Dict] = None,
    enable_parallel: bool = True,
    quiet: bool = False,
) -> Dict:
    """無頭單曲全流程管線（串行執行各階段，8GB VRAM 安全）。"""
    audio_p = Path(audio_path).resolve()
    if not audio_p.is_file():
        raise FileNotFoundError(f"找不到音訊檔：{audio_p}")
    title = song_title.strip() or audio_p.stem
    raw_lyrics = _read_lyrics_file(lyrics_path)
    aligned_cache: List[Dict] = []

    # 階段 1：選配 AI 對齊（跑完立即釋放 VRAM）
    if align:
        if not quiet:
            print(f"[align] 正在對齊歌詞：{title} (model={whisper_model})", flush=True)
        import lyrics_aligner

        res = lyrics_aligner.align_lyrics(
            media_path=str(audio_p),
            raw_lyrics=raw_lyrics,
            model_size=whisper_model,
            language="auto",
        )
        aligned_lines = list(res.get("lines") or [])
        if aligned_lines:
            raw_lyrics = lyrics_aligner.format_for_app(aligned_lines)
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
        if not quiet:
            print(f"[translate] 完成 {tr_cnt} 句翻譯（時間軸 100% 保留）", flush=True)

    # 解析時間軸字幕
    subtitles = parse_lyrics_with_cache(raw_lyrics, aligned_cache) if raw_lyrics.strip() else []
    cfg = dict(style_cfg or build_default_style_cfg())
    cfg["aligned_lines_cache"] = aligned_cache

    out_mp4_p = Path(output_mp4).resolve()
    out_mp4_p.parent.mkdir(parents=True, exist_ok=True)
    outputs: Dict[str, Optional[str]] = {
        "title": title,
        "main_mp4": None,
        "short_mp4": None,
        "srt": None,
        "thumbnail": None,
        "short_thumbnail": None,
    }

    def _prog(pct: float, msg: str, _color: str = ""):
        if not quiet and int(pct) % 20 == 0:
            print(f"  [{pct:5.1f}%] {msg}", flush=True)

    # 階段 3：渲染 16:9 主片
    if not quiet:
        print(f"[render] 開始渲染主片：{out_mp4_p.name}", flush=True)
    render_mv_video(
        audio_path=str(audio_p),
        visual_path=str(Path(visual_path).resolve()) if visual_path and os.path.exists(visual_path) else "",
        cd_cover_path=str(Path(cd_cover_path).resolve()) if cd_cover_path and os.path.exists(cd_cover_path) else "",
        song_title=title,
        full_subtitles=subtitles,
        style_cfg=cfg,
        output_path=str(out_mp4_p),
        progress_callback=_prog,
        enable_parallel=enable_parallel,
    )
    outputs["main_mp4"] = str(out_mp4_p)

    # 階段 4：選配 9:16 自動副歌短片
    if make_short:
        y_mono, dur_sec = load_audio_mono_ffmpeg(str(audio_p), sr=22050)
        rhythm = analyze_audio_rhythm(y_mono, sr=22050, duration=dur_sec)
        s0, s1 = suggest_short_chorus_range(rhythm, duration=dur_sec)
        short_cfg = dict(cfg)
        short_cfg["aspect_ratio"] = "9:16"
        short_cfg["enable_subtitles"] = True
        short_cfg["font_size"] = min(int(cfg.get("font_size", 52)), 48)
        short_out = out_mp4_p.with_name(f"{out_mp4_p.stem}_shorts.mp4")
        if not quiet:
            print(f"[short] 渲染 9:16 副歌短片 ({s0:.1f}s - {s1:.1f}s)：{short_out.name}", flush=True)
        render_mv_video(
            audio_path=str(audio_p),
            visual_path=str(Path(visual_path).resolve()) if visual_path and os.path.exists(visual_path) else "",
            cd_cover_path=str(Path(cd_cover_path).resolve()) if cd_cover_path and os.path.exists(cd_cover_path) else "",
            song_title=title,
            full_subtitles=subtitles,
            style_cfg=short_cfg,
            output_path=str(short_out),
            start_sec=s0,
            end_sec=s1,
            stage_label="9:16 短片",
            progress_callback=_prog,
            enable_parallel=False,
        )
        outputs["short_mp4"] = str(short_out)

    # 階段 5：選配 .srt 與 1280×720 YouTube 縮圖
    if make_srt and subtitles:
        srt_out = out_mp4_p.with_suffix(".srt")
        outputs["srt"] = write_srt_file(subtitles, str(srt_out))
        if outputs.get("short_mp4"):
            short_subs, _ = slice_subtitles_and_words(subtitles, {}, s0, s1)
            if short_subs:
                short_srt_out = Path(outputs["short_mp4"]).with_suffix(".srt")
                outputs["short_srt"] = write_srt_file(short_subs, str(short_srt_out))

    if make_thumb:
        thumb_src = str(Path(visual_path).resolve()) if visual_path and os.path.exists(visual_path) else ""
        thumb_out = out_mp4_p.with_name(f"{out_mp4_p.stem}_thumb.jpg")
        outputs["thumbnail"] = generate_youtube_thumbnail(
            visual_path=thumb_src,
            output_path=str(thumb_out),
            song_title=title,
            color_key=cfg.get("wave_color", "cyber_blue_pink"),
        )
        # 有輸出 9:16 副歌短片時，同步產出 720×1280 直式 Shorts 封面
        if outputs.get("short_mp4"):
            short_thumb_out = out_mp4_p.with_name(f"{out_mp4_p.stem}_shorts_cover.jpg")
            outputs["short_thumbnail"] = generate_youtube_thumbnail(
                visual_path=thumb_src,
                output_path=str(short_thumb_out),
                song_title=title,
                color_key=cfg.get("wave_color", "cyber_blue_pink"),
                width=720,
                height=1280,
            )

    _release_gpu_vram()
    return outputs


def discover_batch_songs(input_dir: str, default_bg: str = "") -> List[Dict]:
    """掃描資料夾內所有音訊檔，自動依同名配對歌詞檔與背景圖／影片。"""
    root = Path(input_dir).resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"找不到輸入資料夾：{root}")

    jobs: List[Dict] = []
    for f in sorted(root.iterdir()):
        if not f.is_file() or f.suffix.lower() not in AUDIO_EXTS:
            continue
        stem = f.stem
        # 配對同名歌詞
        lrc_match = ""
        for ext in LYRICS_EXTS:
            cand = root / f"{stem}{ext}"
            if cand.is_file():
                lrc_match = str(cand)
                break
        # 配對同名背景視覺
        vis_match = default_bg
        for ext in sorted(VISUAL_EXTS):
            cand = root / f"{stem}{ext}"
            if cand.is_file():
                vis_match = str(cand)
                break
        jobs.append({
            "title": stem,
            "audio": str(f),
            "lyrics": lrc_match,
            "visual": vis_match,
        })
    return jobs


def _cmd_render(args: argparse.Namespace) -> int:
    cfg = build_default_style_cfg(
        aspect_ratio=args.aspect,
        fps=args.fps,
        quality_mode="fast" if args.fast else "hq",
        color_theme=args.theme,
        wave_style=args.wave,
        particle_style=args.particles,
        enable_gpu=not args.cpu,
        enable_loudnorm=bool(getattr(args, "loudnorm", False) and not args.no_loudnorm),
        enable_subtitles=not args.no_subtitles,
        preset_path=args.preset or "",
    )
    res = render_single_song_pipeline(
        audio_path=args.audio,
        visual_path=args.bg or "",
        output_mp4=args.out,
        lyrics_path=args.lyrics,
        cd_cover_path=args.cd or "",
        song_title=args.title or "",
        align=args.align,
        whisper_model=args.whisper_model,
        translate_model=args.translate_model or "",
        translate_base_url=args.translate_url,
        translate_lang=args.translate_lang,
        translate_bilingual=not args.monolingual,
        make_short=args.short,
        make_srt=args.srt,
        make_thumb=args.thumb,
        style_cfg=cfg,
        enable_parallel=not args.no_parallel,
        quiet=args.json,
    )
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(f"✅ 完成：{res['main_mp4']}")
    return 0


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
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f"✅ 本機免費翻譯完成（{cnt} 句）：{out_p}")
    return 0


def _cmd_batch(args: argparse.Namespace) -> int:
    jobs = discover_batch_songs(args.input_dir, default_bg=args.default_bg or "")
    out_dir = Path(args.output_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    cfg = build_default_style_cfg(
        aspect_ratio=args.aspect,
        fps=args.fps,
        quality_mode="fast" if args.fast else "hq",
        color_theme=args.theme,
        wave_style=args.wave,
        particle_style=args.particles,
        enable_gpu=not args.cpu,
        enable_loudnorm=bool(getattr(args, "loudnorm", False) and not args.no_loudnorm),
        enable_subtitles=not args.no_subtitles,
        preset_path=args.preset or "",
    )
    results = []
    for idx, job in enumerate(jobs, start=1):
        if not args.json:
            print(f"\n=== [{idx}/{len(jobs)}] {job['title']} ===", flush=True)
        out_mp4 = out_dir / f"{clean_filename(job['title'])}_MV.mp4"
        try:
            res = render_single_song_pipeline(
                audio_path=job["audio"],
                visual_path=job["visual"],
                output_mp4=str(out_mp4),
                lyrics_path=job["lyrics"] or None,
                song_title=job["title"],
                align=args.align,
                whisper_model=args.whisper_model,
                translate_model=args.translate_model or "",
                translate_base_url=args.translate_url,
                translate_lang=args.translate_lang,
                translate_bilingual=not args.monolingual,
                make_short=args.short,
                make_srt=args.srt,
                make_thumb=args.thumb,
                style_cfg=cfg,
                enable_parallel=not args.no_parallel,
                quiet=args.json,
            )
            results.append({"status": "ok", **res})
        except Exception as exc:
            logger.exception("批次任務失敗：%s", job["title"])
            results.append({"status": "error", "title": job["title"], "error": str(exc)})
            if not args.json:
                print(f"❌ 失敗 ({job['title']})：{exc}", file=sys.stderr)

    if args.json:
        print(json.dumps({"total": len(jobs), "results": results}, ensure_ascii=False, indent=2))
    else:
        ok_cnt = sum(1 for r in results if r["status"] == "ok")
        print(f"\n🏁 批次產線結束：成功 {ok_cnt}/{len(jobs)}")
    return 0 if all(r["status"] == "ok" for r in results) else 1


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="dreamer-cli", description="Dreamer Studio Pro 無頭免費自動化 CLI")
    sub = p.add_subparsers(dest="command", required=True)

    def _add_render_opts(sp: argparse.ArgumentParser):
        sp.add_argument("--aspect", default="16:9", choices=["16:9", "9:16"], help="主片畫面比例")
        sp.add_argument("--fps", type=int, default=30, help="輸出幀率（預設 30）")
        sp.add_argument("--fast", action="store_true", help="極速品質模式")
        sp.add_argument("--cpu", action="store_true", help="強制停用 GPU 加速")
        sp.add_argument("--no-parallel", action="store_true", help="停用多核心分段平行渲染")
        sp.add_argument("--loudnorm", action="store_true", help="啟用 -14 LUFS 全曲固定線性增益響度標準化（預設關閉）")
        sp.add_argument("--no-loudnorm", action="store_true", help="停用 -14 LUFS 響度標準化（預設已停用）")
        sp.add_argument("--no-subtitles", action="store_true", help="主片不燒錄歌詞（僅留純淨畫面，仍可搭配 --srt 輸出 YouTube CC 字幕）")
        sp.add_argument("--theme", default="cyber_blue_pink", help="主題配色 key")
        sp.add_argument("--wave", default="symmetric_neon", help="聲浪樣式 key")
        sp.add_argument("--particles", default="none", help="節拍粒子樣式 (none/snow/embers/petals/bokeh)")
        sp.add_argument("--preset", default="", help="工作室匯出的風格預設 JSON 路徑")
        sp.add_argument("--align", action="store_true", help="渲染前執行本機 Whisper AI 對齊")
        sp.add_argument("--whisper-model", default="large-v3-turbo", help="Whisper 模型大小")
        sp.add_argument("--translate-model", default="", help="本機 Ollama/LM Studio 翻譯模型名稱（留空不翻譯）")
        sp.add_argument("--translate-url", default="http://localhost:11434/v1", help="本機翻譯端點 URL")
        sp.add_argument("--translate-lang", default="繁體中文（台灣慣用語）", help="目標翻譯語言")
        sp.add_argument("--monolingual", action="store_true", help="僅輸出譯文（預設雙語對照）")
        sp.add_argument("--short", action="store_true", help="同時輸出 9:16 自動副歌短片")
        sp.add_argument("--srt", action="store_true", help="同時輸出 .srt 字幕檔")
        sp.add_argument("--thumb", action="store_true", help="同時輸出 1280x720 YouTube 封面縮圖（搭配 --short 時另產 720x1280 Shorts 直式封面）")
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

    p_b = sub.add_parser("batch", help="資料夾級無人值守全自動產線")
    p_b.add_argument("--input-dir", required=True, help="待處理歌曲資料夾（自動同名配對音訊＋歌詞＋背景）")
    p_b.add_argument("--output-dir", required=True, help="輸出資料夾")
    p_b.add_argument("--default-bg", default="", help="找不到同名背景時的預設背景圖／影片")
    _add_render_opts(p_b)
    p_b.set_defaults(func=_cmd_batch)

    return p


def main(argv: Optional[List[str]] = None) -> int:
    setup_logging()
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
