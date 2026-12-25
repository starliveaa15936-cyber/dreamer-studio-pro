# -*- coding: utf-8 -*-
"""
Dreamer Studio Pro — 高畫質 MV 渲染引擎（單處理序 + 多核心分段平行渲染）。

重點改進：
1. 徹底解決 MoviePy TEMP_MPY 桌面殘留：暫存音軌強制導向系統 tempdir，並於 finally 清理。
2. 支援長片（>= 20s）多處理序平行渲染：動態依可用記憶體決定 worker 數（上限 4），
   每個分段於邊界做 10 幀 PeakHoldTracker 暖機，最後以 FFmpeg 無損串接並一次混音，
   零音訊接縫且顯著縮短 1080p 高畫質合成時間。
3. 隨時回應 cancel_event 立即終止所有子處理序，所有錯誤完整記錄至 dreamer.log。
"""

import ctypes
import hashlib
import json
import math
import multiprocessing
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from typing import Callable, Dict, List, Optional, Tuple

import numpy as np
from PIL import Image

# moviepy 延遲載入：避免開程式啟動階段耗費 0.6~5 秒載入 imageio/moviepy 相依樹
def _get_moviepy_classes():
    try:
        from moviepy import AudioFileClip, VideoFileClip
    except ImportError:
        from moviepy.editor import AudioFileClip, VideoFileClip
    return AudioFileClip, VideoFileClip


def VideoFileClip(*args, **kwargs):
    _, _VFC = _get_moviepy_classes()
    from core.video_reader import guard_reader
    return guard_reader(_VFC(*args, **kwargs))


def AudioFileClip(*args, **kwargs):
    _AFC, _ = _get_moviepy_classes()
    return _AFC(*args, **kwargs)

try:
    from proglog import ProgressBarLogger as BASE_LOGGER
except Exception:
    class BASE_LOGGER:
        def __init__(self):
            self.state = {}

        def callback(self, **changes):
            pass

from core.audio_io import load_audio_mono_ffmpeg
from core.bt709 import TO_BT709
from core.hdr import curve, filters, repair
from core import shot_grade
from core.overlay_track import OverlayTrack
from core.shot_effects import gpu_view, has_camera, transform, playback
from core.still import open_still
from core.beat_analyzer import (
    analyze_audio_rhythm,
    plan_storyboard_schedule,
    sample_rhythm_at,
    sample_storyboard_blend_ex,
)
from core.config import (
    is_bg_motion_static,
    is_high_quality_mode,
    normalize_bg_motion_key,
    normalize_ending_effect_key,
    normalize_particle_style_key,
    normalize_short_cta_style_key,
    normalize_short_cta_timing_key,
    normalize_storyboard_transition_key,
    normalize_wave_style_key,
)
from core.ending_sfx import synthesize_ending_sfx_wav
from core.gpu_compositor import compute_motion_uv_params, create_gpu_compositor
from core.logging_utils import get_logger
from core.lyrics_ops import build_word_timing_map, clean_filename, slice_subtitles_and_words
from core.safe_output import RenderVerifyError, writes_safely
from lyrics_aligner import get_ffmpeg_exe
from mv_renderer import (
    PeakHoldTracker,
    SubtitleLayerCache,
    apply_background_treatment,
    apply_cpu_color_grade,
    apply_ending_effect_to_frame,
    blend_storyboard_frames,
    build_atmosphere_overlay,
    build_vinyl_cd_assets,
    compute_log_spectrum,
    cover_resize,
    create_default_studio_backdrop,
    detect_smart_focal_point,
    draw_beat_particles_on_overlay,
    draw_cd_on_overlay,
    draw_cinema_letterbox_on_overlay,
    draw_editorial_poster_on_overlay,
    draw_intro_title_card_on_overlay,
    draw_progress_bar_on_overlay,
    draw_short_cta_on_overlay,
    draw_subtitle_on_overlay,
    draw_watermark_on_overlay,
    draw_waveform_on_overlay,
    get_canvas_size,
    get_default_layout_positions,
    get_ending_effect_duration,
    get_theme_colors,
    load_font,
    load_serif_font,
    prepare_animated_bg_base,
    prepare_watermark_asset,
    render_animated_bg_frame,
)

logger = get_logger("render_engine")

_NVENC_CACHE: Optional[bool] = None


def compute_video_loop_sample(t_local, dur, loop_mode="crossfade", fade_sec=.6, clip_in=0., clip_out=None, speed=1., reverse=False):
    first, second, mix = _forward_sample(t_local,dur,loop_mode,fade_sec,clip_in,clip_out,speed)
    if not reverse:
        return first, second, mix
    start = max(0.,min(float(clip_in or 0),max(0.,dur-.1)))
    end = min(dur,clip_out) if clip_out and clip_out > start+.1 else dur
    def reflect(pos):
        return max(start, end-.03-(pos-start))
    return reflect(first), reflect(second) if second is not None else None, mix


def _forward_sample(
    t_local: float,
    dur: float,
    loop_mode: str = "crossfade",
    fade_sec: float = 0.6,
    clip_in: float = 0.0,
    clip_out: Optional[float] = None,
    speed: float = 1.0,
) -> Tuple[float, Optional[float], float]:
    """
    計算短片背景的無縫循環取樣時間（支援片段 In/Out 精剪與 0.25x~4.0x 播速）：
    - 'loop'      : 標準從頭重播（t % sub_dur）
    - 'pingpong'  : 來回無縫循環（0 -> sub_dur -> 0，完全消除跳幀且零額外取幀開銷）
    - 'crossfade' : 頭尾柔化接縫循環（結尾 fade_sec 與開頭平滑淡入淡出融合）
    回傳：(t_primary, t_secondary_or_None, blend_alpha_0_to_1)
    """
    full_d = max(0.05, float(dur))
    c_in = max(0.0, min(float(clip_in or 0.0), max(0.0, full_d - 0.1)))
    if clip_out is not None and float(clip_out) > c_in + 0.1:
        c_out = min(full_d, float(clip_out))
    else:
        c_out = full_d
    d = max(0.05, c_out - c_in)
    spd = max(0.25, min(4.0, float(speed or 1.0)))
    t_pos = max(0.0, float(t_local)) * spd
    safe_max = max(0.0, d - 0.03)
    mode = str(loop_mode or "crossfade").strip().lower()

    if mode == "freeze":
        return c_in + min(t_pos, safe_max), None, 0.0

    if mode == "pingpong":
        span = max(0.05, safe_max)
        cyc = t_pos % (2.0 * span)
        t_pp = cyc if cyc <= span else (2.0 * span - cyc)
        return c_in + min(safe_max, max(0.0, t_pp)), None, 0.0

    if mode == "crossfade":
        f = min(float(fade_sec), d * 0.25)
        if f > 0 and d > f * 2.2:
            eff = d - f
            if t_pos < f:
                return c_in + min(safe_max, t_pos), None, 0.0
            u = (t_pos - f) % eff
            t1 = f + u
            if u >= eff - f:
                raw_a = (u - (eff - f)) / f
                raw_a = max(0.0, min(1.0, raw_a))
                alpha = raw_a * raw_a * (3.0 - 2.0 * raw_a)
                t2 = min(safe_max, max(0.0, u - (eff - f)))
                return c_in + min(safe_max, t1), c_in + t2, float(alpha)
            return c_in + min(safe_max, t1), None, 0.0

    return c_in + min(safe_max, t_pos % d), None, 0.0


def probe_media_info(media_path: str) -> Dict:
    """
    使用內建 FFmpeg 探測影音檔資訊（不依賴獨立 ffprobe.exe，100% 離線相容）：
    回傳：{'exists', 'size_bytes', 'duration', 'has_video', 'has_audio', 'is_hdr'}
    """
    info: Dict = {
        "exists": False,
        "size_bytes": 0,
        "duration": 0.0,
        "has_video": False,
        "has_audio": False,
        "is_hdr": False,
        "hdr_curve": "",
    }
    if not media_path or not os.path.exists(media_path):
        return info
    info["exists"] = True
    try:
        info["size_bytes"] = int(os.path.getsize(media_path))
    except OSError:
        info["size_bytes"] = 0

    ffmpeg_exe = get_ffmpeg_exe()
    creationflags = 0x08000000 if os.name == "nt" else 0
    try:
        proc = subprocess.run(
            [ffmpeg_exe, "-hide_banner", "-i", media_path],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=creationflags,
            timeout=15,
        )
        stderr_txt = proc.stderr.decode("utf-8", errors="ignore")
    except Exception:
        return info

    import re as _re
    m_dur = _re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", stderr_txt)
    if m_dur:
        info["duration"] = int(m_dur.group(1)) * 3600.0 + int(m_dur.group(2)) * 60.0 + float(m_dur.group(3))
    info["has_video"] = bool(_re.search(r"Stream\s+#\d+:\d+.*Video:", stderr_txt))
    info["has_audio"] = bool(_re.search(r"Stream\s+#\d+:\d+.*Audio:", stderr_txt))

    low_err = stderr_txt.lower()
    # 僅以明確 HDR 傳輸曲線／色域標記判定（避免 10-bit SDR yuv420p10le 被誤判做色調映射發暗）
    info["hdr_curve"] = curve("".join(re_line for re_line in low_err.splitlines() if "video:" in re_line))
    info["is_hdr"] = info["has_video"] and bool(info["hdr_curve"])
    return info


def plays_to_the_end(path: str) -> bool:
    """影片最後幾秒的畫面和聲音都解得出來。寫到一半的檔案，開頭仍可能寫著完整長度，所以要看結尾。"""
    cmd = [get_ffmpeg_exe(), "-nostdin", "-v", "error", "-sseof", "-3", "-i", path,
           "-map", "0:v:0", "-map", "0:a:0", "-f", "framecrc", "-"]
    try:
        done = subprocess.run(cmd, capture_output=True, timeout=60, creationflags=0x08000000 if os.name == "nt" else 0)
    except (OSError, subprocess.TimeoutExpired):  # 沒檢查成不等於壞掉，不能因此蓋掉成品
        logger.warning("無法檢查影片：%s", path, exc_info=True)
        return True
    streams = {line.split(b",", 1)[0].strip() for line in done.stdout.splitlines() if not line.startswith(b"#")}
    return done.returncode == 0 and not done.stderr.strip() and streams >= {b"0", b"1"}


def convert_hdr_video_to_sdr(src_path: str, dst_path: str, timeout_sec: float = 180.0) -> str:
    """
    將 HDR 或廣色域影片轉為標準 BT.709 SDR（中間調與膚色維持原亮度，只壓縮高光）。
    """
    ffmpeg_exe = get_ffmpeg_exe()
    creationflags = 0x08000000 if os.name == "nt" else 0
    vf_candidates = [*filters(probe_media_info(src_path).get("hdr_curve") or "smpte2084"),
                     "format=yuv420p,eq=contrast=1.08:saturation=1.18"]
    for vf in vf_candidates:
        cmd = [
            ffmpeg_exe, "-y", "-hide_banner", "-loglevel", "error",
            "-i", src_path,
            "-an",
            "-vf", vf,
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "17",
            "-pix_fmt", "yuv420p",
            # 明確標記為 BT.709 SDR，避免退回濾鏡沿用來源的 bt2020 標籤而被再次誤判為 HDR
            "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
            dst_path,
        ]
        try:
            proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=creationflags, timeout=timeout_sec)
            if proc.returncode == 0 and os.path.exists(dst_path) and os.path.getsize(dst_path) > 1024:
                return dst_path
        except Exception:
            logger.warning("HDR→SDR 轉換失敗（%s），嘗試下一種濾鏡", vf.split(",")[0], exc_info=True)
        if os.path.exists(dst_path):
            try:
                os.remove(dst_path)
            except OSError:
                pass
    return src_path


_SDR_CACHE_PREFIX = "dreamer_sdr_"
_SDR_CACHE_MAX_AGE_SEC = 24 * 3600.0


def _sdr_cache_path(src_path: str) -> Optional[str]:
    """同一支來源影片（路徑＋大小＋修改時間）對應固定的 SDR 暫存檔名，主程序與所有平行工作程序共用。"""
    try:
        st = os.stat(src_path)
    except OSError:
        return None
    key = f"2|{os.path.normcase(os.path.abspath(src_path))}|{st.st_size}|{st.st_mtime_ns}"
    digest = hashlib.sha1(key.encode("utf-8", errors="replace")).hexdigest()[:16]
    return os.path.join(tempfile.gettempdir(), f"{_SDR_CACHE_PREFIX}{digest}.mp4")


def prepare_sdr_video(src_path: str, allow_convert: bool = True) -> Tuple[str, bool]:
    """
    取得可直接合成的影片路徑：非 HDR 回傳原檔；HDR 則回傳共用的 SDR 暫存檔（已存在就直接重用）。
    allow_convert=False 時只查快取、不轉檔（平行工作程序用，避免每個程序各轉一次）。
    回傳 (path, created_now)：created_now 表示這次呼叫新產生了暫存檔，呼叫端負責在渲染結束後刪除。
    """
    cache_p = _sdr_cache_path(src_path)
    if cache_p and os.path.exists(cache_p) and os.path.getsize(cache_p) > 1024:
        return cache_p, False
    if not allow_convert or not cache_p:
        return src_path, False
    info = probe_media_info(src_path)
    if not info.get("is_hdr"):
        return src_path, False
    logger.info("偵測到 HDR 影片背景，自動執行 HDR→SDR 色調映射：%s", os.path.basename(src_path))
    part_p = f"{cache_p[:-4]}.{os.getpid()}.part.mp4"
    timeout_sec = max(180.0, float(info.get("duration") or 0.0) * 4.0)
    out = convert_hdr_video_to_sdr(src_path, part_p, timeout_sec=timeout_sec)
    if out != part_p:
        logger.warning("HDR→SDR 轉換未成功，改用原影片合成（畫面可能偏灰）：%s", os.path.basename(src_path))
        return src_path, False
    try:
        os.replace(part_p, cache_p)
    except OSError:
        return part_p, True
    return cache_p, True


def cleanup_stale_sdr_cache(max_age_sec: float = _SDR_CACHE_MAX_AGE_SEC) -> int:
    """刪除暫存資料夾中過期的 HDR→SDR 暫存影片（含舊版每程序各留一份的檔案與中斷殘留），回傳刪除數量。"""
    tmp_dir = tempfile.gettempdir()
    removed = 0
    now = time.time()
    try:
        names = os.listdir(tmp_dir)
    except OSError:
        return 0
    for name in names:
        if not (name.startswith(_SDR_CACHE_PREFIX) and name.endswith(".mp4")):
            continue
        p = os.path.join(tmp_dir, name)
        try:
            if now - os.path.getmtime(p) >= max_age_sec:
                os.remove(p)
                removed += 1
        except OSError:
            continue
    return removed


def _is_black_video(path: str, duration: float, level: int = 24) -> bool:
    """抽樣畫面是否幾乎全黑。長片只解關鍵影格，短片每秒取 2 格。"""
    long_clip = duration > 60.0
    cmd = [get_ffmpeg_exe(), "-v", "error", *(["-skip_frame", "nokey"] if long_clip else []), "-i", path, "-an",
           "-vf", ("" if long_clip else "fps=2,") + "scale=160:90,format=gray", "-fps_mode", "passthrough",
           "-f", "rawvideo", "-"]
    proc = subprocess.run(cmd, capture_output=True, timeout=600, creationflags=0x08000000 if os.name == "nt" else 0)
    if proc.returncode != 0:
        raise RenderVerifyError(f"輸出驗片失敗：影片無法完整解碼（{proc.stderr.decode('utf-8', 'replace').strip()[-300:]}）")
    count = len(proc.stdout) // (160 * 90)
    if not count:
        return False
    peaks = np.frombuffer(proc.stdout, np.uint8)[: count * 160 * 90].reshape(count, -1).max(axis=1)
    return bool((peaks <= level).mean() >= 0.9)


def _audio_peak_and_length(path: str, start: float = 0.0, length: float = 0.0) -> Tuple[float, float]:
    """回傳 (最大音量 dB, 實際音訊秒數)；只解碼音訊，整首歌約一秒。"""
    trim = f"atrim=start={start:.3f}" + (f":duration={length:.3f}" if length > 0 else "") + ",volumedetect"
    proc = subprocess.run(
        [get_ffmpeg_exe(), "-hide_banner", "-nostats", "-i", path, "-vn", "-af", trim, "-f", "null", "-"],
        capture_output=True, timeout=600, creationflags=0x08000000 if os.name == "nt" else 0)
    text = proc.stderr.decode("utf-8", "replace")
    if proc.returncode != 0:
        raise RenderVerifyError(f"輸出驗片失敗：音訊無法完整解碼（{text.strip()[-300:]}）")
    peak = re.search(r"max_volume:\s*(-?[\d.]+|-inf) dB", text)
    times = re.findall(r"time=(\d+):(\d+):([\d.]+)", text)
    seconds = sum(float(v) * k for v, k in zip(times[-1], (3600, 60, 1))) if times else 0.0
    return (float(peak.group(1)) if peak else -91.0), seconds


def _is_dark_source(path: Optional[str]) -> bool:
    """使用者本來就選了全黑（或極暗）背景時，成品全黑不算錯誤。空字串代表沒有選背景；None 代表呼叫端不知道。"""
    if path == "":
        return True
    if path is None or not os.path.isfile(path):
        return False
    if path.lower().endswith(_VIDEO_EXTS):
        return _is_black_video(path, float(probe_media_info(path)["duration"]), level=100)
    return max(hi for _, hi in open_still(path).getextrema()) <= 100


def verify_rendered_mp4(
    output_path: str,
    expected_duration: float = 0.0,
    require_audio: bool = True,
    visual_path: Optional[str] = None,
    audio_path: str = "",
    audio_start: float = 0.0,
) -> Dict:
    """
    輸出自動驗片：檔案、影音軌、時長、全黑畫面與無聲。不合格一律拋出 RenderVerifyError。
    visual_path / audio_path 是原始素材，用來排除素材本來就全黑或無聲的情況。
    """
    info = probe_media_info(output_path)
    if not info["exists"] or info["size_bytes"] <= 1024:
        raise RenderVerifyError(f"輸出驗片失敗：檔案不存在或大小異常（{output_path}）")
    if not info["has_video"]:
        raise RenderVerifyError("輸出驗片失敗：成品缺少有效視訊軌")
    if require_audio and not info["has_audio"]:
        raise RenderVerifyError("輸出驗片失敗：成品缺少有效音訊軌")
    tol = max(2.5, expected_duration * 0.02)
    if expected_duration > 1.0 and abs(info["duration"] - expected_duration) > tol:
        raise RenderVerifyError(
            f"輸出驗片失敗：成品長度 {info['duration']:.1f} 秒，預期 {expected_duration:.1f} 秒")
    if _is_black_video(output_path, info["duration"]) and not _is_dark_source(visual_path):
        raise RenderVerifyError("輸出驗片失敗：畫面幾乎全黑")
    if info["has_audio"]:
        peak, seconds = _audio_peak_and_length(output_path)
        if expected_duration > 1.0 and expected_duration - seconds > tol:
            raise RenderVerifyError(f"輸出驗片失敗：聲音只有 {seconds:.1f} 秒，預期 {expected_duration:.1f} 秒")
        if peak <= -60.0:
            source_silent = bool(audio_path) and os.path.isfile(audio_path) and (
                _audio_peak_and_length(audio_path, audio_start, expected_duration)[0] <= -60.0)
            if not source_silent:
                raise RenderVerifyError("輸出驗片失敗：成品沒有聲音")
    mb = info["size_bytes"] / (1024.0 * 1024.0)
    logger.info(
        "✅ 輸出自動驗片通過：%s（%.2fs, %.2f MB, video=%s, audio=%s）",
        os.path.basename(output_path), info["duration"], mb, info["has_video"], info["has_audio"],
    )
    return info


def _sample_video_loop_frame(
    vc,
    t_local: float,
    dur: float,
    loop_mode: str = "crossfade",
    clip_in: float = 0.0,
    clip_out: Optional[float] = None,
    speed: float = 1.0,
    reverse: bool = False,
    fade_sec: float = .6,
) -> np.ndarray:
    """依指定無縫循環模式與 In/Out/播速從 VideoFileClip 取得當前影格 (uint8 RGB)。"""
    t1, t2, alpha = compute_video_loop_sample(
        t_local, dur, loop_mode=loop_mode, clip_in=clip_in, clip_out=clip_out, speed=speed, reverse=reverse, fade_sec=fade_sec,
    )
    f1 = vc.get_frame(t1)
    if t2 is None or alpha <= 0.001:
        return f1
    if alpha >= 0.999:
        return vc.get_frame(t2)
    f2 = vc.get_frame(t2)
    blended = f1.astype(np.float32) * (1.0 - alpha) + f2.astype(np.float32) * alpha
    return np.clip(blended, 0.0, 255.0).astype(np.uint8)


class _CallbackLogger(BASE_LOGGER):
    def __init__(self, callback: Callable[[int, int, float], None]):
        super().__init__()
        self._cb = callback

    def callback(self, **changes):
        for _, v in self.state.get("bars", {}).items():
            total = v.get("total", 0)
            index = v.get("index", 0)
            if total > 0:
                self._cb(index, total, (index / total) * 100.0)


def get_available_ram_gb() -> float:
    """查詢目前可用實體記憶體（GB），用於安全限制平行 worker 數量避免 OOM。"""
    if os.name == "nt":
        try:
            class _MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = _MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                return stat.ullAvailPhys / (1024.0 ** 3)
        except Exception:
            logger.exception("查詢 Windows 可用記憶體失敗")
    return 4.0


def choose_parallel_worker_count(
    duration: float,
    enable_parallel: bool = True,
    use_gpu_codec: bool = False,
) -> int:
    """
    依影片長度、CPU 核心數、可用記憶體與編碼器類型，回傳安全的平行 worker 數（1 表示單處理序）。
    使用 NVENC（h264_nvenc）時將上限收斂至 3，避免觸發消費級 NVIDIA 顯卡的同時編碼 Session 上限或 VRAM 吃緊。
    """
    if not enable_parallel or duration < 20.0:
        return 1
    cpu_cnt = multiprocessing.cpu_count() or 2
    if cpu_cnt < 4:
        return 1
    avail_gb = get_available_ram_gb()
    ram_cap = max(1, int(avail_gb // 0.85))
    hard_cap = 3 if use_gpu_codec else 6
    workers = min(hard_cap, max(1, cpu_cnt // 2), ram_cap)
    return workers if workers >= 2 else 1


def _safe_close_clip(res) -> None:
    """安全關閉 MoviePy Clip / GPU Compositor，修補 MoviePy 2.x 在子行程已結束時漏關 pipe 的句柄洩漏。"""
    if res is None:
        return
    reader = getattr(res, "reader", None)
    proc = getattr(reader, "proc", None) if reader is not None else None
    if proc is not None:
        for pipe_name in ("stdout", "stderr", "stdin"):
            pipe = getattr(proc, pipe_name, None)
            if pipe is not None:
                try:
                    pipe.close()
                except Exception:
                    pass
    close_fn = getattr(res, "close", None) or getattr(res, "release", None)
    if callable(close_fn):
        try:
            close_fn()
        except Exception:
            pass


def _terminate_process_tree(proc) -> None:
    """
    安全終止子處理序與其啟動的所有孫子程序（特別是 Windows 上 MoviePy 內部開啟的 ffmpeg.exe），
    避免按取消後背景殘留 ffmpeg 鎖住暫存檔。
    """
    if proc is None:
        return
    pid = getattr(proc, "pid", None)
    if pid and os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                creationflags=0x08000000,
            )
            return
        except Exception:
            logger.warning("taskkill /T /F 終止程序樹失敗 (pid=%s)，改用 terminate()", pid, exc_info=True)
    try:
        if proc.is_alive():
            proc.terminate()
    except Exception:
        pass


def _drain_result_queue(result_q, results: Dict[int, Tuple[str, str]], chunk_done: Dict[int, int], chunk_totals: Dict[int, int]) -> None:
    """持續清空 result_q，防止子程序剛好在檢查 is_alive 前後結束而漏收成功結果。"""
    while True:
        try:
            status, c_idx, info = result_q.get_nowait()
            results[c_idx] = (status, info)
            if status == "ok":
                chunk_done[c_idx] = chunk_totals.get(c_idx, chunk_done.get(c_idx, 1))
        except Exception:
            break


def _check_nvenc_available() -> bool:
    global _NVENC_CACHE
    if _NVENC_CACHE is not None:
        return _NVENC_CACHE
    try:
        ffmpeg = get_ffmpeg_exe()
        creationflags = 0x08000000 if os.name == "nt" else 0
        proc = subprocess.run(
            [
                ffmpeg, "-hide_banner", "-loglevel", "error",
                "-f", "lavfi", "-i", "color=c=black:s=256x256:d=0.1",
                "-c:v", "h264_nvenc", "-f", "null", "-",
            ],
            capture_output=True,
            timeout=6,
            creationflags=creationflags,
        )
        _NVENC_CACHE = (proc.returncode == 0)
    except Exception:
        _NVENC_CACHE = False
    return _NVENC_CACHE


def _open_audio_clip(audio_path: str):
    """開啟音訊檔（若傳入影片檔則抽取音軌），回傳 (audio_clip, optional_parent_video)。"""
    try:
        return AudioFileClip(audio_path), None
    except Exception:
        parent_v = VideoFileClip(audio_path)
        return parent_v.audio, parent_v


_VIDEO_EXTS = (".mp4", ".mov", ".avi", ".mkv", ".webm", ".m4v", ".wmv", ".ts", ".flv")


def _load_cover_image(path: str) -> Optional[Image.Image]:
    """讀取 CD 封面來源：圖片直接開啟；影片取第 0 秒畫面（與即時預覽 load_visual_cache 相同）。"""
    if not path or not os.path.exists(path):
        return None
    if path.lower().endswith(_VIDEO_EXTS):
        vc = VideoFileClip(path)
        try:
            return Image.fromarray(vc.get_frame(0)).convert("RGBA")
        finally:
            _safe_close_clip(vc)
    return open_still(path).convert("RGBA")


def _build_frame_renderer(
    y_vis: np.ndarray,
    sr_vis: int,
    duration: float,
    visual_path: str,
    cd_cover_path: str,
    display_title: str,
    subtitles: List[Tuple[float, float, str]],
    word_timing_map: Dict,
    style_cfg: dict,
    fd: float,
    cancel_check: Callable[[], bool],
    warmup_start_t: float = 0.0,
    fps: int = 30,
    rhythm_data: Optional[Dict] = None,
    storyboard_schedule: Optional[List[Tuple[float, float, int]]] = None,
    storyboard_time_offset: float = 0.0,
):
    """
    建立高畫質單幀繪製函式 make_frame(t_global)（含多圖故事板平滑轉場與副歌／重拍視覺聯動）。

    storyboard_time_offset：分鏡時間表以「整首歌時間」表示時（例如 9:16 短片從副歌 56.8s 起剪），
    傳入片段起點秒數，讓分鏡切換點與整首歌對齊，而不是從短片第 0 秒重新起算。
    """
    W, H = get_canvas_size(style_cfg["aspect_ratio"])
    # CPU 管線：全片濾鏡夾在壓暗與暗角之間，順序與 GPU 相同
    has_look = str(style_cfg.get("color_grade") or "none") != "none"
    edges = dict(enable_vignette=style_cfg["enable_vignette"], enable_scrim=style_cfg["enable_scrim"])
    edge_overlay = build_atmosphere_overlay(W, H, bg_dim_pct=0, **edges) if has_look else None
    if has_look:
        edges = dict(enable_vignette=False, enable_scrim=False)
    atmo_overlay = build_atmosphere_overlay(W, H, bg_dim_pct=style_cfg["bg_dim"], **edges)

    bg_motion = normalize_bg_motion_key(style_cfg.get("bg_motion", "breathe"))
    is_static = is_bg_motion_static(bg_motion)
    bg_video_clip = None
    open_video_clips: List = []

    # 支援「圖片＋短片混剪」分鏡清單（影片採按需延遲開啟，避免平行多核一次開 32 支 ffmpeg 讀取器！）
    raw_sb_items = style_cfg.get("storyboard_items") or []
    media_entries: List[dict] = []  # [{"type": "video"|"static"|"overscan", "asset": ..., "dur": float, "path": str}]

    def _register_media_entry(path: str, custom=False, shot=None) -> Optional[dict]:
        if not path or not os.path.exists(path):
            return None
        if path.lower().endswith(_VIDEO_EXTS):
            # 影片分鏡不預先開啟 VideoFileClip，等到本分段真正播到該鏡位時才按需開啟！
            return {"type": "video", "asset": None, "dur": 1.0, "path": path}
        try:
            img_raw = open_still(path)
        except Exception:
            logger.warning("略過無法辨識的圖片素材：%s", path, exc_info=True)
            return None
        if is_static or custom:
            bg_resized = cover_resize(img_raw, W, H, resample=Image.LANCZOS)
            # 若將走 GPU Shader，不預先烘焙 atmo_overlay，改交由 GPU 統一套用（避免靜態圖＋影片分鏡轉場瞬間雙重變暗）
            if bool(style_cfg.get("enable_gpu", False)) and bg_motion != "stardust":
                blurred_only = apply_background_treatment(
                    bg_resized, blur_radius=style_cfg["bg_blur"], atmosphere_overlay=None
                ).convert("RGB")
                return {"type": "static_gpu", "asset": blurred_only, "dur": 1.0, "path": path}
            if shot and shot_grade.grade_key(shot):
                # 調色在模糊之後、壓暗與暗角之前，與 GPU 相同
                bg_resized = shot_grade.apply(apply_background_treatment(
                    bg_resized, blur_radius=style_cfg["bg_blur"], atmosphere_overlay=None), shot)
                treated = apply_background_treatment(bg_resized, blur_radius=0, atmosphere_overlay=atmo_overlay)
            else:
                treated = apply_background_treatment(
                    bg_resized, blur_radius=style_cfg["bg_blur"], atmosphere_overlay=atmo_overlay)
            return {"type": "static", "asset": treated.convert("RGB"), "dur": 1.0, "path": path}
        over = prepare_animated_bg_base(
            img_raw, W, H, blur_radius=style_cfg["bg_blur"], overscan=1.14
        ).convert("RGB")
        return {"type": "overscan", "asset": over, "dur": 1.0, "path": path}

    readers = {}

    def _ensure_video_open(ent: dict):
        if ent["path"] in readers:
            first = readers.pop(ent["path"])
            readers[ent["path"]] = first
            ent["dur"] = first["dur"]
            ent["focal_x"] = first.get("focal_x")
            return first["asset"]
        if ent["asset"] is None:
            # Retain the active transition pair plus two recently used videos.
            if len(readers) >= 4:
                stale = readers.pop(next(iter(readers)))
                old_clip = stale["asset"]
                stale["asset"] = None
                open_video_clips[:] = [obj for obj in open_video_clips if obj is not old_clip]
                _safe_close_clip(old_clip)
            src_p = ent["path"]
            # HDR -> SDR 自動防褪色：render_mv_video 已在主程序預先轉好共用暫存檔，這裡只查快取、不重複轉檔
            try:
                src_p, _ = prepare_sdr_video(src_p, allow_convert=False)
            except Exception:
                logger.warning("HDR 快取查詢略過，改用原影片開啟", exc_info=True)

            vc = VideoFileClip(src_p, audio=False)
            ent["asset"] = vc
            ent["dur"] = max(0.1, float(vc.duration or 1.0))
            # 橫向影片轉 9:16 直式時，於首幀鎖定單一智慧主體焦點 X，確保全段構圖穩定不晃動
            if H > W:
                try:
                    f0 = vc.get_frame(min(0.5, ent["dur"] * 0.2))
                    im0 = Image.fromarray(f0)
                    if im0.width > im0.height:
                        ent["focal_x"] = detect_smart_focal_point(im0)[0]
                except Exception:
                    ent["focal_x"] = None
            open_video_clips.append(vc)
            readers[ent["path"]] = ent
        return ent["asset"]

    if raw_sb_items:
        static_assets = {}
        for it in raw_sb_items:
            p = it.get("path") if isinstance(it, dict) else str(it)
            shot = it if isinstance(it,dict) else {}
            cache_key = (p, has_camera(shot), shot_grade.grade_key(shot))
            ent = dict(static_assets[cache_key]) if cache_key in static_assets else _register_media_entry(p, cache_key[1], shot)
            if ent is not None:
                if ent["type"] != "video":
                    static_assets[cache_key] = dict(ent)
                ent["shot"] = shot
                media_entries.append(ent)
    if not media_entries:
        first_ent = _register_media_entry(visual_path) if visual_path else None
        if first_ent is not None:
            media_entries.append(first_ent)
        vis_norm = os.path.normcase(os.path.abspath(visual_path)) if visual_path else ""
        for sp in (style_cfg.get("storyboard_paths") or []):
            if sp and os.path.exists(sp) and os.path.normcase(os.path.abspath(sp)) != vis_norm:
                ent = _register_media_entry(sp)
                if ent is not None:
                    media_entries.append(ent)
    if not media_entries:
        # 兜底：若未指定背景或素材皆失效，改用工作室預設深色漸層底圖，避免 ZeroDivisionError
        fallback_raw = create_default_studio_backdrop(W, H).convert("RGB")
        if is_static:
            treated = apply_background_treatment(
                fallback_raw, blur_radius=style_cfg["bg_blur"], atmosphere_overlay=atmo_overlay
            ).convert("RGB")
            media_entries.append({"type": "static", "asset": treated, "dur": 1.0, "path": ""})
        else:
            over = prepare_animated_bg_base(
                fallback_raw, W, H, blur_radius=style_cfg["bg_blur"], overscan=1.14
            ).convert("RGB")
            media_entries.append({"type": "overscan", "asset": over, "dur": 1.0, "path": ""})

    active_schedule = storyboard_schedule if (storyboard_schedule and media_entries) else None
    sb_time_offset = max(0.0, float(storyboard_time_offset or 0.0))

    # A standalone short background starts at clip zero. Storyboards use song time.
    single_start = 0.0 if style_cfg.get("clip_relative_background") else -sb_time_offset

    def _sample_storyboard(t_local: float):
        """以整首歌時間查詢分鏡，再把各鏡位起點換回本片段的區域時間（影片鏡位的播放位置因此與主片一致）。"""
        ia, sa, ib, sb, alpha = sample_storyboard_blend_ex(active_schedule, t_local + sb_time_offset, crossfade_sec=0.95, shots=raw_sb_items)
        return ia, sa - sb_time_offset, ib, sb - sb_time_offset, alpha

    enable_letterbox = bool(style_cfg.get("enable_letterbox", False))
    enable_intro_card = bool(style_cfg.get("enable_intro_card", False))
    enable_kinetic_chorus = bool(style_cfg.get("enable_kinetic_chorus", True))
    particle_style_key = normalize_particle_style_key(style_cfg.get("particle_style", "none"))
    storyboard_transition_key = normalize_storyboard_transition_key(style_cfg.get("storyboard_transition", "crossfade"))
    ending_fx_key = normalize_ending_effect_key(style_cfg.get("ending_effect", "none"))
    ending_fx_dur = get_ending_effect_duration(ending_fx_key)
    ending_fx_start = max(0.0, float(duration) - ending_fx_dur) if ending_fx_dur > 0.0 else -1.0

    enable_cd = bool(style_cfg.get("enable_cd", True))
    enable_wave = bool(style_cfg.get("enable_wave", True))
    enable_pb = bool(style_cfg.get("enable_pb", True))
    enable_short_cta = bool(style_cfg.get("enable_short_cta", False)) and (H > W)
    short_cta_style = normalize_short_cta_style_key(style_cfg.get("short_cta_style", "youtube_red"))
    short_cta_timing = normalize_short_cta_timing_key(style_cfg.get("short_cta_timing", "ending"))
    short_cta_offset_x = int(style_cfg.get("short_cta_offset_x", 0))
    short_cta_offset_y = int(style_cfg.get("short_cta_offset_y", 0))
    short_cta_sub_offset_x = int(style_cfg.get("short_cta_sub_offset_x", 0))
    short_cta_sub_offset_y = int(style_cfg.get("short_cta_sub_offset_y", 0))
    cd_diam = int(style_cfg.get("cd_diameter", 200))

    enable_watermark = bool(style_cfg.get("enable_watermark", False))
    watermark_path = str(style_cfg.get("watermark_path") or "").strip()
    watermark_size_pct = max(5, min(35, int(style_cfg.get("watermark_size_pct", 12))))
    watermark_opacity = max(10, min(100, int(style_cfg.get("watermark_opacity", 75))))
    watermark_offset_x = int(style_cfg.get("watermark_offset_x", 0))
    watermark_offset_y = int(style_cfg.get("watermark_offset_y", 0))
    watermark_asset = (
        prepare_watermark_asset(
            watermark_path,
            target_width=max(32, int(round(min(W, H) * (watermark_size_pct / 100.0)))),
            opacity_pct=watermark_opacity,
        )
        if (enable_watermark and watermark_path)
        else None
    )

    cd_x, cd_y, pb_x1, pb_y, pb_w, wave_cy, wave_bot_y = get_default_layout_positions(
        W, H,
        style_cfg.get("cd_offset_x", 0),
        style_cfg.get("cd_offset_y", 0),
        style_cfg.get("pb_offset_x", 0),
        style_cfg.get("pb_offset_y", 0),
        style_cfg.get("wave_offset_y", 0),
        cd_diameter=cd_diam,
    )

    color_label = style_cfg.get("wave_color", "cyber_blue_pink")
    c_primary, c_secondary, c_glow = get_theme_colors(color_label)

    cd_assets = None
    if enable_cd:
        # CD 封面與即時預覽同一規則：優先 CD 封面圖，否則取主背景（影片取第 0 秒畫面）。
        # 讀不到時退回預設唱片，不讓整支 MV 合成失敗（舊版主背景為影片、分鏡第一鏡為圖片時會把 .mp4 當圖片開）。
        cover_img = None
        for cover_src in (cd_cover_path, visual_path):
            try:
                cover_img = _load_cover_image(cover_src)
            except Exception:
                logger.warning("讀取 CD 封面來源失敗，改用下一個來源：%s", cover_src, exc_info=True)
                cover_img = None
            if cover_img is not None:
                break
        cd_assets = build_vinyl_cd_assets(cover_img, disc_diameter=cd_diam, accent_rgb=c_primary)

    num_bars = 84 if W >= H else 60
    f_size = int(style_cfg.get("font_size", 50))
    custom_font = style_cfg.get("custom_font", "")
    prefer_serif = bool(style_cfg.get("use_serif_font", False))
    font_main = load_font(custom_font, f_size, prefer_serif=prefer_serif)
    font_sub = load_font(custom_font, max(22, int(f_size * 0.62)), prefer_serif=prefer_serif)
    font_prev = load_font(custom_font, max(22, int(f_size * 0.72)), prefer_serif=prefer_serif)
    font_title = load_font(custom_font, 26, prefer_serif=prefer_serif)
    font_cta = load_font(custom_font, 28)
    font_time = load_font("arialbd.ttf", 30)

    enable_poster_overlay = bool(style_cfg.get("enable_poster_overlay", False))
    poster_brand_left = str(style_cfg.get("poster_brand_left") or "").strip()
    poster_brand_right = str(style_cfg.get("poster_brand_right") or "").strip()
    poster_subtitle = str(style_cfg.get("poster_subtitle") or "").strip()
    scale_poster = min(W, H) / 1080.0
    font_poster_title = load_serif_font(custom_font, max(24, int(round(62 * scale_poster)))) if enable_poster_overlay else None
    font_poster_sub = load_serif_font(custom_font, max(14, int(round(25 * scale_poster)))) if enable_poster_overlay else None
    font_poster_brand = load_serif_font(custom_font, max(15, int(round(32 * scale_poster)))) if enable_poster_overlay else None
    color_grade_key = str(style_cfg.get("color_grade") or "none")

    render_sub_cache = SubtitleLayerCache(max_items=48)
    peak_tracker = PeakHoldTracker(num_bars)

    def _run_peak_warmup() -> None:
        if warmup_start_t > 0.0 and fps > 0:
            dt = 1.0 / float(fps)
            for k in range(10, 0, -1):
                wt = max(0.0, warmup_start_t - k * dt)
                w_idx = int(wt * sr_vis)
                w_chunk = y_vis[w_idx : w_idx + 2048]
                w_heights = compute_log_spectrum(w_chunk, sr_vis, num_bars, scale=1.0)
                peak_tracker.update(w_heights, gravity=0.95)

    _run_peak_warmup()

    def _reset_state() -> None:
        """重置波形峰值狀態與字幕快取（供編碼器 fallback 重試時從頭起算）。"""
        peak_tracker.reset()
        render_sub_cache.clear()
        _run_peak_warmup()

    # 預先渲染不隨時間改變的靜態底層疊加層（2.35:1 電影黑邊），避免每幀重複繪製
    static_overlay: Optional[Image.Image] = None
    if enable_letterbox:
        static_overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        draw_cinema_letterbox_on_overlay(static_overlay, W, H, accent_rgb=c_primary)

    # 覆蓋軌：位於畫面與聲浪之上、CD 與所有文字之下；電影黑邊永遠蓋住它
    overlay_track = OverlayTrack(style_cfg.get("overlay_items"), W, H)
    open_video_clips.append(overlay_track)
    inside_bars = static_overlay.getchannel("A").point(lambda v: 255 - v) if static_overlay is not None else None

    flash_solid_rgb = Image.new("RGB", (W, H), c_primary)

    # Phase 4 升級：只要啟用 GPU 且非 CPU 星塵特效，單圖、多分鏡轉場與影片背景（無額外模糊時）全面走 GPU Shader 單 Pass 合成！
    use_gpu_shader = (
        bool(style_cfg.get("enable_gpu", False))
        and bg_motion != "stardust"
        and (int(style_cfg.get("bg_blur", 0)) == 0 or all(e["type"] != "video" for e in media_entries))
    )
    gpu_comp = create_gpu_compositor(W, H) if use_gpu_shader else None
    if gpu_comp is not None:
        open_video_clips.append(gpu_comp)  # 透過既有 finally close/release 機制自動釋放 GL Context
    else:
        graded = {}
        for ent in media_entries:
            key = shot_grade.grade_key(ent.get("shot") or {})
            if key and ent["type"] in ("static_gpu", "overscan"):
                graded_key = (id(ent["asset"]), key)
                if graded_key not in graded:
                    graded[graded_key] = (ent["asset"], shot_grade.apply(ent["asset"], ent["shot"]))
                ent["asset"] = graded[graded_key][1]

    video_loop_mode = str(style_cfg.get("video_loop_mode") or "crossfade").strip().lower()

    def _upload_bg_entry_to_gpu(idx: int, t: float, seg_start: float, slot: str) -> Tuple[bool, bool, Optional[tuple]]:
        """將指定鏡位上載至 GPU 紋理槽 ('a'|'b')，回傳 (needs_motion_uv, needs_atmo_shader, 單鏡運鏡視窗)。"""
        ent = media_entries[idx % len(media_entries)]
        shot = ent.get("shot", {})
        view = gpu_view(shot, t - seg_start)
        if ent["type"] == "video":
            vc = _ensure_video_open(ent)
            frame = _sample_video_loop_frame(
                vc, max(0.0, t - seg_start), ent["dur"], **playback(shot, video_loop_mode, ent["dur"], active_schedule, idx),
            )
            fx = None if view else ent.get("focal_x")
            if H > W and fx is not None and frame.shape[1] > frame.shape[0]:
                cropped = cover_resize(Image.fromarray(frame), W, H, resample=Image.BILINEAR, focal_x=fx)
                gpu_comp.set_background_array(np.asarray(cropped), key=None, slot=slot)
            else:
                gpu_comp.set_background_array(frame, key=None, slot=slot)
            return False, True, view
        gpu_comp.set_background_image(ent["asset"], key=id(ent["asset"]), slot=slot)
        return ent["type"] == "overscan", ent["type"] in ("overscan", "static_gpu"), view

    def _render_bg_index(idx: int, t: float, seg_start: float, bass_e: float, beat_pulse: float, is_chorus: bool) -> Image.Image:
        ent = media_entries[idx % len(media_entries)]
        shot = ent.get("shot", {})
        if has_camera(shot) and ent["type"] != "video":
            img = transform(ent["asset"],shot,t-seg_start)
            return apply_background_treatment(img,blur_radius=0,atmosphere_overlay=atmo_overlay) if ent["type"]=="static_gpu" else img.copy()
        if ent["type"] == "static_gpu":
            return apply_background_treatment(ent["asset"], blur_radius=0, atmosphere_overlay=atmo_overlay)
        if ent["type"] == "video":
            vc = _ensure_video_open(ent)
            # 分鏡影片從該鏡位切入點 (0.0s) 起播，套用片段 In/Out、播速與無縫循環模式！
            frame = _sample_video_loop_frame(
                vc, max(0.0, t - seg_start), ent["dur"], **playback(shot, video_loop_mode, ent["dur"], active_schedule, idx),
            )
            raw_bg = Image.fromarray(frame)
            if raw_bg.mode != "RGB":
                raw_bg = raw_bg.convert("RGB")
            bg_fit = cover_resize(raw_bg, W, H, resample=Image.BILINEAR, focal_x=None if has_camera(shot) else ent.get("focal_x")) if raw_bg.size != (W, H) else raw_bg
            bg_fit = transform(bg_fit,shot,t-seg_start)
            if shot_grade.grade_key(shot):
                bg_fit = shot_grade.apply(apply_background_treatment(
                    bg_fit, blur_radius=style_cfg["bg_blur"], atmosphere_overlay=None), shot)
                return apply_background_treatment(bg_fit, blur_radius=0, atmosphere_overlay=atmo_overlay)
            return apply_background_treatment(bg_fit, blur_radius=style_cfg["bg_blur"], atmosphere_overlay=atmo_overlay)
        if ent["type"] == "overscan":
            return render_animated_bg_frame(
                overscan_bg=ent["asset"],
                W=W,
                H=H,
                t=t,
                motion_style=bg_motion,
                atmosphere_overlay=atmo_overlay,
                bass_energy=bass_e,
                accent_rgb=c_primary,
                beat_pulse=beat_pulse,
                is_chorus=is_chorus,
                return_rgb=True,
            )
        return ent["asset"].copy()

    prelude_clip = prelude_last = None
    prelude_dissolves = False
    prelude_frames = int(style_cfg.get("_prelude_frames", 0))
    return_fade = 0
    if prelude_frames:
        from core.cinematic.prelude import dissolves, return_fade_frames
        return_fade = return_fade_frames(style_cfg, fps)
        prelude_dissolves = dissolves(style_cfg)

    def make_frame(t: float):
        nonlocal prelude_clip, prelude_last
        if cancel_check():
            raise InterruptedError("使用者已取消合成。")

        # 若已進入片尾收束後的純黑 YouTube 片尾資訊卡緩衝區，直接秒回全黑畫布！
        if ending_fx_dur > 0.0 and t >= ending_fx_start + ending_fx_dur:
            return np.zeros((H, W, 3), dtype=np.uint8)

        t_audio = min(float(t), max(0.0, float(duration) - 0.02))
        beat_pulse, is_chorus = sample_rhythm_at(rhythm_data, t_audio)
        frame_idx = int(t_audio * sr_vis)
        chunk = y_vis[frame_idx : frame_idx + 2048]
        target_heights = compute_log_spectrum(chunk, sr_vis, num_bars, scale=1.0)
        if is_chorus:
            # 副歌段落波形自動增幅（視覺層次分明！）
            target_heights = np.clip(target_heights * (1.16 + 0.06 * beat_pulse), 0.0, 100.0)
        current_heights, current_peaks = peak_tracker.update(target_heights, gravity=0.95)
        bass_e = float(np.mean(current_heights[: max(3, num_bars // 8)]))

        # Preserve the original song clock and spectrum history. The normal
        # storyboard, effects and subtitles resume at exactly the same time.
        since_prelude = int(round(t * fps)) - prelude_frames
        dissolving = prelude_dissolves and 0 <= since_prelude < return_fade
        if prelude_frames and (since_prelude < 0 or (dissolving and prelude_last is None)):
            if prelude_clip is None:
                prelude_clip = VideoFileClip(style_cfg["_prelude_path"], audio=False)
                open_video_clips.append(prelude_clip)
            clip_dur = float(getattr(prelude_clip, "duration", 0.0) or (prelude_frames / float(fps)))
            max_t = max(0.0, clip_dur - 0.5 / float(fps))
            t_sample = max(0.0, min(t + 0.001 / float(fps), max_t))
            if since_prelude < 0:
                return prelude_clip.get_frame(t_sample)
            prelude_last = prelude_clip.get_frame(max_t).astype(np.float32)

        if gpu_comp is not None:
            img = None
        elif active_schedule is not None:
            idx_a, start_a, idx_b, start_b, blend_a = _sample_storyboard(t_audio)
            img = _render_bg_index(idx_a, t_audio, start_a, bass_e, beat_pulse, is_chorus)
            if idx_b is not None and blend_a > 0.01:
                img_b = _render_bg_index(idx_b, t_audio, start_b, bass_e, beat_pulse, is_chorus)
                transition = media_entries[idx_b].get("shot", {}).get("transition") or storyboard_transition_key
                img = blend_storyboard_frames(img, img_b, blend_a, transition=transition)
        else:
            img = _render_bg_index(0, t_audio, single_start, bass_e, beat_pulse, is_chorus)

        # 副歌重拍瞬間給予極柔和的氛圍閃光提亮（純 RGB 快速混合，零多餘分配）
        if img is not None and bg_motion == "beat_pulse" and is_chorus and beat_pulse > 0.65 and not is_static:
            flash_alpha = (beat_pulse - 0.65) * (42.0 / 255.0)
            if flash_alpha > 0.008:
                img = Image.blend(img, flash_solid_rgb, min(0.35, flash_alpha))

        overlay = static_overlay.copy() if static_overlay is not None else Image.new("RGBA", (W, H), (0, 0, 0, 0))
        if gpu_comp is None and particle_style_key != "none":
            draw_beat_particles_on_overlay(
                overlay=overlay, W=W, H=H, t=t_audio, particle_style=particle_style_key,
                accent_rgb=c_primary, glow_rgb=c_glow, beat_pulse=beat_pulse, is_chorus=is_chorus,
            )
        if gpu_comp is None and enable_wave:
            draw_waveform_on_overlay(
                overlay=overlay, W=W, H=H, heights=current_heights,
                wave_style=style_cfg["wave_style"], color_label=color_label,
                cd_center_x=cd_x + cd_diam // 2, cd_center_y=cd_y + cd_diam // 2,
                cd_diameter=cd_diam, enable_cd=enable_cd,
                wave_cy=wave_cy, wave_bot_y=wave_bot_y, peaks=current_peaks,
                wave_width_pct=int(style_cfg.get("wave_width_pct", 86) or 86),
            )
        layer = overlay_track.layer(t_audio + sb_time_offset, inside_bars) if overlay_track.items else None
        if layer is not None:
            overlay.alpha_composite(layer)
        if enable_cd and cd_assets:
            draw_cd_on_overlay(
                overlay=overlay, cd_x=cd_x, cd_y=cd_y, disc_diameter=cd_diam, t=t_audio,
                disc_assets=cd_assets, song_title=display_title, font_title=font_title, accent_rgb=c_primary,
            )
        if enable_pb:
            draw_progress_bar_on_overlay(
                overlay=overlay, pb_x1=pb_x1, pb_y=pb_y, pb_w=pb_w, t=t_audio,
                duration=duration, color_label=color_label, font_time=font_time,
            )
        if enable_poster_overlay:
            draw_editorial_poster_on_overlay(
                overlay=overlay,
                W=W,
                H=H,
                t=t_audio,
                song_title=display_title,
                poster_subtitle=poster_subtitle,
                brand_left=poster_brand_left,
                brand_right=poster_brand_right,
                font_title=font_poster_title,
                font_sub=font_poster_sub,
                font_brand=font_poster_brand,
                glow_rgb=c_glow,
                offset_x=int(style_cfg.get("intro_card_offset_x", 0) or 0),
                offset_y=int(style_cfg.get("intro_card_offset_y", 0) or 0),
                is_live_preview=False,
            )
        elif enable_intro_card and t_audio <= 4.3:
            draw_intro_title_card_on_overlay(
                overlay=overlay, W=W, H=H, t=t_audio, song_title=display_title,
                font_title=font_main, font_sub=font_sub, accent_rgb=c_primary, glow_rgb=c_glow,
                offset_x=int(style_cfg.get("intro_card_offset_x", 0) or 0),
                offset_y=int(style_cfg.get("intro_card_offset_y", 0) or 0),
            )
        if bool(style_cfg.get("enable_subtitles", True)):
            draw_subtitle_on_overlay(
                overlay=overlay, W=W, H=H, t=t_audio, subtitles=subtitles, word_timing_map=word_timing_map,
                font_main=font_main, font_sub=font_sub, font_preview=font_prev,
                subtitle_effect=style_cfg["subtitle_effect"], enable_glow=style_cfg["enable_glow"],
                accent_rgb=c_primary, sub_offset_x=style_cfg["sub_offset_x"], sub_offset_y=style_cfg["sub_offset_y"],
                cache=render_sub_cache, is_live_preview=False,
                sub_backdrop=style_cfg["sub_backdrop"], glow_rgb_override=c_glow,
                is_chorus=(is_chorus and enable_kinetic_chorus),
                beat_pulse=(beat_pulse if enable_kinetic_chorus else 0.0),
                enable_section_styles=bool(style_cfg.get("enable_section_styles", False)),
                bilingual_sub_color=str(style_cfg.get("bilingual_sub_color") or "soft_white"),
            )
        if enable_short_cta:
            draw_short_cta_on_overlay(
                overlay=overlay, W=W, H=H, t=t_audio, duration=duration,
                font_cta=font_cta, cta_style=short_cta_style, cta_timing=short_cta_timing,
                accent_rgb=c_primary, glow_rgb=c_glow,
                offset_x=short_cta_offset_x, offset_y=short_cta_offset_y,
                sub_offset_x=short_cta_sub_offset_x, sub_offset_y=short_cta_sub_offset_y,
                beat_pulse=beat_pulse, is_live_preview=False,
            )
        if watermark_asset is not None:
            draw_watermark_on_overlay(
                overlay=overlay, W=W, H=H, watermark_img=watermark_asset,
                offset_x=watermark_offset_x, offset_y=watermark_offset_y,
            )

        fade_mul = 1.0
        if fd > 0.05:
            if t < fd:
                fade_mul = max(0.0, min(1.0, t / fd))
            elif ending_fx_dur <= 0.0 and t > duration - fd:
                fade_mul = max(0.0, min(1.0, (duration - t) / fd))

        if return_fade and not prelude_dissolves:
            fade_mul *= min(1.0, (round(t * fps) - prelude_frames + 1) / return_fade)

        if gpu_comp is not None:
            if active_schedule is not None:
                idx_a, start_a, idx_b, start_b, blend_a = _sample_storyboard(t_audio)
            else:
                idx_a, start_a, idx_b, start_b, blend_a = 0, single_start, None, 0.0, 0.0
            mot_a, atmo_a, view_a = _upload_bg_entry_to_gpu(idx_a, t_audio, start_a, "a")
            transition = storyboard_transition_key
            mot_b, view_b = mot_a, None
            if idx_b is not None and blend_a > 0.01:
                transition = media_entries[idx_b].get("shot", {}).get("transition") or transition
                mot_b, atmo_b, view_b = _upload_bg_entry_to_gpu(idx_b, t_audio, start_b, "b")
                atmo_a = atmo_a or atmo_b
            else:
                blend_a = 0.0

            z_m, px_m, py_m = compute_motion_uv_params(
                t_audio, bg_motion, bass_energy=bass_e, beat_pulse=beat_pulse, is_chorus=is_chorus,
            )
            z_a, px_a, py_a = (z_m, px_m, py_m) if mot_a else (1.0, 0.0, 0.0)
            z_b, px_b, py_b = (z_m, px_m, py_m) if mot_b else (1.0, 0.0, 0.0)

            fl_a = 0.0
            if bg_motion == "beat_pulse" and is_chorus and beat_pulse > 0.65 and not is_static:
                fl_a = min(0.35, (beat_pulse - 0.65) * (42.0 / 255.0))
            eff_gpu_wave = normalize_wave_style_key(style_cfg.get("wave_style", "none")) if enable_wave else "none"
            if eff_gpu_wave == "circular_cd" and not enable_cd:
                eff_gpu_wave = "none"
            frame_rgb = gpu_comp.compose_frame(
                overlay,
                t=t_audio,
                beat_pulse=beat_pulse,
                is_chorus=is_chorus,
                zoom=z_a,
                pan_x_norm=px_a,
                pan_y_norm=py_a,
                zoom_b=z_b,
                pan_x_b=px_b,
                pan_y_b=py_b,
                blend_ratio=blend_a,
                transition=transition,
                bg_dim_pct=(style_cfg.get("bg_dim", 20) if atmo_a else 0),
                enable_vignette=(bool(style_cfg.get("enable_vignette", True)) if atmo_a else False),
                enable_scrim=(bool(style_cfg.get("enable_scrim", True)) if atmo_a else False),
                flash_rgb=c_primary,
                flash_alpha=fl_a,
                fade_mul=fade_mul,
                particle_style=particle_style_key,
                wave_style=eff_gpu_wave,
                wave_heights=(current_heights if eff_gpu_wave != "none" else None),
                wave_peaks=(current_peaks if eff_gpu_wave != "none" else None),
                wave_cy=wave_cy,
                wave_bot_y=wave_bot_y,
                wave_width_pct=float(style_cfg.get("wave_width_pct", 86) or 86),
                cd_center=(cd_x + cd_diam * 0.5, cd_y + cd_diam * 0.5),
                cd_rad=cd_diam * 0.5,
                color_primary=c_primary,
                color_secondary=c_secondary,
                color_glow=c_glow,
                color_grade=str(style_cfg.get("color_grade") or "none"),
                chroma_ab=(
                    0.0045 * float(beat_pulse)
                    if (bool(style_cfg.get("enable_beat_chroma", False)) and is_chorus and beat_pulse > 0.55)
                    else 0.0
                ),
                view=view_a,
                view_b=view_b,
                look=media_entries[idx_a % len(media_entries)].get("shot"),
                look_b=media_entries[idx_b % len(media_entries)].get("shot") if blend_a > 0.01 else None,
            )
        else:
            if color_grade_key and color_grade_key != "none":
                img = Image.fromarray(apply_cpu_color_grade(np.asarray(img, dtype=np.uint8), color_grade_key))
                img = apply_background_treatment(img, atmosphere_overlay=edge_overlay)
            # 直接於 RGB 畫布就地合成透明覆蓋層（省下全螢幕 RGBA 拷貝與 .convert('RGB')！）
            img.paste(overlay, (0, 0), overlay)
            frame_rgb = np.array(img)
            if fade_mul < 0.999:
                frame_rgb = (frame_rgb.astype(np.float32) * fade_mul).astype(np.uint8)

        if dissolving:
            part = (since_prelude + 1) / (return_fade + 1)
            frame_rgb = (prelude_last * (1 - part) + frame_rgb * part + .5).astype(np.uint8)

        # 套用片尾收束視覺特效（CRT 電視關機 0.45s / 中心漩渦坍縮 0.60s）
        if ending_fx_dur > 0.0 and t >= ending_fx_start:
            frame_rgb = apply_ending_effect_to_frame(frame_rgb, t, ending_fx_start, ending_fx_key)

        return frame_rgb

    make_frame.reset_state = _reset_state
    return make_frame, open_video_clips


def _encode_frames_via_ffmpeg_pipe(
    make_frame: Callable[[float], np.ndarray],
    duration: float,
    fps: int,
    output_path: str,
    codec: str,
    preset: str,
    ffmpeg_params: List[str],
    threads: int = 4,
    cancel_check: Optional[Callable[[], bool]] = None,
    progress_cb: Optional[Callable[[int, int, float], None]] = None,
    total_frames_override: Optional[int] = None,
) -> None:
    """
    直接以 FFmpeg rawvideo (rgb24) 管線編碼視訊幀，繞過 MoviePy VideoClip.write_videofile 中間層：
      - 減少 Python/MoviePy 額外封裝與暫存檔開銷
      - 背景執行緒持續抽乾 stderr，避免長片編碼 pipe 滿溢死鎖
      - 逐幀檢查 cancel_check 立即終止 FFmpeg，零殘留程序與句柄
    """
    total_frames = (
        max(1, int(total_frames_override))
        if total_frames_override is not None
        else max(1, int(round(max(0.05, float(duration)) * fps)))
    )
    if cancel_check and cancel_check():
        raise InterruptedError("使用者已取消合成。")

    first_frame = make_frame(0.0)
    if first_frame.ndim != 3 or first_frame.shape[2] != 3:
        raise ValueError(f"FFmpeg pipe 需要 (H, W, 3) RGB 幀，實際取得：{first_frame.shape}")
    H, W = int(first_frame.shape[0]), int(first_frame.shape[1])

    out_dir = os.path.dirname(os.path.abspath(output_path))
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)

    ffmpeg = get_ffmpeg_exe()
    cmd = [
        ffmpeg, "-y",
        "-hide_banner", "-loglevel", "error",
        "-f", "rawvideo",
        "-vcodec", "rawvideo",
        "-pix_fmt", "rgb24",
        "-s", f"{W}x{H}",
        "-r", str(fps),
        "-i", "pipe:0",
        "-an",
        "-vf", TO_BT709,
        "-c:v", codec,
        "-preset", preset,
        *list(ffmpeg_params or []),
        "-threads", str(max(1, int(threads))),
        output_path,
    ]
    creationflags = 0x08000000 if os.name == "nt" else 0
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        bufsize=W * H * 3 * 2,
        creationflags=creationflags,
    )

    stderr_chunks: List[bytes] = []

    def _drain_stderr():
        if proc.stderr is None:
            return
        try:
            while True:
                data = proc.stderr.read(4096)
                if not data:
                    break
                stderr_chunks.append(data)
        except Exception:
            pass

    err_thread = threading.Thread(target=_drain_stderr, daemon=True)
    err_thread.start()

    try:
        def _write_frame(arr: np.ndarray):
            buf = arr if (arr.dtype == np.uint8 and arr.flags["C_CONTIGUOUS"]) else np.ascontiguousarray(arr, dtype=np.uint8)
            proc.stdin.write(memoryview(buf))

        _write_frame(first_frame)
        if progress_cb:
            progress_cb(1, total_frames, (1.0 / total_frames) * 100.0)

        inv_fps = 1.0 / float(fps)
        for i in range(1, total_frames):
            if cancel_check and cancel_check():
                raise InterruptedError("使用者已取消合成。")
            frame = make_frame(i * inv_fps)
            _write_frame(frame)
            if progress_cb and ((i + 1) % 4 == 0 or (i + 1) == total_frames):
                progress_cb(i + 1, total_frames, ((i + 1) / float(total_frames)) * 100.0)

        try:
            proc.stdin.flush()
            proc.stdin.close()
        except Exception:
            pass

        ret = proc.wait()
        err_thread.join(timeout=5.0)
        if ret != 0:
            err_msg = b"".join(stderr_chunks).decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"FFmpeg 直寫編碼失敗 ({codec}, exit={ret})：{err_msg}")
    except InterruptedError:
        try:
            proc.kill()
        except Exception:
            pass
        try:
            proc.wait(timeout=3.0)
        except Exception:
            pass
        raise
    except (BrokenPipeError, OSError) as pipe_err:
        # Windows 上 FFmpeg 異常退出時寫入 stdin 常拋出 OSError [Errno 22]，一併攔截以帶出真實 stderr
        try:
            proc.wait(timeout=5.0)
        except Exception:
            pass
        err_thread.join(timeout=3.0)
        err_msg = b"".join(stderr_chunks).decode("utf-8", errors="replace").strip()
        detail = err_msg if err_msg else str(pipe_err)
        raise RuntimeError(f"FFmpeg 編碼管線中斷 ({codec})：{detail}") from pipe_err
    finally:
        for pipe in (proc.stdin, proc.stderr):
            if pipe is not None:
                try:
                    pipe.close()
                except Exception:
                    pass
        if proc.poll() is None:
            try:
                proc.kill()
                proc.wait(timeout=2.0)
            except Exception:
                pass


def _render_chunk_worker(job: dict, prog_q, result_q, mp_cancel_event):
    """子處理序頂層進入點（支援 Windows spawn）：渲染單一無聲影片分段。"""
    chunk_idx = job["chunk_idx"]
    open_video_clips: List = []
    try:
        y_vis = np.load(job["y_vis_path"], mmap_mode="r")
        chunk_start = float(job["chunk_start"])
        chunk_dur = float(job["chunk_dur"])
        fps = int(job["fps"])

        make_global_frame, open_video_clips = _build_frame_renderer(
            y_vis=y_vis,
            sr_vis=int(job["sr_vis"]),
            duration=float(job["duration"]),
            visual_path=job["visual_path"],
            cd_cover_path=job["cd_cover_path"],
            display_title=job["display_title"],
            subtitles=job["subtitles"],
            word_timing_map=job["word_timing_map"],
            style_cfg=job["style_cfg"],
            fd=float(job["fd"]),
            cancel_check=mp_cancel_event.is_set,
            warmup_start_t=chunk_start,
            fps=fps,
            rhythm_data=job.get("rhythm_data"),
            storyboard_schedule=job.get("storyboard_schedule"),
            storyboard_time_offset=float(job.get("storyboard_time_offset", 0.0) or 0.0),
        )

        def make_local_frame(t_local: float):
            return make_global_frame(chunk_start + t_local)

        last_sent = [0]

        def _on_prog(idx_f, tot_f, _pct):
            if idx_f - last_sent[0] >= 8 or idx_f >= tot_f:
                last_sent[0] = idx_f
                try:
                    prog_q.put_nowait((chunk_idx, idx_f, tot_f))
                except Exception:
                    pass

        _encode_frames_via_ffmpeg_pipe(
            make_frame=make_local_frame,
            duration=chunk_dur,
            fps=fps,
            output_path=job["chunk_out_path"],
            codec=job["codec"],
            preset=job["preset"],
            ffmpeg_params=job["ffmpeg_params"],
            threads=int(job["threads_per_worker"]),
            cancel_check=mp_cancel_event.is_set,
            progress_cb=_on_prog,
            total_frames_override=job.get("chunk_frames"),
        )
        result_q.put(("ok", chunk_idx, job["chunk_out_path"]))
    except InterruptedError:
        result_q.put(("cancelled", chunk_idx, ""))
    except Exception as e:
        import traceback
        result_q.put(("err", chunk_idx, f"{e}\n{traceback.format_exc()}"))
    finally:
        for vc in open_video_clips:
            _safe_close_clip(vc)


def _measure_loudnorm_stats(
    audio_path: str,
    start_sec: float,
    music_dur: float,
    target_i: float = -14.0,
    target_tp: float = -1.5,
    target_lra: float = 11.0,
) -> Optional[Dict[str, float]]:
    """
    EBU R128 Two-Pass 響度標準化 Pass 1：量測整段音訊實際響度參數，
    供 Pass 2 以 linear=true 固定線性增益處理（避免單次動態模式讓大動態歌曲音量忽大忽小）。
    """
    ffmpeg = get_ffmpeg_exe()
    cmd = [ffmpeg, "-hide_banner", "-nostats", "-i", audio_path]
    if start_sec > 0.0:
        cmd.extend(["-ss", f"{start_sec:.3f}"])
    cmd.extend([
        "-t", f"{music_dur:.3f}",
        "-vn",
        "-af", f"loudnorm=I={target_i}:TP={target_tp}:LRA={target_lra}:print_format=json",
        "-f", "null",
        "-",
    ])
    creationflags = 0x08000000 if os.name == "nt" else 0
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
            creationflags=creationflags,
        )
    except Exception:
        logger.warning("loudnorm Pass 1 量測逾時或失敗，將退回單次動態模式", exc_info=True)
        return None
    if proc.returncode != 0:
        logger.warning("loudnorm Pass 1 返回非零代碼 (%s)，將退回單次動態模式", proc.returncode)
        return None

    # 解析 FFmpeg stderr 最後一段 JSON 物件
    matches = re.findall(r"\{[^{}]*\"input_i\"[^{}]*\}", proc.stderr or "", flags=re.DOTALL)
    if not matches:
        return None
    try:
        raw = json.loads(matches[-1])
        stats = {
            "measured_I": float(raw["input_i"]),
            "measured_TP": float(raw["input_tp"]),
            "measured_LRA": float(raw["input_lra"]),
            "measured_thresh": float(raw["input_thresh"]),
            "offset": float(raw["target_offset"]),
        }
    except (ValueError, KeyError, TypeError):
        return None

    # 排除純靜音（-inf / nan）或異常量測值
    if not all(math.isfinite(v) for v in stats.values()):
        return None
    if stats["measured_I"] <= -70.0:
        return None
    return stats


def _build_loudnorm_filter(
    audio_path: str,
    start_sec: float,
    music_dur: float,
    target_sr: int = 48000,
    target_i: float = -14.0,
    target_tp: float = -1.5,
) -> str:
    """
    組裝純線性固定增益響度標準化濾鏡字串：
      - 先透過 EBU R128 Pass 1 量測整段實際響度 (measured_I) 與真峰值 (measured_TP)
      - 計算全曲一致的固定線性增益 gain_db = min(target_I - measured_I, target_TP - measured_TP)
      - 絕不使用 FFmpeg loudnorm 動態模式（避免動態壓縮/AGC 偷偷拉大安靜前段、壓低副歌）
      - 若量測失敗、靜音軌或增益差異小於 0.05 dB，則保持原音量直通並重取樣至 target_sr
    """
    stats = _measure_loudnorm_stats(
        audio_path,
        start_sec,
        music_dur,
        target_i=target_i,
        target_tp=target_tp,
    )
    if stats is None:
        return f"aresample={int(target_sr)}"

    desired_gain_db = float(target_i) - float(stats["measured_I"])
    max_safe_gain_db = float(target_tp) - float(stats["measured_TP"])
    applied_gain_db = min(desired_gain_db, max_safe_gain_db)
    if abs(applied_gain_db) < 0.05:
        return f"aresample={int(target_sr)}"
    return f"volume={applied_gain_db:.2f}dB,aresample={int(target_sr)}"


def _mux_video_with_audio_and_sfx(
    video_input_args: List[str],
    audio_path: str,
    output_path: str,
    start_sec: float,
    music_dur: float,
    total_video_dur: float,
    fade_sec: float,
    ending_fx_key: str = "none",
    ending_fx_start: float = 0.0,
    ending_sfx_path: Optional[str] = None,
    enable_loudnorm: bool = False,
):
    """
    以 FFmpeg 無損複製視訊軌 (-c:v copy)，同時完成：
      - 選配 EBU R128 響度標準化 (-14 LUFS / -1.5 dBTP，符合 YouTube / Spotify 標準)
      - 主音軌裁切與淡入淡出（片尾特效啟動時自動對最後 0.5 秒做快速 Fade-out 避讓）
      - 若有片尾 SFX 檔（自訂或內建合成），精準延遲至 effect_start 以 amix 混入
      - 若有 16:9 片尾純黑資訊卡緩衝，自動 apad 靜音對齊總長度
    """
    out_parent = os.path.dirname(os.path.abspath(output_path))
    if out_parent:
        os.makedirs(out_parent, exist_ok=True)
    ffmpeg = get_ffmpeg_exe()
    cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", *video_input_args, "-i", audio_path]

    has_sfx = bool(ending_sfx_path and os.path.exists(ending_sfx_path) and ending_fx_key != "none")
    if has_sfx:
        cmd.extend(["-i", ending_sfx_path])

    # 組裝主音軌濾鏡鏈：先做樣本級精準 atrim（杜絕 VBR MP3 快速 -ss 造成 50–300ms 音畫微偏移）
    a_filters: List[str] = []
    if start_sec > 0.0:
        a_filters.append(f"atrim=start={start_sec:.4f}:duration={music_dur:.4f},asetpts=PTS-STARTPTS")
    else:
        a_filters.append(f"atrim=duration={music_dur:.4f},asetpts=PTS-STARTPTS")
    if enable_loudnorm:
        a_filters.append(_build_loudnorm_filter(audio_path, start_sec, music_dur, target_sr=48000))
    if fade_sec > 0.05 and music_dur > fade_sec * 2.0 + 0.4:
        fd_in = min(fade_sec, music_dur * 0.25)
        a_filters.append(f"afade=t=in:st=0:d={fd_in:.3f}")

    # 片尾特效觸發時強制對主音軌最後 0.50 秒做平滑避讓（不與關機／漩渦音效打架）
    fade_out_d = 0.0
    if ending_fx_key != "none" and music_dur > 0.6:
        fade_out_d = max(0.50, min(fade_sec, music_dur * 0.25))
    elif fade_sec > 0.05 and music_dur > fade_sec * 2.0 + 0.4:
        fade_out_d = min(fade_sec, music_dur * 0.25)
    if fade_out_d > 0.05:
        st_out = max(0.0, music_dur - fade_out_d)
        a_filters.append(f"afade=t=out:st={st_out:.3f}:d={fade_out_d:.3f}")

    if total_video_dur > music_dur + 0.05:
        a_filters.append(f"apad=whole_dur={total_video_dur:.3f}")

    if has_sfx:
        main_chain = ",".join(a_filters) if a_filters else "anull"
        delay_ms = max(0, int(round(ending_fx_start * 1000.0)))
        fc = (
            f"[1:a:0]{main_chain},aresample=48000,aformat=channel_layouts=stereo[amain];"
            f"[2:a:0]adelay={delay_ms}:all=1,aresample=48000,aformat=channel_layouts=stereo,volume=0.68[asfx];"
            f"[amain][asfx]amix=inputs=2:duration=first:normalize=0:dropout_transition=0,"
            f"alimiter=limit=0.98:attack=5:release=50:level=disabled[aout]"
        )
        cmd.extend(["-filter_complex", fc, "-map", "0:v:0", "-map", "[aout]"])
    else:
        cmd.extend(["-map", "0:v:0", "-map", "1:a:0"])
        if a_filters:
            cmd.extend(["-af", ",".join(a_filters)])

    cmd.extend([
        "-c:v", "copy",
        # 固定 48 kHz，避免不同取樣率的成品在合輯直拼時變調
        "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
        "-t", f"{total_video_dur:.3f}",
        "-movflags", "+faststart",
        output_path,
    ])
    creationflags = 0x08000000 if os.name == "nt" else 0
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600, creationflags=creationflags)
    if proc.returncode != 0:
        raise RuntimeError(f"FFmpeg 影音與片尾音效合併失敗：{proc.stderr.strip()}")


@writes_safely
def export_spotify_canvas(
    visual_path: str,
    output_path: str,
    duration: float = 8.0,
    fps: int = 30,
    width: int = 1080,
    height: int = 1920,
    cancel_check: Callable[[], bool] = lambda: False,
) -> str:
    """
    匯出符合 Spotify for Artists 規範的 9:16 無聲無縫循環 Canvas MP4（3~8 秒、yuv420p、無音軌 -an）。
    支援圖片（呼吸微縮放循環）與影片（pingpong 無縫循環）。
    """
    dur = max(3.0, min(8.0, float(duration or 8.0)))
    fps_i = max(15, min(60, int(fps or 30)))
    W, H = int(width), int(height)
    out_parent = os.path.dirname(os.path.abspath(output_path))
    if out_parent:
        os.makedirs(out_parent, exist_ok=True)

    is_vid = bool(visual_path and os.path.isfile(visual_path) and visual_path.lower().endswith(_VIDEO_EXTS))
    vc = None
    over_img = None
    try:
        if is_vid:
            vc = VideoFileClip(visual_path).without_audio()
            vid_dur = max(0.2, float(vc.duration or 1.0))
            def _make_canvas_frame(t: float) -> np.ndarray:
                fr = _sample_video_loop_frame(vc, t, vid_dur, loop_mode="pingpong")
                im = cover_resize(Image.fromarray(fr).convert("RGB"), W, H, resample=Image.BILINEAR)
                return np.asarray(im, dtype=np.uint8)
        else:
            if visual_path and os.path.isfile(visual_path):
                raw = open_still(visual_path)
            else:
                raw = create_default_studio_backdrop(W, H).convert("RGB")
            over_img = prepare_animated_bg_base(raw, W, H, blur_radius=0, overscan=1.12).convert("RGB")
            def _make_canvas_frame(t: float) -> np.ndarray:
                # 8 秒正弦閉環縮放，確保第 0 秒與最後一幀 100% 無縫銜接
                phase = (t / dur) * 2.0 * math.pi
                zoom = 1.04 + 0.035 * (0.5 - 0.5 * math.cos(phase))
                cw_z = max(16, int(round(W / zoom)))
                ch_z = max(16, int(round(H / zoom)))
                ow, oh = over_img.size
                x0 = max(0, (ow - cw_z) // 2)
                y0 = max(0, (oh - ch_z) // 2)
                cropped = over_img.crop((x0, y0, x0 + cw_z, y0 + ch_z)).resize((W, H), Image.BILINEAR)
                return np.asarray(cropped, dtype=np.uint8)

        _encode_frames_via_ffmpeg_pipe(
            make_frame=_make_canvas_frame,
            duration=dur,
            fps=fps_i,
            output_path=output_path,
            codec="libx264",
            preset="fast",
            ffmpeg_params=["-crf", "18", "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-an"],
            cancel_check=cancel_check,
        )
        return output_path
    finally:
        _safe_close_clip(vc)


def concat_intro_outro_videos(
    main_mp4: str,
    output_path: str,
    width: int,
    height: int,
    fps: int,
    intro_path: str = "",
    outro_path: str = "",
    use_gpu: bool = False,
) -> str:
    """
    將固定頻道片頭 (intro_path) 與／或片尾 (outro_path) 影片與主 MV 無縫拼接：
    - 自動統一解析度（等比縮放＋黑邊置中）、影格率與 48kHz 立體聲音軌（無音軌片源自動補靜音）
    - 輸出至暫存檔後原子覆寫 output_path，失敗不破壞原檔
    """
    segs: List[str] = []
    if intro_path and os.path.isfile(intro_path):
        segs.append(intro_path)
    segs.append(main_mp4)
    if outro_path and os.path.isfile(outro_path):
        segs.append(outro_path)
    if len(segs) <= 1:
        return output_path

    ffmpeg = get_ffmpeg_exe()
    cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error"]
    for sp in segs:
        cmd.extend(["-i", sp])

    fc_parts: List[str] = []
    concat_inputs: List[str] = []
    w_i, h_i, fps_i = int(width), int(height), max(1, int(fps))
    for i, sp in enumerate(segs):
        pinfo = probe_media_info(sp)
        if not pinfo.get("has_video"):
            raise RuntimeError(f"片頭／片尾拼接失敗：檔案缺少有效視訊軌（{os.path.basename(sp)}）")
        seg_dur = max(0.2, float(pinfo.get("duration") or 1.0))
        fc_parts.append(
            f"[{i}:v:0]scale={w_i}:{h_i}:force_original_aspect_ratio=decrease,"
            f"pad={w_i}:{h_i}:(ow-iw)/2:(oh-ih)/2:black,setsar=1,{repair(sp)}"
            f"fps={fps_i},{TO_BT709},setpts=PTS-STARTPTS[v{i}]"
        )
        if pinfo.get("has_audio"):
            fc_parts.append(
                f"[{i}:a:0]aresample=48000,aformat=channel_layouts=stereo,asetpts=PTS-STARTPTS[a{i}]"
            )
        else:
            fc_parts.append(
                f"anullsrc=channel_layout=stereo:sample_rate=48000,atrim=duration={seg_dur:.4f},asetpts=PTS-STARTPTS[a{i}]"
            )
        concat_inputs.append(f"[v{i}][a{i}]")

    fc_parts.append(f"{''.join(concat_inputs)}concat=n={len(segs)}:v=1:a=1[vout][aout]")
    fc = ";".join(fc_parts)

    tmp_out = f"{output_path}.concat_{uuid.uuid4().hex[:6]}.mp4"
    v_codec = "h264_nvenc" if use_gpu else "libx264"
    v_args = ["-c:v", "h264_nvenc", "-preset", "p4", "-cq", "20"] if use_gpu else ["-c:v", "libx264", "-preset", "fast", "-crf", "18"]
    cmd.extend([
        "-filter_complex", fc,
        "-map", "[vout]", "-map", "[aout]",
        *v_args,
        "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k",
        "-movflags", "+faststart",
        tmp_out,
    ])
    creationflags = 0x08000000 if os.name == "nt" else 0
    keep_tmp = False
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600, creationflags=creationflags)
        if proc.returncode != 0 and use_gpu:
            # NVENC 拼接失敗時自動退回 libx264
            idx_c = cmd.index("-c:v")
            cmd[idx_c : idx_c + 6] = ["-c:v", "libx264", "-preset", "fast", "-crf", "18"]
            proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600, creationflags=creationflags)
        if proc.returncode != 0 or not os.path.isfile(tmp_out):
            raise RuntimeError(f"片頭／片尾影片拼接失敗 ({v_codec})：{proc.stderr.strip()}")
        last_replace_err: Optional[OSError] = None
        for attempt in range(3):
            try:
                os.replace(tmp_out, output_path)
                last_replace_err = None
                break
            except OSError as exc:
                last_replace_err = exc
                time.sleep(0.3 * (attempt + 1))
        if last_replace_err is not None:
            # Windows 目標檔被播放器／縮圖鎖定時，改存新檔名保留成品而不刪除耗時算好的檔案
            stem, ext = os.path.splitext(output_path)
            fallback_out = f"{stem}_with_intro_outro_{uuid.uuid4().hex[:6]}{ext or '.mp4'}"
            try:
                os.replace(tmp_out, fallback_out)
                logger.warning(
                    "目標影片 %s 遭鎖定無法覆蓋（%s），已保留拼接成品至：%s",
                    output_path, last_replace_err, fallback_out,
                )
                return fallback_out
            except OSError:
                keep_tmp = True
                logger.warning(
                    "無法覆蓋 %s，已保留暫存拼接成品：%s", output_path, tmp_out, exc_info=True
                )
                return tmp_out
        return output_path
    finally:
        if not keep_tmp and os.path.exists(tmp_out):
            try:
                os.remove(tmp_out)
            except OSError:
                pass


def _mux_chunks_with_audio(
    chunk_paths: List[str],
    audio_path: str,
    output_path: str,
    start_sec: float,
    duration: float,
    fade_sec: float,
    work_dir: str,
    total_video_dur: Optional[float] = None,
    ending_fx_key: str = "none",
    ending_fx_start: float = 0.0,
    ending_sfx_path: Optional[str] = None,
    enable_loudnorm: bool = False,
):
    """以 FFmpeg 無損串接平行渲染出的影片分段，並一次混入主音軌與片尾收束音效。"""
    concat_txt = os.path.join(work_dir, "concat_list.txt")
    with open(concat_txt, "w", encoding="utf-8") as f:
        for p in chunk_paths:
            esc = p.replace("\\", "/").replace("'", "'\\''")
            f.write(f"file '{esc}'\n")

    _mux_video_with_audio_and_sfx(
        video_input_args=["-f", "concat", "-safe", "0", "-i", concat_txt],
        audio_path=audio_path,
        output_path=output_path,
        start_sec=start_sec,
        music_dur=duration,
        total_video_dur=float(total_video_dur if total_video_dur is not None else duration),
        fade_sec=fade_sec,
        ending_fx_key=ending_fx_key,
        ending_fx_start=ending_fx_start,
        ending_sfx_path=ending_sfx_path,
        enable_loudnorm=enable_loudnorm,
    )


@writes_safely
def render_mv_video(
    audio_path: str,
    visual_path: str,
    cd_cover_path: str,
    song_title: str,
    output_path: str,
    full_subtitles: List[Tuple[float, float, str]],
    style_cfg: dict,
    start_sec: float = 0.0,
    end_sec: Optional[float] = None,
    stage_label: str = "高畫質 MV",
    prog_range: Tuple[float, float] = (0.0, 100.0),
    cancel_event: Optional[threading.Event] = None,
    progress_callback: Optional[Callable[[float, str, str], None]] = None,
    enable_parallel: bool = True,
) -> str:
    """
    核心高畫質 MV 合成函式（純後端，無 Qt 依賴）：
    - 短片 (<20s) 或低記憶體自動走單處理序；長片自動啟用 2~4 核心平行渲染。
    - MoviePy TEMP_MPY 暫存音軌強制寫入系統暫存資料夾並在 finally 清除。
    """
    def _is_cancelled() -> bool:
        return cancel_event is not None and cancel_event.is_set()

    def _emit_prog(pct_local: float, msg: str, color: str = "#34D399"):
        if progress_callback:
            p0, p1 = prog_range
            pct_local = prelude_share + pct_local * (1.0 - prelude_share / 100.0)
            mapped = p0 + (max(0.0, min(100.0, pct_local)) / 100.0) * (p1 - p0)
            progress_callback(mapped, msg, color)

    raw_audio_clip = None
    parent_video_clip = None
    audio_clip = None
    open_video_clips: List = []
    temp_audio_path = os.path.join(tempfile.gettempdir(), f"dreamer_mpy_{uuid.uuid4().hex}.m4a")
    temp_video_path = os.path.join(tempfile.gettempdir(), f"dreamer_vid_{uuid.uuid4().hex}.mp4")
    temp_sfx_path: Optional[str] = None
    sdr_temp_paths: List[str] = []
    work_dir = None
    prelude_dir = None
    prelude_share = 0.0

    try:
        out_parent = os.path.dirname(os.path.abspath(output_path))
        if out_parent:
            os.makedirs(out_parent, exist_ok=True)
        clean_title = clean_filename(song_title if song_title else "MV_Rendered")
        display_title = song_title if song_title else clean_title

        sr_vis = 22050
        y_full, full_dur = load_audio_mono_ffmpeg(audio_path, sr=sr_vis)
        if full_dur <= 0.0:
            raise RuntimeError(f"音訊長度為 0，無法合成：{audio_path}")
        full_word_map = build_word_timing_map(style_cfg.get("aligned_lines_cache", []))

        eff_start = float(start_sec or 0.0)
        if end_sec is not None or eff_start > 0.0:
            s_t = max(0.0, min(eff_start, max(0.0, full_dur - 0.5)))
            e_t = min(full_dur, max(s_t + 0.5, float(end_sec) if end_sec is not None else full_dur))
            subtitles, word_timing_map = slice_subtitles_and_words(full_subtitles, full_word_map, s_t, e_t)
            duration = float(e_t - s_t)
            i0 = max(0, int(round(s_t * sr_vis)))
            i1 = min(len(y_full), max(i0 + 1, int(round(e_t * sr_vis))))
            y_vis = y_full[i0:i1]
        else:
            s_t = 0.0
            subtitles = full_subtitles
            word_timing_map = full_word_map
            duration = full_dur
            y_vis = y_full

        if style_cfg.get("enable_prelude"):
            from core.cinematic.prelude import prepare
            prelude_dir = tempfile.TemporaryDirectory(prefix="dreamer_prelude_")
            clip_path, count = prepare(
                style_cfg, audio_path, visual_path, song_title, full_subtitles,
                s_t, s_t + duration, prelude_dir.name,
                lambda pct, msg: _emit_prog(pct * 0.18, msg), cancel_event,
            )
            if count:
                prelude_share = 18.0
                style_cfg = dict(
                    style_cfg,
                    intro_video_path="",
                    _prelude_path=clip_path,
                    _prelude_frames=count,
                )

        fade_sec = float(style_cfg.get("fade_sec", 0.0) or 0.0)
        if fade_sec > 0.05 and duration > fade_sec * 2.0 + 0.4:
            fd = min(fade_sec, duration * 0.25)
        else:
            fd = 0.0

        # 片尾收束特效（CRT 關機 0.45s / 中心漩渦坍縮 0.60s）＋ 16:9 2.5s 黑屏緩衝 ＋ 音效準備
        ending_fx_key = normalize_ending_effect_key(style_cfg.get("ending_effect", "none"))
        ending_fx_dur = get_ending_effect_duration(ending_fx_key)
        ending_fx_start = max(0.0, duration - ending_fx_dur) if ending_fx_dur > 0.0 else duration
        W_out, H_out = get_canvas_size(style_cfg.get("aspect_ratio", "16:9"))
        black_tail = (
            2.5
            if (ending_fx_key != "none" and W_out >= H_out and bool(style_cfg.get("enable_end_black_tail", False)))
            else 0.0
        )
        total_video_dur = duration + black_tail

        resolved_sfx_path: Optional[str] = None
        if ending_fx_key != "none" and bool(style_cfg.get("enable_ending_sfx", True)):
            user_sfx = str(style_cfg.get("ending_sfx_path") or "").strip()
            if user_sfx and os.path.exists(user_sfx):
                resolved_sfx_path = user_sfx
            else:
                temp_sfx_path = os.path.join(tempfile.gettempdir(), f"dreamer_sfx_{uuid.uuid4().hex}.wav")
                try:
                    resolved_sfx_path = synthesize_ending_sfx_wav(ending_fx_key, temp_sfx_path)
                except Exception:
                    logger.warning("內建片尾音效合成失敗，改以純畫面收束渲染", exc_info=True)
                    resolved_sfx_path = None

        # 預先分析全曲節拍與副歌段落，並規劃圖影混剪分鏡時間表（支援手動指定切點或自動踩副歌／重拍）
        rhythm_data = analyze_audio_rhythm(y_vis, sr=sr_vis, duration=duration)

        def _is_usable_media(path: str) -> bool:
            if not path or not os.path.exists(path):
                return False
            if str(path).lower().endswith(_VIDEO_EXTS):
                return True
            try:
                with Image.open(path) as im:
                    im.verify()
                return True
            except Exception:
                logger.warning("分鏡規劃略過損毀或無法辨識的圖片素材：%s", path)
                return False

        # 與 _build_frame_renderer 嚴格對齊有效性過濾
        sb_items_cfg = [
            it for it in (style_cfg.get("storyboard_items") or [])
            if isinstance(it, dict) and _is_usable_media(str(it.get("path") or ""))
        ]
        if style_cfg.get("storyboard_items"):
            style_cfg = dict(style_cfg)
            style_cfg["storyboard_items"] = sb_items_cfg

        # 分鏡時間表一律以「整首歌」規劃：裁切片段（如 9:16 副歌短片，含從 0.0s 起剪）時，再用 storyboard_time_offset
        # 對齊到片段起點，確保短片裡的換景點與主片同一個歌曲時間（手動切入時間也以整首歌為準）。
        is_clip = (s_t > 0.0) or (end_sec is not None and e_t < full_dur - 0.5)
        sb_plan_dur = full_dur if is_clip else duration
        sb_rhythm = analyze_audio_rhythm(y_full, sr=sr_vis, duration=full_dur) if is_clip else rhythm_data
        storyboard_time_offset = s_t if is_clip else 0.0
        if sb_items_cfg:
            manual_starts = [it.get("start_sec") for it in sb_items_cfg]
            storyboard_schedule = plan_storyboard_schedule(len(sb_items_cfg), sb_plan_dur, sb_rhythm, manual_starts=manual_starts)
        else:
            vis_norm = os.path.normcase(os.path.abspath(visual_path)) if visual_path else ""
            sb_extra = [
                p for p in (style_cfg.get("storyboard_paths") or [])
                if p and os.path.normcase(os.path.abspath(p)) != vis_norm and _is_usable_media(p)
            ]
            if style_cfg.get("storyboard_paths"):
                style_cfg = dict(style_cfg)
                style_cfg["storyboard_paths"] = sb_extra
            total_sb = (1 if _is_usable_media(visual_path) else 0) + len(sb_extra)
            storyboard_schedule = plan_storyboard_schedule(total_sb, sb_plan_dur, sb_rhythm) if total_sb >= 2 else None

        # HDR 背景影片在主程序只轉一次 SDR（平行工作程序直接共用同一個暫存檔），渲染結束後刪除
        cleanup_stale_sdr_cache()
        video_srcs = [visual_path] + [it["path"] for it in sb_items_cfg] + list(style_cfg.get("storyboard_paths") or [])
        video_srcs += [it.get("path") for it in style_cfg.get("overlay_items") or ()]
        seen_srcs = set()
        for vp in video_srcs:
            if not vp or not str(vp).lower().endswith(_VIDEO_EXTS) or not os.path.exists(vp):
                continue
            key = os.path.normcase(os.path.abspath(vp))
            if key in seen_srcs:
                continue
            seen_srcs.add(key)
            try:
                sdr_p, created = prepare_sdr_video(vp, allow_convert=True)
                if created:
                    sdr_temp_paths.append(sdr_p)
            except Exception:
                logger.warning("HDR 偵測／轉換略過，改用原影片：%s", vp, exc_info=True)

        fps = int(style_cfg.get("fps", 30))
        use_gpu = bool(style_cfg.get("enable_gpu", True)) and _check_nvenc_available()
        selected_codec = "h264_nvenc" if use_gpu else "libx264"
        is_hq = is_high_quality_mode(style_cfg.get("quality_mode", "hq"))
        x264_preset = "veryfast" if is_hq else "ultrafast"
        x264_params = ["-crf", "19", "-pix_fmt", "yuv420p", "-movflags", "+faststart"] if is_hq else ["-crf", "23", "-pix_fmt", "yuv420p"]
        nvenc_params = ["-cq", "20", "-pix_fmt", "yuv420p", "-movflags", "+faststart"] if is_hq else ["-cq", "25", "-pix_fmt", "yuv420p"]

        workers = choose_parallel_worker_count(
            duration,
            enable_parallel=enable_parallel,
            use_gpu_codec=(selected_codec == "h264_nvenc"),
        )

        def _join_and_verify():
            """兩條渲染路徑共用的收尾：拼接固定片頭片尾，再檢查最後的成品。"""
            extra = [p for p in (str(style_cfg.get(k) or "").strip() for k in ("intro_video_path", "outro_video_path"))
                     if p and os.path.isfile(p)]
            if extra:
                _emit_prog(98.5, f"🎞️ {stage_label} 正在拼接固定片頭／片尾影片...", "#38BDF8")
                joined = concat_intro_outro_videos(
                    main_mp4=output_path, output_path=output_path,
                    width=W_out, height=H_out, fps=fps,
                    intro_path=str(style_cfg.get("intro_video_path") or "").strip(),
                    outro_path=str(style_cfg.get("outro_video_path") or "").strip(),
                    use_gpu=use_gpu,
                )
                if joined != output_path:
                    raise RuntimeError(f"片頭／片尾已拼接，但無法寫回成品：{joined}")
            _emit_prog(99.0, f"🔎 {stage_label} 正在檢查成品...", "#38BDF8")
            verify_rendered_mp4(
                output_path,
                expected_duration=total_video_dur + sum(float(probe_media_info(p)["duration"]) for p in extra),
                visual_path=(style_cfg.get("storyboard_items") or [{}])[0].get("path") or visual_path or "",
                audio_path=audio_path,
                audio_start=s_t,
            )

        # ==================== 路徑 A：多核心分段平行渲染 ====================
        if workers >= 2:
            logger.info("啟動 %d 核心平行高畫質渲染：%s (%.1fs @ %dfps, codec=%s)", workers, output_path, total_video_dur, fps, selected_codec)
            work_dir = tempfile.mkdtemp(prefix="dreamer_par_")
            y_vis_path = os.path.join(work_dir, "y_vis.npy")
            np.save(y_vis_path, y_vis)

            total_frames = max(1, int(round(total_video_dur * fps)))
            frame_bounds = [int(round(k * total_frames / workers)) for k in range(workers + 1)]
            chunk_preset = "p4" if selected_codec == "h264_nvenc" else x264_preset
            chunk_params = (
                ["-cq", "20" if is_hq else "25", "-pix_fmt", "yuv420p"]
                if selected_codec == "h264_nvenc"
                else ["-crf", "19" if is_hq else "23", "-pix_fmt", "yuv420p"]
            )
            threads_per_worker = max(2, (multiprocessing.cpu_count() or 4) // workers)

            ctx = multiprocessing.get_context("spawn")
            prog_q = ctx.Queue()
            result_q = ctx.Queue()
            mp_cancel = ctx.Event()

            procs = []
            chunk_totals: Dict[int, int] = {}
            chunk_done: Dict[int, int] = {}
            expected_chunks: List[str] = []

            for k in range(workers):
                f0, f1 = frame_bounds[k], frame_bounds[k + 1]
                if f1 <= f0:
                    continue
                c_start = f0 / float(fps)
                c_dur = (f1 - f0) / float(fps)
                c_out = os.path.join(work_dir, f"chunk_{k:02d}.mp4")
                expected_chunks.append(c_out)
                chunk_totals[k] = max(1, f1 - f0)
                chunk_done[k] = 0
                job = {
                    "chunk_idx": k,
                    "chunk_start": c_start,
                    "chunk_dur": c_dur,
                    "chunk_frames": int(f1 - f0),
                    "chunk_out_path": c_out,
                    "y_vis_path": y_vis_path,
                    "sr_vis": sr_vis,
                    "duration": duration,
                    "visual_path": visual_path,
                    "cd_cover_path": cd_cover_path,
                    "display_title": display_title,
                    "subtitles": subtitles,
                    "word_timing_map": word_timing_map,
                    "style_cfg": style_cfg,
                    "fd": fd,
                    "fps": fps,
                    "codec": selected_codec,
                    "preset": chunk_preset,
                    "ffmpeg_params": chunk_params,
                    "threads_per_worker": threads_per_worker,
                    "rhythm_data": rhythm_data,
                    "storyboard_schedule": storyboard_schedule,
                    "storyboard_time_offset": storyboard_time_offset,
                }
                p = ctx.Process(target=_render_chunk_worker, args=(job, prog_q, result_q, mp_cancel), daemon=True)
                p.start()
                procs.append(p)

            results: Dict[int, Tuple[str, str]] = {}
            total_expected_frames = sum(chunk_totals.values()) or 1

            try:
                while len(results) < len(procs):
                    if _is_cancelled():
                        mp_cancel.set()
                        for p in procs:
                            p.join(timeout=2.0)
                            if p.is_alive():
                                _terminate_process_tree(p)
                                p.join(timeout=1.0)
                        raise InterruptedError("使用者已取消合成。")

                    while not prog_q.empty():
                        try:
                            c_idx, done_f, tot_f = prog_q.get_nowait()
                            chunk_done[c_idx] = min(done_f, tot_f)
                            chunk_totals[c_idx] = max(1, tot_f)
                        except Exception:
                            break

                    _drain_result_queue(result_q, results, chunk_done, chunk_totals)

                    done_sum = sum(chunk_done.values())
                    tot_sum = max(1, sum(chunk_totals.values()))
                    pct = min(96.0, (done_sum / tot_sum) * 96.0)
                    _emit_prog(
                        pct,
                        f"⚡ {stage_label} {len(procs)} 核心平行合成中... {pct:.1f}% ({done_sum}/{tot_sum} 幀)",
                    )

                    # 若所有子程序皆已結束，再給佇列短暫同步時間並完整 drain 一次，避免漏收最後一筆結果而白重跑！
                    if all(not p.is_alive() for p in procs):
                        time.sleep(0.05)
                        _drain_result_queue(result_q, results, chunk_done, chunk_totals)
                        break
                    time.sleep(0.15)
            finally:
                for p in procs:
                    p.join(timeout=2.0)
                    if p.is_alive():
                        _terminate_process_tree(p)
                        p.join(timeout=1.0)
                # 全部子程序收尾後再補收一次殘留結果
                _drain_result_queue(result_q, results, chunk_done, chunk_totals)

            failed = [(k, info) for k, (st, info) in results.items() if st != "ok"]
            if _is_cancelled():
                raise InterruptedError("使用者已取消合成。")

            if not failed and len(results) == len(procs):
                _emit_prog(97.0, f"⚡ {stage_label} 正在無損合併分段與混音...", "#38BDF8")
                _mux_chunks_with_audio(
                    chunk_paths=expected_chunks,
                    audio_path=audio_path,
                    output_path=output_path,
                    start_sec=s_t,
                    duration=duration,
                    fade_sec=fade_sec,
                    work_dir=work_dir,
                    total_video_dur=total_video_dur,
                    ending_fx_key=ending_fx_key,
                    ending_fx_start=ending_fx_start,
                    ending_sfx_path=resolved_sfx_path,
                    enable_loudnorm=bool(style_cfg.get("enable_loudnorm", False)),
                )
                _join_and_verify()
                _emit_prog(100.0, f"✅ {stage_label} 平行合成完成！")
                return output_path

            logger.warning("平行渲染部分分段失敗，自動改以單處理序重試：%s", failed)

        # ==================== 路徑 B：單處理序 FFmpeg Pipe 直寫高畫質渲染 ====================
        logger.info("啟動單處理序 FFmpeg 直寫高畫質渲染：%s (%.1fs @ %dfps, codec=%s)", output_path, total_video_dur, fps, selected_codec)
        make_frame, open_video_clips = _build_frame_renderer(
            y_vis=y_vis,
            sr_vis=sr_vis,
            duration=duration,
            visual_path=visual_path,
            cd_cover_path=cd_cover_path,
            display_title=display_title,
            subtitles=subtitles,
            word_timing_map=word_timing_map,
            style_cfg=style_cfg,
            fd=fd,
            cancel_check=_is_cancelled,
            warmup_start_t=0.0,
            fps=fps,
            rhythm_data=rhythm_data,
            storyboard_schedule=storyboard_schedule,
            storyboard_time_offset=storyboard_time_offset,
        )

        cpu_threads = max(2, (multiprocessing.cpu_count() or 4) - 1)
        enable_loudnorm = bool(style_cfg.get("enable_loudnorm", False))

        def _stage_prog_pipe(idx_f, tot_f, pct):
            _emit_prog(pct * 0.95, f"⚡ {stage_label} 合成中... {pct * 0.95:.1f}% (第 {idx_f}/{tot_f} 幀)")

        try:
            _encode_frames_via_ffmpeg_pipe(
                make_frame=make_frame,
                duration=total_video_dur,
                fps=fps,
                output_path=temp_video_path,
                codec=selected_codec,
                preset="p4" if selected_codec == "h264_nvenc" else x264_preset,
                ffmpeg_params=nvenc_params if selected_codec == "h264_nvenc" else x264_params,
                threads=cpu_threads,
                cancel_check=_is_cancelled,
                progress_cb=_stage_prog_pipe,
            )
        except InterruptedError:
            raise
        except Exception:
            if _is_cancelled():
                raise InterruptedError("使用者已取消合成。")
            if selected_codec != "libx264":
                logger.warning("GPU 編碼器 (%s) 寫入失敗，自動改用 CPU libx264 重試", selected_codec, exc_info=True)
                reset_fn = getattr(make_frame, "reset_state", None)
                if callable(reset_fn):
                    reset_fn()
                _encode_frames_via_ffmpeg_pipe(
                    make_frame=make_frame,
                    duration=total_video_dur,
                    fps=fps,
                    output_path=temp_video_path,
                    codec="libx264",
                    preset=x264_preset,
                    ffmpeg_params=x264_params,
                    threads=cpu_threads,
                    cancel_check=_is_cancelled,
                    progress_cb=_stage_prog_pipe,
                )
            else:
                raise

        _emit_prog(97.0, f"🔊 {stage_label} 正在無損封裝視訊與音軌...", "#38BDF8")
        _mux_video_with_audio_and_sfx(
            video_input_args=["-i", temp_video_path],
            audio_path=audio_path,
            output_path=output_path,
            start_sec=s_t,
            music_dur=duration,
            total_video_dur=total_video_dur,
            fade_sec=fade_sec,
            ending_fx_key=ending_fx_key,
            ending_fx_start=ending_fx_start,
            ending_sfx_path=resolved_sfx_path,
            enable_loudnorm=enable_loudnorm,
        )
        _join_and_verify()
        _emit_prog(100.0, f"✅ {stage_label} 合成完成！")
        return output_path
    finally:
        for res in [audio_clip, raw_audio_clip, parent_video_clip] + list(open_video_clips):
            _safe_close_clip(res)
        if prelude_dir is not None:
            prelude_dir.cleanup()
        for tmp_p in [temp_audio_path, temp_video_path, temp_sfx_path] + sdr_temp_paths:
            if tmp_p and os.path.exists(tmp_p):
                try:
                    os.remove(tmp_p)
                except OSError:
                    pass
        if work_dir and os.path.isdir(work_dir):
            shutil.rmtree(work_dir, ignore_errors=True)
