"""
Dreamer Studio Pro — Remotion 商業海報級渲染引擎橋接模組（Pure Python，零 PyQt6 依賴）。

負責：
1. 偵測本機 Node.js 與 `remotion_renderer/` 是否就緒
2. 以既有 FFmpeg + FFT 對數頻譜引擎預先計算逐幀 48 頻段波形資料（保證音畫完全同步）
3. 將背景素材、音訊、本機襯線字體安全暫存至 `remotion_renderer/public/_job_<id>/`（同磁碟優先 hardlink，零額外耗時）
4. 呼叫 `npx remotion render` 或 `npx remotion still` 產出商業級 MP4 / 靜態海報 PNG，並支援即時進度回報與中止清理
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import queue
import subprocess
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np

from core.audio_io import load_audio_mono_ffmpeg
from core.config import normalize_ending_effect_key
from core.ending_sfx import synthesize_ending_sfx_wav
from core.safe_output import writes_safely
from mv_renderer import PeakHoldTracker, compute_log_spectrum, get_ending_effect_duration, resolve_serif_font_path

VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}
STALLED_SECONDS = 15 * 60  # Without a single line of output.
_PROGRESS_RE = re.compile(r"(\d{1,3})\s*%")


def get_remotion_project_dir() -> Path:
    """回傳專案內建的 `remotion_renderer/` 目錄路徑。"""
    return Path(__file__).resolve().parent.parent / "remotion_renderer"


def _node_executable() -> Optional[str]:
    import sys
    if getattr(sys, "frozen", False):
        node = Path(__file__).resolve().parent.parent / "node" / "node.exe"
        return str(node) if node.is_file() else None
    return shutil.which("node")


def is_remotion_available(project_dir: Optional[Path] = None) -> bool:
    """Use the installed CLI directly, without npm or automatic package installs."""
    proj = Path(project_dir) if project_dir else get_remotion_project_dir()
    return bool(_node_executable() and (proj / "src/index.ts").is_file()
                and (proj / "node_modules/@remotion/cli/remotion-cli.js").is_file())


def _stage_file(src_path: str, dst_path: Path) -> None:
    """將素材安全放入暫存工作目錄（同磁碟優先 os.link，失敗自動退回 shutil.copy2）。"""
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(src_path, dst_path)
    except OSError:
        shutil.copy2(src_path, dst_path)


def build_remotion_wave_frames(
    audio_path: str,
    fps: int = 30,
    start_sec: float = 0.0,
    end_sec: Optional[float] = None,
    num_bands: int = 48,
    sr: int = 22050,
    wave_scale: float = 1.0,
) -> Tuple[List[List[float]], float]:
    """
    以 Dreamer Studio 聽覺對數 FFT 引擎預先計算逐幀 0.0~1.0 正規化頻譜陣列。
    回傳 `(wave_frames, duration_sec)`。
    """
    fps_i = max(1, int(fps))
    start_f = max(0.0, float(start_sec or 0.0))
    req_dur: Optional[float] = None
    if end_sec is not None and float(end_sec) > start_f:
        req_dur = float(end_sec) - start_f

    mono, actual_dur = load_audio_mono_ffmpeg(
        audio_path,
        sr=sr,
        start_sec=start_f if start_f > 0.0 else None,
        duration=req_dur,
    )
    dur_sec = max(0.5, actual_dur if actual_dur > 0.0 else (req_dur or 3.0))
    total_frames = max(1, int(math.ceil(dur_sec * fps_i)))

    if len(mono) < 256:
        return ([[0.0] * num_bands for _ in range(total_frames)], dur_sec)

    win_len = 2048
    tracker = PeakHoldTracker(num_bands)
    wave_frames: List[List[float]] = []

    for f_idx in range(total_frames):
        center = int((f_idx / float(fps_i)) * sr)
        lo = max(0, center - win_len // 2)
        hi = lo + win_len
        if hi > len(mono):
            hi = len(mono)
            lo = max(0, hi - win_len)
        chunk = mono[lo:hi]
        if len(chunk) < 256:
            heights = np.zeros(num_bands, dtype=np.float32)
        else:
            raw = compute_log_spectrum(chunk, sr=sr, num_bars=num_bands, scale=wave_scale)
            heights, _ = tracker.update(raw, gravity=0.85)
        norm = np.clip(heights / 100.0, 0.0, 1.0)
        wave_frames.append([round(float(v), 3) for v in norm])

    return wave_frames, dur_sec


def _map_bg_motion(style_cfg: Dict[str, Any]) -> str:
    raw = str(style_cfg.get("bg_motion", "breathe") or "breathe").strip().lower()
    if raw in ("static", "none", "off"):
        return "static"
    if raw in ("cinema_pan", "pan", "kenburns", "drift"):
        return "cinema_pan"
    return "breathe"


def _resolve_remotion_composition_id(style_cfg: Dict[str, Any]) -> str:
    raw = str((style_cfg or {}).get("remotion_template", "luxury_card") or "luxury_card").strip().lower()
    if "poster" in raw or "全螢幕" in raw or "海報" in raw:
        return "EditorialPosterMV"
    return "LuxuryPlayerCardMV"


def _resolve_remotion_primary_font(style_cfg: Dict[str, Any]) -> str:
    """依使用者選擇回傳 Remotion 主字體：日系商業明朝 (ShipporiMincho-Bold) 或古風書法文楷 (LXGWWenKaiTC-Bold)。"""
    cfg = style_cfg or {}
    custom = str(cfg.get("custom_font", "") or "").strip()
    if custom and os.path.isfile(custom):
        return custom
    choice = str(cfg.get("remotion_font", "shippori_mincho") or "shippori_mincho").strip().lower()
    bundled_dir = Path(__file__).resolve().parent.parent / "assets" / "fonts"
    if "wenkai" in choice or "文楷" in choice or "書法" in choice or "古風" in choice:
        wk = bundled_dir / "LXGWWenKaiTC-Bold.ttf"
        if wk.is_file():
            return str(wk)
    return resolve_serif_font_path()


def _map_color_grade(style_cfg: Dict[str, Any]) -> str:
    raw = str(style_cfg.get("color_grade", "airy_bloom") or "airy_bloom").strip().lower()
    if raw in ("airy_bloom", "jp_clean", "warm_film", "none"):
        return raw
    return "airy_bloom"


def _map_transition_style(style_cfg: Dict[str, Any]) -> str:
    raw = str(style_cfg.get("storyboard_transition", "prism_flash") or "prism_flash").strip().lower()
    if "none" in raw or "硬切" in raw:
        return "none"
    from core.config import normalize_storyboard_transition_key
    return normalize_storyboard_transition_key(raw)


def _map_particle_style(style_cfg: Dict[str, Any]) -> str:
    raw = str(style_cfg.get("particle_style", "bokeh") or "").strip().lower()
    if raw in ("none", "off", "無", "無粒子"):
        return "none"
    if "petal" in raw or "櫻花" in raw:
        return "petals"
    if "snow" in raw or "雪" in raw:
        return "snow"
    if "bokeh" in raw or "光斑" in raw:
        return "bokeh"
    return "bokeh" if style_cfg.get("enable_poster_overlay") else "none"


def _normalize_remotion_offsets(style_cfg: Dict[str, Any], height: int) -> Tuple[int, int, int, int]:
    """
    對齊 GUI 拖曳偏移與 Remotion 版面基準：
    - 標題位置支援 title_offset_x/y，未指定時自動沿用 GUI 畫布拖曳的 intro_card_offset_x/y
    - Python 版「🌸 日系空氣感海報」預設會把 wave_offset_y 設為 +580、sub_offset_y 設為 +210；
      因 Remotion 原生即定錨在 73.5% 與 80.5%，自動扣除舊版基準值並限制於安全視窗內，避免飛出畫面。
    """
    cfg = style_cfg or {}
    tx = int(cfg.get("title_offset_x", cfg.get("intro_card_offset_x", 0)) or 0)
    ty = int(cfg.get("title_offset_y", cfg.get("intro_card_offset_y", 0)) or 0)
    wy = int(cfg.get("wave_offset_y", 0) or 0)
    sy = int(cfg.get("sub_offset_y", 0) or 0)

    if cfg.get("enable_poster_overlay"):
        if wy >= 520:
            wy -= 580
        elif wy >= 360:
            wy -= 440
        if sy >= 150:
            sy -= 210

    max_shift = max(160, int(height * 0.28))
    tx = max(-max_shift, min(max_shift, tx))
    ty = max(-max_shift, min(max_shift, ty))
    wy = max(-max_shift, min(max_shift, wy))
    sy = max(-max_shift, min(max_shift, sy))
    return tx, ty, wy, sy


def _without_hdr(cfg, visual_path, made):
    """Point the job at ordinary-colour copies of HDR clips. New copies are added to `made`."""
    from core.render_engine import prepare_sdr_video

    def plain(path):
        if not path or Path(str(path)).suffix.lower() not in VIDEO_EXTS or not os.path.isfile(path):
            return path
        copy, created = prepare_sdr_video(path)
        if created:
            made.append(copy)
        return copy

    for key in ("storyboard_items", "overlay_items"):
        if cfg.get(key):
            cfg[key] = [dict(item, path=plain(item.get("path"))) if isinstance(item, dict) else item for item in cfg[key]]
    if cfg.get("storyboard_paths"):
        cfg["storyboard_paths"] = [plain(path) for path in cfg["storyboard_paths"]]
    return plain(visual_path)


def _stage_effect_clip(shot, target, seconds, offset, cfg, cancel_event, overlap=0):
    """Bake per-shot sampling that browser video elements cannot reproduce."""
    from contextlib import ExitStack
    from moviepy import VideoClip
    from core.video_reader import open_video as VideoFileClip
    from PIL import Image
    from core.render_engine import _sample_video_loop_frame
    from core.shot_effects import playback, transform
    from core.shot_grade import apply
    from core.still import open_still

    fps = int(cfg.get("fps") or 30)
    source = shot["path"]
    with ExitStack() as stack:
        video = None
        if Path(source).suffix.lower() in VIDEO_EXTS:
            video = stack.enter_context(VideoFileClip(source, audio=False))
            opts = playback(shot, cfg.get("video_loop_mode") or "crossfade",
                            video.duration, local_end=offset + seconds)
        else:
            raw = open_still(source)

        def frame(t):
            if cancel_event is not None and cancel_event.is_set():
                raise InterruptedError("已取消分鏡渲染")
            local = t + offset
            img = raw if video is None else Image.fromarray(
                _sample_video_loop_frame(video, local, video.duration, **opts))
            result = apply(transform(img, shot, local), shot)
            if result.width % 2 or result.height % 2:
                result = result.resize((result.width + result.width % 2, result.height + result.height % 2))
            return np.asarray(result)

        clip = stack.enter_context(VideoClip(frame, duration=seconds + overlap))
        clip.write_videofile(str(target), fps=fps, audio=False, codec="libx264",
                             preset="veryfast", ffmpeg_params=["-crf","15"],logger=None)


def _stage_storyboard_clips(
    style_cfg: Dict[str, Any],
    public_job_dir: Path,
    job_id: str,
    start_sec: float,
    duration_sec: float,
    cancel_event=None,
) -> List[Dict[str, Any]]:
    """將 Studio 分鏡腳本（storyboard_items / storyboard_paths）暫存並換算為相對剪輯區間的 Remotion clips。"""
    raw_items = style_cfg.get("storyboard_items") or []
    raw_paths = style_cfg.get("storyboard_paths") or []
    entries: List[Tuple[str, Optional[float]]] = []

    if isinstance(raw_items, list) and raw_items:
        for it in raw_items:
            if isinstance(it, dict):
                p = str(it.get("path") or "").strip()
                t_val = it.get("start_sec")
                if p and os.path.isfile(p):
                    entries.append((p, float(t_val) if t_val is not None else None))
    elif isinstance(raw_paths, list) and len(raw_paths) >= 2:
        for p in raw_paths:
            ps = str(p or "").strip()
            if ps and os.path.isfile(ps):
                entries.append((ps, None))

    if not entries or (len(entries) == 1 and not raw_items):
        return []

    n = len(entries)
    s0 = max(0.0, float(start_sec or 0.0))
    total_dur = max(0.5, float(duration_sec))
    from core.shot_effects import has_camera
    from core.shot_grade import grade_key
    has_explicit_times = any(t is not None for _, t in entries) or bool(raw_items)
    if raw_items and any(t is None for _, t in entries):
        from core.beat_analyzer import plan_storyboard_schedule
        duration = max(float(style_cfg.get("storyboard_duration") or 0),s0+total_dur)
        schedule = plan_storyboard_schedule(n,duration,style_cfg.get("storyboard_rhythm"),
                                             manual_starts=[t for _,t in entries])
        valid = [s for s in raw_items if isinstance(s, dict) and os.path.isfile(str(s.get("path") or "").strip())]
        raw_items = [dict(valid[i], start_sec=a) for a, b, i in schedule]
        entries = [(str(s["path"]).strip(), s["start_sec"]) for s in raw_items]

    clips: List[Dict[str, Any]] = []
    if has_explicit_times:
        # 依時間點排序，切分出落在 [s0, s0 + total_dur] 內的片段
        source = [it for it in raw_items if isinstance(it, dict) and os.path.isfile(str(it.get("path") or "").strip())]
        timed = [(p, float(t) if t is not None else 0.0, source[i] if i < len(source) else {})
                 for i, (p, t) in enumerate(entries)]
        timed.sort(key=lambda x: x[1])
        win_end = s0 + total_dur
        for idx, (p, st_abs, shot) in enumerate(timed):
            ed_abs = timed[idx + 1][1] if idx + 1 < len(timed) else win_end
            if ed_abs <= s0 or st_abs >= win_end:
                continue
            rel_s = max(0.0, st_abs - s0)
            rel_e = min(total_dur, ed_abs - s0)
            ext = Path(p).suffix.lower() or ".png"
            fname = f"clip_{idx:02d}{ext}"
            phase = float(shot.get("phase") or 0) + max(0, s0 - st_abs)
            transition = shot.get("transition") or _map_transition_style(style_cfg)
            baked = has_camera(shot) or grade_key(shot) is not None or (ext in VIDEO_EXTS and (
                shot.get("reverse") or shot.get("loop_mode") or style_cfg.get("video_loop_mode") in ("pingpong","crossfade","freeze")))
            if baked:
                fname = f"clip_{idx:02d}_fx.mp4"
                overlap = 0.0
                if clips and not shot.get("hard_cut") and transition != "none":
                    overlap = min(.95, .35 * clips[-1]["durationSec"])
                _stage_effect_clip(shot, public_job_dir / fname, rel_e - rel_s, phase,
                                   style_cfg, cancel_event, overlap=overlap)
                phase = 0
                shot = {"hard_cut": shot.get("hard_cut")}
            else:
                _stage_file(p, public_job_dir / fname)
            clips.append(
                {
                    "file": f"{job_id}/{fname}",
                    "isVideo": baked or ext in VIDEO_EXTS,
                    "baked": bool(baked),
                    "startSec": round(rel_s, 3),
                    "sourceIn": float(shot.get("clip_in") or 0),
                    "sourceOut": shot.get("clip_out"),
                    "speed": float(shot.get("speed") or 1),
                    "phase": phase,
                    "hardCut": bool(shot.get("hard_cut")),
                    "transition": transition,
                    "durationSec": round(rel_e - rel_s, 3),
                }
            )
    else:
        seg = total_dur / float(n)
        for idx, (p, _) in enumerate(entries):
            ext = Path(p).suffix.lower() or ".png"
            fname = f"clip_{idx:02d}{ext}"
            _stage_file(p, public_job_dir / fname)
            clips.append(
                {
                    "file": f"{job_id}/{fname}",
                    "isVideo": ext in VIDEO_EXTS,
                    "startSec": round(idx * seg, 3),
                    "durationSec": round(seg, 3),
                }
            )
    return clips


def _normalize_cues_for_remotion(
    full_subtitles: Optional[List[Tuple[Any, ...]]],
    start_sec: float,
    duration_sec: float,
) -> List[Dict[str, Any]]:
    """將 Dreamer Studio 字幕 tuple 清單轉成相對於剪輯起點的 Remotion LyricCue JSON。"""
    cues: List[Dict[str, Any]] = []
    if not full_subtitles:
        return cues
    s0 = max(0.0, float(start_sec or 0.0))
    end_limit = float(duration_sec) + 0.25

    for item in full_subtitles:
        if not item or len(item) < 3:
            continue
        try:
            st = float(item[0]) - s0
            ed = float(item[1]) - s0
        except (TypeError, ValueError):
            continue
        text = str(item[2] or "").strip()
        sub = str(item[3] or "").strip() if len(item) >= 4 else ""
        if not text:
            continue
        if ed <= 0.0 or st >= end_limit:
            continue
        cues.append(
            {
                "start": round(max(0.0, st), 3),
                "end": round(min(end_limit, max(st + 0.2, ed)), 3),
                "text": text,
                "sub": sub,
            }
        )
    return cues


def build_remotion_props(
    *,
    width: int,
    height: int,
    fps: int,
    duration_sec: float,
    audio_rel: str,
    audio_start_sec: float,
    media_rel: str,
    media_is_video: bool,
    font_rel: str,
    song_title: str,
    full_subtitles: Optional[List[Tuple[Any, ...]]],
    style_cfg: Dict[str, Any],
    wave_frames: List[List[float]],
    storyboard_clips: Optional[List[Dict[str, Any]]] = None,
    fallback_font_rel: str = "",
    sans_font_rel: str = "",
    ending_sfx_rel: str = "",
    brand_right_logo_rel: str = "",
    overlay_clips: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """組裝傳入 Remotion `EditorialPosterMV` / `LuxuryPlayerCardMV` 的完整 props 字典。"""
    fps_i = max(1, int(fps))
    cfg = style_cfg or {}
    ending_fx_key = normalize_ending_effect_key(cfg.get("ending_effect", "none"))
    ending_fx_dur = get_ending_effect_duration(ending_fx_key)
    end_black_tail = (
        2.5
        if (ending_fx_key != "none" and int(width) >= int(height) and bool(cfg.get("enable_end_black_tail", False)))
        else 0.0
    )
    total_render_sec = max(0.5, float(duration_sec)) + end_black_tail
    dur_frames = max(1, int(math.ceil(total_render_sec * fps_i)))
    tx, ty, wy, sy = _normalize_remotion_offsets(cfg, int(height))

    return {
        "width": int(width),
        "height": int(height),
        "fps": fps_i,
        "durationInFrames": dur_frames,
        "audioFile": audio_rel,
        "audioStartSec": round(max(0.0, float(audio_start_sec or 0.0)), 3),
        "totalDurationSec": round(max(float(duration_sec), float(cfg.get("total_duration_sec", duration_sec) or duration_sec)), 3),
        "bpm": int(round(float(cfg.get("bpm", 0) or 0))),
        "mediaFile": media_rel,
        "mediaIsVideo": bool(media_is_video),
        "storyboardClips": list(storyboard_clips or []),
        "overlayClips": list(overlay_clips or []),
        "transitionStyle": _map_transition_style(cfg),
        "particleStyle": _map_particle_style(cfg),
        "localFontFile": font_rel,
        "fallbackFontFile": fallback_font_rel,
        "sansFontFile": sans_font_rel,
        "songTitle": str(song_title or "").strip(),
        "posterSubtitle": str(cfg.get("poster_subtitle", "") or "").strip(),
        "brandLeft": str(cfg.get("poster_brand_left", "") or "").strip(),
        "brandRight": str(cfg.get("poster_brand_right", "") or "").strip(),
        "brandRightLogoFile": brand_right_logo_rel,
        "enableSubtitles": bool(cfg.get("enable_subtitles", False)),
        "subtitles": _normalize_cues_for_remotion(full_subtitles, audio_start_sec, duration_sec),
        "enableWave": bool(cfg.get("enable_wave", True)),
        "waveFrames": wave_frames,
        "titleOffsetX": tx,
        "titleOffsetY": ty,
        "waveOffsetY": wy,
        "waveWidthPct": max(35, min(100, int(cfg.get("wave_width_pct", 86) or 86))),
        "subOffsetY": sy,
        "bgMotion": _map_bg_motion(cfg),
        "bgBlurPx": max(0, min(60, int(round(float(cfg.get("remotion_bg_blur", 18) if cfg.get("remotion_bg_blur") is not None else 18))))),
        "colorGrade": _map_color_grade(cfg),
        "endingEffect": ending_fx_key,
        "endingEffectDurationSec": round(float(ending_fx_dur), 3),
        "endingSfxFile": ending_sfx_rel,
        "endBlackTailSec": round(float(end_black_tail), 3),
    }


def _terminate_process_tree(proc: subprocess.Popen) -> None:
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=0x08000000,
                timeout=10,
            )
        else:
            proc.terminate()
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def _process_lines(proc, cancel_event=None):
    """Yield output lines, and notice a cancel or a hang also while the process says nothing."""
    lines: "queue.Queue[Optional[str]]" = queue.Queue()

    def read():
        with proc.stdout:
            for raw in proc.stdout:
                lines.put(raw.strip())
        lines.put(None)

    threading.Thread(target=read, name="dreamer-remotion-output", daemon=True).start()
    heard, ended = time.monotonic(), None
    while True:
        if cancel_event is not None and cancel_event.is_set():
            _terminate_process_tree(proc)
            raise InterruptedError("使用者已取消 Remotion 渲染。")
        try:
            line = lines.get(timeout=0.2)
        except queue.Empty:
            now = time.monotonic()
            if proc.poll() is not None:
                ended = ended or now
                if now - ended > 2:  # A leftover browser may still hold the pipe open.
                    return
            elif now - heard > STALLED_SECONDS:
                _terminate_process_tree(proc)
                raise RuntimeError(f"Remotion 超過 {STALLED_SECONDS // 60} 分鐘沒有任何回應，已停止。")
            continue
        if line is None:
            return
        heard = time.monotonic()
        yield line


@writes_safely
def render_mv_with_remotion(
    *,
    audio_path: Optional[str],
    visual_path: Optional[str],
    song_title: str,
    full_subtitles: Optional[List[Tuple[Any, ...]]],
    style_cfg: Dict[str, Any],
    output_path: str,
    start_sec: float = 0.0,
    end_sec: Optional[float] = None,
    progress_callback: Optional[Callable[[str, int], None]] = None,
    cancel_event: Optional[threading.Event] = None,
    still_frame: Optional[int] = None,
    project_dir: Optional[Path] = None,
    crf: int = 18,
) -> str:
    """
    透過 Remotion 商業排版引擎渲染完整 MP4 影片或指定幀靜態 PNG 海報。

    - 當 `still_frame` 為整數時呼叫 `npx remotion still` 產出 PNG（供快速視覺預覽與自檢）
    - 當 `still_frame` 為 None 時呼叫 `npx remotion render` 產出 H.264 MP4
    """
    proj = Path(project_dir) if project_dir else get_remotion_project_dir()
    node_exe = _node_executable()
    if not node_exe or not is_remotion_available(proj):
        raise RuntimeError(
            "Remotion 商業渲染環境尚未就緒（請確認已安裝 Node.js 並在 remotion_renderer/ 執行 npm install）。"
        )

    out_abs = Path(output_path).resolve()
    out_abs.parent.mkdir(parents=True, exist_ok=True)

    cfg = dict(style_cfg or {})
    width = int(cfg.get("width", 1080) or 1080)
    height = int(cfg.get("height", 1920) or 1920)
    fps = int(cfg.get("fps", 30) or 30)
    wave_scale = float(cfg.get("wave_scale", 1.0) or 1.0)

    if progress_callback:
        progress_callback("✨ Remotion 準備素材與音訊頻譜...", 5)

    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("使用者已取消 Remotion 渲染。")

    # 1. 計算逐幀音浪頻譜（若無音訊則使用指定或預設長度）
    if audio_path and os.path.isfile(audio_path):
        wave_frames, duration_sec = build_remotion_wave_frames(
            audio_path,
            fps=fps,
            start_sec=start_sec,
            end_sec=end_sec,
            num_bands=48,
            wave_scale=wave_scale,
        )
    else:
        duration_sec = max(1.0, float((end_sec or 6.0) - float(start_sec or 0.0)))
        wave_frames = []

    if progress_callback:
        progress_callback("✨ Remotion 暫存字體與視覺素材...", 12)

    job_id = f"_job_{uuid.uuid4().hex[:10]}"
    public_job_dir = proj / "public" / job_id
    proc = None
    props_tmp_path: Optional[Path] = None
    converted: List[str] = []

    try:
        public_job_dir.mkdir(parents=True, exist_ok=True)
        visual_path = _without_hdr(cfg, visual_path, converted)

        # 2. 暫存背景圖/影片與多分鏡腳本素材
        media_rel = ""
        media_is_video = False
        single_bg = not cfg.get("storyboard_items") and not cfg.get("storyboard_paths")
        visual_start = 0.0 if single_bg and cfg.get("clip_relative_background") else start_sec
        if (single_bg and visual_path and Path(visual_path).suffix.lower() in VIDEO_EXTS
                and (visual_start > 0 or cfg.get("video_loop_mode") in ("freeze", "pingpong", "crossfade"))):
            cfg["storyboard_items"] = [dict(path=visual_path,start_sec=0)]
        storyboard_clips = _stage_storyboard_clips(
            cfg, public_job_dir, job_id, start_sec=visual_start, duration_sec=duration_sec, cancel_event=cancel_event
        )
        if not storyboard_clips and visual_path and os.path.isfile(visual_path):
            ext = Path(visual_path).suffix.lower() or ".png"
            media_is_video = ext in VIDEO_EXTS
            media_name = f"backdrop{ext}"
            _stage_file(visual_path, public_job_dir / media_name)
            media_rel = f"{job_id}/{media_name}"

        # 2.5 覆蓋軌：與其他引擎同一份繪製程式，逐幀輸出成透明圖片交給排版引擎疊放
        overlay_clips = []
        if cfg.get("overlay_items"):
            from core.overlay_track import stage
            if progress_callback:
                progress_callback("✨ Remotion 準備覆蓋軌...", 15)
            overlay_clips = stage(
                cfg["overlay_items"], width, height, fps, float(start_sec or 0.0),
                max(1, int(round(duration_sec * fps))), str(public_job_dir / "overlay"), f"{job_id}/overlay",
                lambda: cancel_event is not None and cancel_event.is_set())

        # 3. 暫存音訊（still 模式不需要解碼音訊，跳過以提速）
        audio_rel = ""
        if still_frame is None and audio_path and os.path.isfile(audio_path):
            a_ext = Path(audio_path).suffix.lower() or ".mp3"
            audio_name = f"audio{a_ext}"
            _stage_file(audio_path, public_job_dir / audio_name)
            audio_rel = f"{job_id}/{audio_name}"

        # 3.5 暫存或合成片尾收束音效（CRT 關機 0.45s / 中心漩渦坍縮 0.60s）
        ending_sfx_rel = ""
        ending_fx_key = normalize_ending_effect_key(cfg.get("ending_effect", "none"))
        if still_frame is None and ending_fx_key != "none" and bool(cfg.get("enable_ending_sfx", True)):
            user_sfx = str(cfg.get("ending_sfx_path") or "").strip()
            if user_sfx and os.path.isfile(user_sfx):
                sfx_ext = Path(user_sfx).suffix.lower() or ".wav"
                sfx_name = f"ending_sfx{sfx_ext}"
                _stage_file(user_sfx, public_job_dir / sfx_name)
                ending_sfx_rel = f"{job_id}/{sfx_name}"
            else:
                sfx_dst = public_job_dir / "ending_sfx.wav"
                try:
                    synthesize_ending_sfx_wav(ending_fx_key, str(sfx_dst))
                    ending_sfx_rel = f"{job_id}/ending_sfx.wav"
                except Exception:
                    ending_sfx_rel = ""

        # 3.6 暫存右上角頻道 Logo 圖片（支援透明底 PNG / WebP / JPG）
        brand_right_logo_rel = ""
        logo_src = str(cfg.get("brand_right_logo_path") or "").strip()
        if logo_src and os.path.isfile(logo_src):
            l_ext = Path(logo_src).suffix.lower() or ".png"
            logo_name = f"brand_right_logo{l_ext}"
            _stage_file(logo_src, public_job_dir / logo_name)
            brand_right_logo_rel = f"{job_id}/{logo_name}"

        # 4. 暫存主字體（ShipporiMincho-Bold / LXGWWenKaiTC-Bold）與繁中備援粗宋體（NotoSerifTC-VF.ttf）
        font_rel = ""
        fallback_font_rel = ""
        font_path = _resolve_remotion_primary_font(cfg)
        if font_path and os.path.isfile(font_path):
            f_ext = Path(font_path).suffix.lower() or ".ttf"
            font_name = f"serif_font{f_ext}"
            _stage_file(font_path, public_job_dir / font_name)
            font_rel = f"{job_id}/{font_name}"

        bundled_fonts = Path(__file__).resolve().parent.parent / "assets" / "fonts"
        win_fonts = os.path.join(os.environ.get("WINDIR") or "C:\\Windows", "Fonts")
        for fb_cand in (
            os.path.join(win_fonts, "NotoSerifTC-VF.ttf"),
            str(bundled_fonts / "LXGWWenKaiTC-Bold.ttf"),
            os.path.join(win_fonts, "msjhbd.ttc"),
        ):
            if os.path.isfile(fb_cand) and os.path.abspath(fb_cand) != os.path.abspath(font_path or ""):
                fb_ext = Path(fb_cand).suffix.lower() or ".ttf"
                _stage_file(fb_cand, public_job_dir / f"serif_fallback{fb_ext}")
                fallback_font_rel = f"{job_id}/serif_fallback{fb_ext}"
                break

        sans_font_rel = ""
        for sf_name in ("Montserrat-Light.ttf", "Montserrat-Regular.ttf"):
            sf_cand = bundled_fonts / sf_name
            if sf_cand.is_file():
                _stage_file(str(sf_cand), public_job_dir / "sans_ui.ttf")
                sans_font_rel = f"{job_id}/sans_ui.ttf"
                break

        comp_id = _resolve_remotion_composition_id(cfg)
        props = build_remotion_props(
            width=width,
            height=height,
            fps=fps,
            duration_sec=duration_sec,
            audio_rel=audio_rel,
            audio_start_sec=start_sec,
            media_rel=media_rel,
            media_is_video=media_is_video,
            font_rel=font_rel,
            song_title=song_title,
            full_subtitles=full_subtitles,
            style_cfg=cfg,
            wave_frames=wave_frames,
            storyboard_clips=storyboard_clips,
            fallback_font_rel=fallback_font_rel,
            sans_font_rel=sans_font_rel,
            ending_sfx_rel=ending_sfx_rel,
            brand_right_logo_rel=brand_right_logo_rel,
            overlay_clips=overlay_clips,
        )

        with tempfile.NamedTemporaryFile(
            mode="w",
            suffix=".json",
            prefix="remotion_props_",
            encoding="utf-8",
            delete=False,
        ) as tf:
            json.dump(props, tf, ensure_ascii=False)
            props_tmp_path = Path(tf.name)

        if still_frame is not None:
            safe_frame = max(0, min(props["durationInFrames"] - 1, int(still_frame)))
            cmd = [
                node_exe,
                str(proj / "node_modules/@remotion/cli/remotion-cli.js"),
                "still",
                comp_id,
                str(out_abs),
                f"--props={props_tmp_path}",
                f"--frame={safe_frame}",
            ]
        else:
            cmd = [
                node_exe,
                str(proj / "node_modules/@remotion/cli/remotion-cli.js"),
                "render",
                comp_id,
                str(out_abs),
                f"--props={props_tmp_path}",
                "--codec=h264",
                f"--crf={int(crf)}",
                "--pixel-format=yuv420p",
                "--color-space=bt709",
            ]

        if progress_callback:
            label = "✨ Remotion 渲染商業海報靜態幀..." if still_frame is not None else "✨ Remotion 啟動商業海報影片渲染..."
            progress_callback(label, 18)

        creationflags = 0x08000000 if os.name == "nt" else 0
        proc = subprocess.Popen(
            cmd,
            cwd=str(proj),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=creationflags,
        )

        tail_logs: List[str] = []
        last_pct = 18

        for line in _process_lines(proc, cancel_event):
            if line:
                tail_logs.append(line)
                if len(tail_logs) > 40:
                    tail_logs.pop(0)

            m = _PROGRESS_RE.search(line)
            if m and progress_callback:
                pct = min(100, max(0, int(m.group(1))))
                mapped = 18 + int(pct * 0.80)
                if mapped > last_pct:
                    last_pct = mapped
                    progress_callback(f"✨ Remotion 商業排版渲染中 ({pct}%)...", mapped)

        ret = proc.wait()
        if ret != 0 or not out_abs.is_file():
            err_tail = "\n".join(tail_logs[-12:])
            raise RuntimeError(f"Remotion 渲染失敗（exit={ret}）：\n{err_tail}")

        if still_frame is None and style_cfg.get("enable_prelude"):
            from core.cinematic.prelude import apply_external
            apply_external(out_abs, style_cfg, audio_path, visual_path, song_title,
                           full_subtitles, start_sec, end_sec,
                           lambda pct, msg: progress_callback(msg, 98) if progress_callback else None,
                           cancel_event)
        if still_frame is None:
            from core.render_engine import verify_rendered_mp4
            verify_rendered_mp4(
                str(out_abs),
                expected_duration=props["durationInFrames"] / props["fps"],
                require_audio=bool(audio_rel),
                visual_path=str(visual_path or ""),
                audio_path=str(audio_path or ""),
                audio_start=float(start_sec or 0.0),
            )
        if progress_callback:
            progress_callback("✅ Remotion 商業排版渲染完成！", 100)

        return str(out_abs)
    finally:
        if proc is not None and proc.poll() is None:
            _terminate_process_tree(proc)
        if props_tmp_path is not None:
            try:
                props_tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
        shutil.rmtree(public_job_dir, ignore_errors=True)
        for path in converted:
            Path(path).unlink(missing_ok=True)
