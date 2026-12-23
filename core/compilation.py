# -*- coding: utf-8 -*-
"""
Dreamer Studio Pro — 長合輯模式核心引擎 (MV Compilation Engine)

將先前已製作完成的多支 MV 合成為單一長合輯影片，並自動產出：
  1. 合輯主影片 (.mp4) — 支援三種銜接模式：
     - stream_copy : 極速無損直拼（相同規格幾秒完成、畫質零損耗）
     - fade_black  : 平滑淡黑過場＋統一規格重編（跨解析度／跨編碼皆可拼、逐首分段記憶體恆定、可選 -14 LUFS 音量統一）
     - crossfade   : 視音訊交叉淡化（xfade + acrossfade 絲滑銜接）
  2. YouTube 時間軸歌單章節 (.txt) — 自動依各首實際長度與轉場重疊計算精準時間戳（00:00 起算）
  3. 合併字幕檔 (.srt) — 自動偵測各 MV 同名 .srt 並依偏移時間合併為單一完整合輯字幕
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from typing import Callable, Dict, List, Optional, Tuple

from imageio_ffmpeg import get_ffmpeg_exe

from core.bt709 import TAG_BT709, TO_BT709

logger = logging.getLogger("dreamer_studio")

VIDEO_EXTS = (".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v")

COMPILATION_MODE_LABELS = {
    "stream_copy": "極速無損直拼（相同規格 · 幾秒完成）",
    "fade_black": "平滑淡黑過場（統一規格 · 跨解析度可拼）",
    "crossfade": "視音訊交叉淡化（Crossfade · 絲滑銜接）",
}


def clean_track_title_from_filename(path: str) -> str:
    """從 MV 檔名自動清理出乾淨曲目名稱，供 YouTube 章節清單預設顯示。"""
    stem = os.path.splitext(os.path.basename(str(path or "")))[0].strip()
    if not stem:
        return "未命名曲目"
    # 移除常見輸出後綴（例如 _MV, _fastsub, _rendered, _short, _1080p）
    cleaned = re.sub(
        r"(?:[_\-\s]+(?:mv|rendered|fastsub|short|final|1080p|4k|720p|hq|hd))+$",
        "",
        stem,
        flags=re.IGNORECASE,
    ).strip(" _-")
    return cleaned or stem


def find_companion_srt(video_path: str) -> str:
    """檢查與影片同目錄、同檔名的 .srt 字幕檔是否存在。"""
    if not video_path:
        return ""
    base, _ = os.path.splitext(video_path)
    cand = base + ".srt"
    return cand if os.path.isfile(cand) else ""


def probe_compilation_clip(path: str) -> Dict:
    """
    使用內建 FFmpeg 探測單支 MV 的詳細規格（不依賴 ffprobe.exe，100% 離線相容）。
    回傳欄位：
      path, title, exists, duration, width, height, fps, vcodec, acodec, sample_rate,
      channels, color（像素格式與色彩標記）,
      has_video, has_audio, srt_path, size_bytes
    """
    info: Dict = {
        "path": str(path or ""),
        "title": clean_track_title_from_filename(path),
        "exists": False,
        "duration": 0.0,
        "width": 0,
        "height": 0,
        "fps": 30.0,
        "vcodec": "",
        "acodec": "",
        "sample_rate": 0,
        "channels": "",
        "color": "",
        "has_video": False,
        "has_audio": False,
        "srt_path": find_companion_srt(path),
        "size_bytes": 0,
    }
    if not path or not os.path.isfile(path):
        return info

    info["exists"] = True
    try:
        info["size_bytes"] = int(os.path.getsize(path))
    except OSError:
        info["size_bytes"] = 0

    ffmpeg_exe = get_ffmpeg_exe()
    creationflags = 0x08000000 if os.name == "nt" else 0
    try:
        proc = subprocess.run(
            [ffmpeg_exe, "-hide_banner", "-i", path],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=creationflags,
            timeout=20,
        )
        stderr_txt = proc.stderr.decode("utf-8", errors="ignore")
    except Exception:
        return info

    m_dur = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", stderr_txt)
    if m_dur:
        info["duration"] = (
            int(m_dur.group(1)) * 3600.0
            + int(m_dur.group(2)) * 60.0
            + float(m_dur.group(3))
        )

    m_vid = re.search(r"Stream\s+#\d+:\d+[^\n]*Video:\s*([^\n]+)", stderr_txt)
    if m_vid:
        info["has_video"] = True
        vline = m_vid.group(1)
        m_vc = re.match(r"([a-zA-Z0-9_]+)", vline.strip())
        if m_vc:
            info["vcodec"] = m_vc.group(1).lower()
        m_res = re.search(r"(?:^|,\s*)(\d{2,5})x(\d{2,5})(?:\s|\[|,|$)", vline)
        if m_res:
            info["width"] = int(m_res.group(1))
            info["height"] = int(m_res.group(2))
        m_col = re.search(r"\b(yuv\w+)(?:\(([^)]*)\))?", vline)
        if m_col:
            # 例：yuv420p(tv, bt709, progressive)；掃描方式不影響直拼，不列入比較
            tags = [t.strip() for t in (m_col.group(2) or "").split(",")]
            info["color"] = ",".join([m_col.group(1), *(t for t in tags if t and "progressive" not in t)])
        m_fps = re.search(r"(\d+(?:\.\d+)?)\s*fps", vline)
        if m_fps:
            try:
                info["fps"] = round(float(m_fps.group(1)), 3)
            except ValueError:
                pass

    m_aud = re.search(r"Stream\s+#\d+:\d+[^\n]*Audio:\s*([^\n]+)", stderr_txt)
    if m_aud:
        info["has_audio"] = True
        aline = m_aud.group(1)
        m_ac = re.match(r"([a-zA-Z0-9_]+)", aline.strip())
        if m_ac:
            info["acodec"] = m_ac.group(1).lower()
        m_sr = re.search(r"(\d+)\s*Hz", aline)
        if m_sr:
            info["sample_rate"] = int(m_sr.group(1))
        m_ch = re.search(r"Hz,\s*([^,\s]+)", aline)
        if m_ch:
            info["channels"] = m_ch.group(1).lower()

    return info


def can_stream_copy(clips: List[Dict]) -> Tuple[bool, str]:
    """
    檢查清單中的所有 MV 是否適合「極速無損直拼 (Stream Copy)」。
    回傳 (ok, reason)。
    """
    if not clips:
        return False, "尚未匯入任何 MV 影片"
    if len(clips) == 1:
        if not clips[0].get("has_video"):
            return False, "影片缺少有效視訊軌"
        return True, "單支影片可直接無損複製"

    ref = clips[0]
    if not ref.get("has_video"):
        return False, f"第 1 首缺少有效視訊軌（{ref.get('title', '')}）"

    ref_res = (int(ref.get("width") or 0), int(ref.get("height") or 0))
    ref_vc = str(ref.get("vcodec") or "").lower()
    ref_ac = str(ref.get("acodec") or "").lower()
    ref_has_a = bool(ref.get("has_audio"))
    ref_fps = float(ref.get("fps") or 30.0)

    for idx, c in enumerate(clips[1:], start=2):
        if not c.get("has_video"):
            return False, f"第 {idx} 首缺少有效視訊軌（{c.get('title', '')}）"
        res = (int(c.get("width") or 0), int(c.get("height") or 0))
        if res != ref_res:
            return (
                False,
                f"第 {idx} 首解析度 ({res[0]}×{res[1]}) 與第 1 首 ({ref_res[0]}×{ref_res[1]}) 不同",
            )
        vc = str(c.get("vcodec") or "").lower()
        if vc and ref_vc and vc != ref_vc:
            return False, f"第 {idx} 首視訊編碼 ({vc}) 與第 1 首 ({ref_vc}) 不同"
        if bool(c.get("has_audio")) != ref_has_a:
            return False, f"第 {idx} 首音訊軌有無與第 1 首不一致"
        ac = str(c.get("acodec") or "").lower()
        if ref_has_a and ac and ref_ac and ac != ref_ac:
            return False, f"第 {idx} 首音訊編碼 ({ac}) 與第 1 首 ({ref_ac}) 不同"
        # 串流複製只沿用第 1 首的解碼參數，任一項不同都會變調、失同步或偏色
        for key, label in (("sample_rate", "音訊取樣率"), ("channels", "音訊聲道"), ("color", "像素格式或色彩標記")):
            if c.get(key) and ref.get(key) and c[key] != ref[key]:
                return False, f"第 {idx} 首{label} ({c[key]}) 與第 1 首 ({ref[key]}) 不同"
        fps = float(c.get("fps") or 30.0)
        if abs(fps - ref_fps) > 0.5:
            return False, f"第 {idx} 首幀率 ({fps:.2f} fps) 與第 1 首 ({ref_fps:.2f} fps) 不同"

    return True, f"全部 {len(clips)} 首規格一致（{ref_res[0]}×{ref_res[1]} · {ref_fps:.0f}fps），適用極速無損直拼"


def format_chapter_timestamp(sec: float, use_hours: bool = False) -> str:
    """格式化 YouTube 章節時間戳：小於 1 小時用 MM:SS，滿 1 小時用 H:MM:SS。"""
    total = max(0, int(round(float(sec or 0.0))))
    h = total // 3600
    m = (total % 3600) // 60
    s = total % 60
    if use_hours or h > 0:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def compute_effective_crossfade(dur_a: float, dur_b: float, requested_sec: float) -> float:
    """計算兩首之間實際可套用的安全交叉淡化秒數（不超過較短曲目的 40%）。"""
    req = max(0.0, float(requested_sec or 0.0))
    if req <= 0.05:
        return 0.0
    limit = min(max(0.0, float(dur_a)), max(0.0, float(dur_b))) * 0.4
    return round(min(req, limit), 3)


def build_compilation_chapters(
    clips: List[Dict],
    transition_mode: str = "stream_copy",
    transition_sec: float = 0.0,
    loop_count: int = 1,
) -> Tuple[List[Tuple[float, str]], float]:
    """
    依曲目清單、銜接模式與循環次數計算每首在合輯中的精準起始秒數與總時長。
    第一輪列出每首歌獨立章節；第二輪起每輪僅於開頭標註一筆 "Loop (Repeat)"（第三輪起為 "Loop (Repeat) 2" 等）。
    回傳 ([(start_sec, title), ...], total_duration_sec)。
    """
    if not clips:
        return [], 0.0

    loops = max(1, int(loop_count or 1))
    mode = str(transition_mode or "stream_copy").strip().lower()
    is_xfade = (mode == "crossfade") and (float(transition_sec or 0.0) > 0.05)

    chapters: List[Tuple[float, str]] = []
    cur = 0.0
    prev_dur = 0.0
    global_idx = 0
    for r in range(loops):
        for idx, c in enumerate(clips):
            dur = max(0.0, float(c.get("duration") or 0.0))
            title = str(c.get("title") or clean_track_title_from_filename(c.get("path", ""))).strip()
            if global_idx > 0 and is_xfade:
                overlap = compute_effective_crossfade(prev_dur, dur, transition_sec)
                cur = max(0.0, cur - overlap)
            if r == 0:
                chapters.append((round(cur, 3), title))
            elif idx == 0:
                loop_label = "Loop (Repeat)" if r == 1 else f"Loop (Repeat) {r}"
                chapters.append((round(cur, 3), loop_label))
            cur += dur
            prev_dur = dur
            global_idx += 1

    return chapters, round(cur, 3)


def format_compilation_chapters_text(
    clips: List[Dict],
    compilation_title: str = "",
    transition_mode: str = "stream_copy",
    transition_sec: float = 0.0,
    loop_count: int = 1,
) -> str:
    """產生可直接貼到 YouTube 說明欄的完整合輯歌單與時間軸章節文字。"""
    loops = max(1, int(loop_count or 1))
    chapters, total_dur = build_compilation_chapters(
        clips,
        transition_mode=transition_mode,
        transition_sec=transition_sec,
        loop_count=loops,
    )
    if not chapters:
        return ""

    n_unique = len(clips)
    use_hours = total_dur >= 3600.0
    lines: List[str] = []
    if compilation_title and compilation_title.strip():
        lines.append(f"🎵 {compilation_title.strip()}")
        if loops > 1:
            lines.append(
                f"共 {n_unique} 首 × {loops} 輪循環 · 總時長 {format_chapter_timestamp(total_dur, use_hours=use_hours)}"
            )
        else:
            lines.append(
                f"共 {n_unique} 首 · 總時長 {format_chapter_timestamp(total_dur, use_hours=use_hours)}"
            )
        lines.append("")
    lines.append("⏱ 歌單時間軸 / Tracklist")
    for idx, (st, title) in enumerate(chapters, start=1):
        ts = format_chapter_timestamp(st, use_hours=use_hours)
        if idx <= n_unique:
            lines.append(f"{ts} {idx:02d}. {title}")
        else:
            lines.append(f"{ts} {title}")
    return "\n".join(lines) + "\n"


def _parse_srt_time(ts: str) -> Optional[float]:
    m = re.match(r"\s*(\d+):(\d+):(\d+)[,.](\d+)\s*", ts)
    if not m:
        return None
    return (
        int(m.group(1)) * 3600.0
        + int(m.group(2)) * 60.0
        + int(m.group(3))
        + int(m.group(4).ljust(3, "0")[:3]) / 1000.0
    )


def _format_srt_time(sec: float) -> str:
    ms_total = max(0, int(round(float(sec or 0.0) * 1000.0)))
    h = ms_total // 3600000
    rem = ms_total % 3600000
    m = rem // 60000
    rem %= 60000
    s = rem // 1000
    ms = rem % 1000
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _read_srt_entries(srt_path: str) -> List[Tuple[float, float, str]]:
    if not srt_path or not os.path.isfile(srt_path):
        return []
    try:
        with open(srt_path, "r", encoding="utf-8-sig", errors="replace") as f:
            raw = f.read()
    except OSError:
        return []

    blocks = re.split(r"\r?\n\s*\r?\n", raw.strip())
    entries: List[Tuple[float, float, str]] = []
    for blk in blocks:
        lines = [ln.rstrip() for ln in blk.splitlines() if ln.strip() != ""]
        if len(lines) < 2:
            continue
        time_idx = 1 if "-->" in lines[1] else (0 if "-->" in lines[0] else -1)
        if time_idx < 0:
            continue
        parts = lines[time_idx].split("-->")
        if len(parts) != 2:
            continue
        st = _parse_srt_time(parts[0])
        et = _parse_srt_time(parts[1])
        if st is None or et is None or et <= st:
            continue
        body = "\n".join(lines[time_idx + 1 :]).strip()
        if body:
            entries.append((st, et, body))
    return entries


def merge_compilation_srts(
    clips: List[Dict],
    out_srt_path: str,
    transition_mode: str = "stream_copy",
    transition_sec: float = 0.0,
) -> Optional[str]:
    """
    將各支 MV 同名 .srt 依合輯時間軸偏移合併為單一 .srt 檔。
    若清單內沒有任何有效 .srt 來源，回傳 None。
    """
    chapters, _ = build_compilation_chapters(
        clips,
        transition_mode=transition_mode,
        transition_sec=transition_sec,
    )
    merged: List[Tuple[float, float, str]] = []
    for (offset_sec, _title), clip in zip(chapters, clips):
        srt_p = str(clip.get("srt_path") or find_companion_srt(clip.get("path", ""))).strip()
        if not srt_p or not os.path.isfile(srt_p):
            continue
        clip_dur = max(0.0, float(clip.get("duration") or 0.0))
        for st, et, body in _read_srt_entries(srt_p):
            if clip_dur > 0.0 and st >= clip_dur:
                continue
            eff_et = min(et, clip_dur) if clip_dur > 0.0 else et
            if eff_et <= st:
                continue
            merged.append((offset_sec + st, offset_sec + eff_et, body))

    if not merged:
        return None

    merged.sort(key=lambda item: (item[0], item[1]))
    out_lines: List[str] = []
    for idx, (st, et, body) in enumerate(merged, start=1):
        out_lines.append(str(idx))
        out_lines.append(f"{_format_srt_time(st)} --> {_format_srt_time(et)}")
        out_lines.append(body)
        out_lines.append("")

    os.makedirs(os.path.dirname(os.path.abspath(out_srt_path)), exist_ok=True)
    with open(out_srt_path, "w", encoding="utf-8") as f:
        f.write("\n".join(out_lines))
    return out_srt_path


def _escape_concat_path(path: str) -> str:
    """將檔案路徑轉為 FFmpeg concat demuxer 安全格式（支援單引號與 Windows 路徑）。"""
    abs_p = os.path.abspath(path).replace("\\", "/")
    return abs_p.replace("'", r"'\''")


def _run_ffmpeg_cancellable(
    cmd: List[str],
    cancel_event: Optional[threading.Event] = None,
    timeout_sec: float = 3600.0,
) -> Tuple[int, str]:
    """以可隨時中斷的方式執行 FFmpeg 子程序。"""
    creationflags = 0x08000000 if os.name == "nt" else 0
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        creationflags=creationflags,
    )
    stderr_chunks: List[bytes] = []

    def _drain_stderr():
        assert proc.stderr is not None
        while True:
            chunk = proc.stderr.read(4096)
            if not chunk:
                break
            stderr_chunks.append(chunk)

    t_err = threading.Thread(target=_drain_stderr, daemon=True)
    t_err.start()
    t0 = time.monotonic()

    try:
        while proc.poll() is None:
            if cancel_event is not None and cancel_event.is_set():
                try:
                    proc.terminate()
                    proc.wait(timeout=3.0)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
                raise InterruptedError("使用者已取消合輯合成")
            if (time.monotonic() - t0) > timeout_sec:
                try:
                    proc.kill()
                except Exception:
                    pass
                raise RuntimeError("FFmpeg 合輯合成逾時")
            time.sleep(0.12)
    finally:
        t_err.join(timeout=2.0)
        if proc.stderr is not None:
            try:
                proc.stderr.close()
            except OSError:
                pass

    stderr_txt = b"".join(stderr_chunks).decode("utf-8", errors="replace")
    return int(proc.returncode or 0), stderr_txt


def _build_video_encode_args(use_gpu: bool) -> List[str]:
    if use_gpu:
        return ["-c:v", "h264_nvenc", "-preset", "p4", "-cq", "20"]
    return ["-c:v", "libx264", "-preset", "fast", "-crf", "18"]


def _run_encode_with_gpu_fallback(
    cmd: List[str],
    use_gpu: bool,
    cancel_event: Optional[threading.Event],
) -> Tuple[int, str]:
    rc, err = _run_ffmpeg_cancellable(cmd, cancel_event=cancel_event)
    if rc != 0 and use_gpu and "-c:v" in cmd:
        logger.warning("NVENC 合輯編碼失敗，自動退回 libx264：%s", err[-300:])
        idx_c = cmd.index("-c:v")
        cmd_cpu = list(cmd)
        cmd_cpu[idx_c : idx_c + 6] = _build_video_encode_args(False)
        rc, err = _run_ffmpeg_cancellable(cmd_cpu, cancel_event=cancel_event)
    return rc, err


def _concat_files_stream_copy(
    ffmpeg_exe: str,
    file_paths: List[str],
    output_path: str,
    work_dir: str,
    cancel_event: Optional[threading.Event],
) -> None:
    list_txt = os.path.join(work_dir, "concat_list.txt")
    with open(list_txt, "w", encoding="utf-8") as f:
        for p in file_paths:
            f.write(f"file '{_escape_concat_path(p)}'\n")

    cmd = [
        ffmpeg_exe, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "concat", "-safe", "0", "-i", list_txt,
        "-c", "copy",
        "-movflags", "+faststart",
        output_path,
    ]
    rc, err = _run_ffmpeg_cancellable(cmd, cancel_event=cancel_event)
    if rc != 0 or not os.path.isfile(output_path):
        raise RuntimeError(f"FFmpeg 無損串接失敗：{err.strip()[-500:]}")


def _normalize_single_segment(
    ffmpeg_exe: str,
    clip: Dict,
    out_seg_path: str,
    width: int,
    height: int,
    fps: float,
    fade_in_sec: float,
    fade_out_sec: float,
    enable_loudnorm: bool,
    use_gpu: bool,
    cancel_event: Optional[threading.Event],
) -> None:
    dur = max(0.2, float(clip.get("duration") or 1.0))
    w_i = max(2, int(width) // 2 * 2)
    h_i = max(2, int(height) // 2 * 2)
    fps_val = max(1.0, float(fps or 30.0))

    vf_parts = [
        f"scale={w_i}:{h_i}:force_original_aspect_ratio=decrease",
        f"pad={w_i}:{h_i}:(ow-iw)/2:(oh-ih)/2:black",
        "setsar=1",
        f"fps={fps_val:.3f}",
        TO_BT709,
    ]
    if fade_in_sec > 0.05:
        fi = min(fade_in_sec, dur * 0.4)
        vf_parts.append(f"fade=t=in:st=0:d={fi:.3f}")
    if fade_out_sec > 0.05:
        fo = min(fade_out_sec, dur * 0.4)
        fo_st = max(0.0, dur - fo)
        vf_parts.append(f"fade=t=out:st={fo_st:.3f}:d={fo:.3f}")

    has_audio = bool(clip.get("has_audio"))
    cmd = [ffmpeg_exe, "-y", "-hide_banner", "-loglevel", "error", "-i", clip["path"]]
    if has_audio:
        af_parts = ["aresample=48000", "aformat=channel_layouts=stereo"]
        if enable_loudnorm:
            af_parts.append("loudnorm=I=-14:TP=-1.5:LRA=11")
        if fade_in_sec > 0.05:
            fi = min(fade_in_sec, dur * 0.4)
            af_parts.append(f"afade=t=in:st=0:d={fi:.3f}")
        if fade_out_sec > 0.05:
            fo = min(fade_out_sec, dur * 0.4)
            fo_st = max(0.0, dur - fo)
            af_parts.append(f"afade=t=out:st={fo_st:.3f}:d={fo:.3f}")
        cmd.extend([
            "-vf", ",".join(vf_parts),
            "-af", ",".join(af_parts),
            "-map", "0:v:0", "-map", "0:a:0",
        ])
    else:
        cmd.extend([
            "-f", "lavfi", "-i", f"anullsrc=channel_layout=stereo:sample_rate=48000",
            "-vf", ",".join(vf_parts),
            "-map", "0:v:0", "-map", "1:a:0",
            "-shortest",
        ])

    cmd.extend([
        *_build_video_encode_args(use_gpu),
        "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
        "-movflags", "+faststart",
        out_seg_path,
    ])

    rc, err = _run_encode_with_gpu_fallback(cmd, use_gpu=use_gpu, cancel_event=cancel_event)
    if rc != 0 or not os.path.isfile(out_seg_path):
        raise RuntimeError(f"片段正規化失敗（{clip.get('title', '')}）：{err.strip()[-500:]}")


def _crossfade_pair(
    ffmpeg_exe: str,
    path_a: str,
    dur_a: float,
    path_b: str,
    dur_b: float,
    out_path: str,
    xfade_sec: float,
    use_gpu: bool,
    cancel_event: Optional[threading.Event],
) -> float:
    """將兩支已正規化的同規格影片以 xfade + acrossfade 合成一支，回傳合成後實際總時長。"""
    ov = compute_effective_crossfade(dur_a, dur_b, xfade_sec)
    if ov <= 0.05:
        work_d = os.path.dirname(out_path)
        _concat_files_stream_copy(ffmpeg_exe, [path_a, path_b], out_path, work_d, cancel_event)
        return dur_a + dur_b

    offset = max(0.0, dur_a - ov)
    fc = (
        f"[0:v][1:v]xfade=transition=fade:duration={ov:.3f}:offset={offset:.3f},format=yuv420p,{TAG_BT709}[vout];"
        f"[0:a][1:a]acrossfade=d={ov:.3f}:c1=tri:c2=tri[aout]"
    )
    cmd = [
        ffmpeg_exe, "-y", "-hide_banner", "-loglevel", "error",
        "-i", path_a,
        "-i", path_b,
        "-filter_complex", fc,
        "-map", "[vout]", "-map", "[aout]",
        *_build_video_encode_args(use_gpu),
        "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
        "-movflags", "+faststart",
        out_path,
    ]
    rc, err = _run_encode_with_gpu_fallback(cmd, use_gpu=use_gpu, cancel_event=cancel_event)
    if rc != 0 or not os.path.isfile(out_path):
        raise RuntimeError(f"交叉淡化合成失敗：{err.strip()[-500:]}")
    return max(0.2, dur_a + dur_b - ov)


def render_compilation_video(
    clips: List[Dict],
    output_path: str,
    compilation_title: str = "",
    transition_mode: str = "stream_copy",
    transition_sec: float = 1.0,
    loop_count: int = 1,
    enable_loudnorm: bool = False,
    use_gpu: bool = False,
    write_chapters_txt: bool = True,
    merge_subtitles_srt: bool = False,
    cancel_event: Optional[threading.Event] = None,
    progress_callback: Optional[Callable[[float, str], None]] = None,
) -> Dict:
    """
    將多支已完成的 MV 合成單一長合輯影片（支援多輪循環），並產出 YouTube 時間軸章節 (.txt)。
    """
    def _emit(pct: float, msg: str):
        if progress_callback is not None:
            try:
                progress_callback(float(pct), str(msg))
            except Exception:
                pass

    if not clips:
        raise ValueError("請至少匯入 1 支 MV 影片再進行合輯合成")

    # 重新探測缺漏資訊，確保每支檔案存在且有準確時長
    norm_clips: List[Dict] = []
    for raw in clips:
        p = str(raw.get("path") or "").strip()
        if not p or not os.path.isfile(p):
            raise FileNotFoundError(f"找不到 MV 檔案：{p}")
        if not raw.get("has_video") or float(raw.get("duration") or 0.0) <= 0.0:
            probed = probe_compilation_clip(p)
            probed["title"] = str(raw.get("title") or probed["title"]).strip() or probed["title"]
            if raw.get("srt_path"):
                probed["srt_path"] = raw["srt_path"]
            norm_clips.append(probed)
        else:
            norm_clips.append(dict(raw))

    loops = max(1, int(loop_count or 1))
    mode = str(transition_mode or "stream_copy").strip().lower()
    if mode not in ("stream_copy", "fade_black", "crossfade"):
        mode = "stream_copy"

    # 若要求極速直拼但規格不一致或啟用了音量標準化，自動安全退回平滑淡黑重編（transition_sec=0）
    eff_transition_sec = max(0.0, float(transition_sec or 0.0))
    if mode == "stream_copy":
        ok_copy, reason = can_stream_copy(norm_clips)
        if enable_loudnorm:
            ok_copy, reason = False, "已啟用 -14 LUFS 音量統一，需重新編碼"
        if not ok_copy:
            _emit(5.0, f"⚠ 無法無損直拼（{reason}），自動切換為統一規格重編...")
            mode = "fade_black"
            eff_transition_sec = 0.0

    ffmpeg_exe = get_ffmpeg_exe()
    out_dir = os.path.dirname(os.path.abspath(output_path))
    os.makedirs(out_dir, exist_ok=True)
    tmp_final = f"{output_path}.comp_{uuid.uuid4().hex[:8]}.mp4"
    work_dir = tempfile.mkdtemp(prefix="dreamer_comp_")

    try:
        if mode == "stream_copy":
            expanded_paths = [c["path"] for c in norm_clips] * loops
            loop_hint = f" × {loops} 輪循環" if loops > 1 else ""
            _emit(15.0, f"⚡ 極速無損直拼 {len(norm_clips)} 支 MV{loop_hint} 中...")
            _concat_files_stream_copy(
                ffmpeg_exe,
                expanded_paths,
                tmp_final,
                work_dir,
                cancel_event,
            )
            _emit(90.0, "✅ 無損直拼完成，正在寫入 YouTube 時間軸章節...")
        else:
            ref = norm_clips[0]
            target_w = int(ref.get("width") or 1920)
            target_h = int(ref.get("height") or 1080)
            target_fps = float(ref.get("fps") or 30.0)
            if target_fps < 15.0 or target_fps > 60.0:
                target_fps = 30.0

            n_clips = len(norm_clips)
            seg_paths: List[str] = []
            seg_durs: List[float] = []

            # 階段 1：逐首正規化（記憶體恆定，且每首歌只需正規化一次，後續循環直接複用）
            norm_span = 78.0 if mode == "fade_black" else 55.0
            for idx, clip in enumerate(norm_clips):
                if cancel_event is not None and cancel_event.is_set():
                    raise InterruptedError("使用者已取消合輯合成")
                pct = 5.0 + (idx / float(max(1, n_clips))) * norm_span
                _emit(pct, f"🎬 [{idx + 1}/{n_clips}] 正在正規化：{clip['title']}")

                seg_p = os.path.join(work_dir, f"seg_{idx:03d}.mp4")
                if mode == "fade_black":
                    if loops > 1:
                        fi = eff_transition_sec * 0.5
                        fo = eff_transition_sec * 0.5
                    else:
                        fi = eff_transition_sec * 0.5 if idx > 0 else 0.0
                        fo = eff_transition_sec * 0.5 if idx < (n_clips - 1) else 0.0
                else:
                    fi, fo = 0.0, 0.0

                _normalize_single_segment(
                    ffmpeg_exe=ffmpeg_exe,
                    clip=clip,
                    out_seg_path=seg_p,
                    width=target_w,
                    height=target_h,
                    fps=target_fps,
                    fade_in_sec=fi,
                    fade_out_sec=fo,
                    enable_loudnorm=enable_loudnorm,
                    use_gpu=use_gpu,
                    cancel_event=cancel_event,
                )
                seg_paths.append(seg_p)
                probed_seg = probe_compilation_clip(seg_p)
                seg_durs.append(
                    float(probed_seg.get("duration") or clip.get("duration") or 1.0)
                )

            expanded_seg_paths = seg_paths * loops
            expanded_seg_durs = seg_durs * loops

            # 階段 2：依模式串接
            if mode == "fade_black" or len(expanded_seg_paths) == 1:
                loop_hint = f"（{n_clips} 首 × {loops} 輪）" if loops > 1 else f"（{n_clips} 首）"
                _emit(86.0, f"🔗 正在無損串接正規化曲目{loop_hint}...")
                _concat_files_stream_copy(ffmpeg_exe, expanded_seg_paths, tmp_final, work_dir, cancel_event)
            else:
                # crossfade：成對疊加（每次只開 2 支輸入，絕不爆記憶體）
                cur_path = expanded_seg_paths[0]
                cur_dur = expanded_seg_durs[0]
                total_joins = len(expanded_seg_paths) - 1
                for j in range(total_joins):
                    if cancel_event is not None and cancel_event.is_set():
                        raise InterruptedError("使用者已取消合輯合成")
                    pct = 62.0 + (j / float(max(1, total_joins))) * 28.0
                    _emit(pct, f"✨ 正在交叉淡化銜接第 {j + 1}/{total_joins} 處轉場...")
                    next_out = (
                        tmp_final
                        if j == total_joins - 1
                        else os.path.join(work_dir, f"xfade_{j:03d}.mp4")
                    )
                    cur_dur = _crossfade_pair(
                        ffmpeg_exe=ffmpeg_exe,
                        path_a=cur_path,
                        dur_a=cur_dur,
                        path_b=expanded_seg_paths[j + 1],
                        dur_b=expanded_seg_durs[j + 1],
                        out_path=next_out,
                        xfade_sec=eff_transition_sec,
                        use_gpu=use_gpu,
                        cancel_event=cancel_event,
                    )
                    cur_path = next_out

        # 原子搬移最終輸出檔
        os.replace(tmp_final, output_path)

        # 輸出 YouTube 時間軸歌單章節 .txt
        chapters_text = format_compilation_chapters_text(
            norm_clips,
            compilation_title=compilation_title,
            transition_mode=mode,
            transition_sec=eff_transition_sec,
            loop_count=loops,
        )
        chapters_path: Optional[str] = None
        if write_chapters_txt and chapters_text:
            base, _ = os.path.splitext(output_path)
            chapters_path = f"{base}_chapters.txt"
            with open(chapters_path, "w", encoding="utf-8") as f:
                f.write(chapters_text)

        # 合併同名 .srt 字幕檔（長合輯預設關閉，僅於明確要求時產出）
        srt_path: Optional[str] = None
        if merge_subtitles_srt:
            base, _ = os.path.splitext(output_path)
            srt_path = merge_compilation_srts(
                norm_clips,
                out_srt_path=f"{base}.srt",
                transition_mode=mode,
                transition_sec=eff_transition_sec,
            )

        _, total_dur = build_compilation_chapters(
            norm_clips,
            transition_mode=mode,
            transition_sec=eff_transition_sec,
            loop_count=loops,
        )
        done_hint = f"{len(norm_clips)} 首 × {loops} 輪循環" if loops > 1 else f"共 {len(norm_clips)} 首"
        _emit(100.0, f"🎉 長合輯合成完成（{done_hint}）！")
        return {
            "output_path": output_path,
            "chapters_path": chapters_path,
            "chapters_text": chapters_text,
            "srt_path": srt_path,
            "total_duration": total_dur,
            "track_count": len(norm_clips),
            "loop_count": loops,
            "mode_used": mode,
        }
    finally:
        if os.path.isfile(tmp_final):
            try:
                os.remove(tmp_final)
            except OSError:
                pass
        shutil.rmtree(work_dir, ignore_errors=True)
