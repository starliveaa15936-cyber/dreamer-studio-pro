# -*- coding: utf-8 -*-
"""
Dreamer Studio Pro — 純 FFmpeg 快速音訊解碼模組（零 MoviePy 依賴）。
直接透過 FFmpeg pipe 解碼單聲道 float32 波形（支援音訊與影片容器），
較 MoviePy AudioFileClip.to_soundarray() 快 3~5 倍且零檔案句柄洩漏。
"""

import os
import subprocess
from typing import Optional, Tuple

import numpy as np

from lyrics_aligner import get_ffmpeg_exe


def load_audio_mono_ffmpeg(
    audio_path: str,
    sr: int = 22050,
    start_sec: Optional[float] = None,
    duration: Optional[float] = None,
) -> Tuple[np.ndarray, float]:
    """
    以 FFmpeg 解碼任意音訊／影片檔為單聲道 float32 波形。
    回傳 (mono_float32_array, actual_duration_sec)。
    """
    if not audio_path or not os.path.exists(audio_path):
        raise FileNotFoundError(f"找不到音訊檔案：{audio_path}")

    ffmpeg = get_ffmpeg_exe()
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error"]
    if start_sec is not None and float(start_sec) > 0.0:
        cmd += ["-ss", f"{float(start_sec):.4f}"]
    cmd += ["-i", audio_path]
    if duration is not None and float(duration) > 0.0:
        cmd += ["-t", f"{float(duration):.4f}"]
    cmd += ["-vn", "-af", "aformat=channel_layouts=stereo,pan=mono|c0=0.5*c0+0.5*c1", "-ac", "1", "-ar", str(int(sr)), "-f", "f32le", "pipe:1"]

    creationflags = 0x08000000 if os.name == "nt" else 0
    proc = subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=300,
        creationflags=creationflags,
    )
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"FFmpeg 音訊解碼失敗：{err}")

    raw = proc.stdout
    usable = (len(raw) // 4) * 4
    if usable <= 0:
        return np.zeros(0, dtype=np.float32), 0.0
    mono = np.frombuffer(raw[:usable], dtype=np.float32).astype(np.float32, copy=True)
    dur_sec = len(mono) / float(sr)
    return mono, dur_sec


def separate_instrumental_demucs(
    audio_path: str,
    cache_root: Optional[str] = None,
    model_name: str = "htdemucs",
    timeout_sec: float = 600.0,
) -> str:
    """
    使用本機 Demucs 分離人聲並取得純伴奏音軌 (no_vocals.wav)，供一鍵輸出 KTV 純伴唱版 MV。
    依 (檔案路徑, 修改時間) 快取於 tempdir，同一首歌重複渲染免重複分離。
    """
    import hashlib
    import sys
    import tempfile

    if not audio_path or not os.path.isfile(audio_path):
        raise FileNotFoundError(f"找不到音訊檔案：{audio_path}")

    abs_p = os.path.abspath(audio_path)
    mtime = int(os.path.getmtime(abs_p))
    sig = hashlib.md5(f"{abs_p}|{mtime}|{model_name}".encode("utf-8", errors="ignore")).hexdigest()[:12]
    root = cache_root or os.path.join(tempfile.gettempdir(), "dreamer_demucs_cache")
    job_dir = os.path.join(root, sig)
    stem = os.path.splitext(os.path.basename(abs_p))[0]
    expected = os.path.join(job_dir, model_name, stem, "no_vocals.wav")
    if os.path.isfile(expected) and os.path.getsize(expected) > 1024:
        return expected

    os.makedirs(job_dir, exist_ok=True)
    creationflags = 0x08000000 if os.name == "nt" else 0
    cmd = [
        sys.executable, "-m", "demucs",
        "--two-stems=vocals",
        "-n", model_name,
        "-o", job_dir,
        abs_p,
    ]
    proc = subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=timeout_sec,
        creationflags=creationflags,
    )
    if proc.returncode != 0 or not os.path.isfile(expected):
        err = proc.stderr.decode("utf-8", errors="replace").strip()[-350:]
        raise RuntimeError(f"Demucs 人聲分離失敗（請確認已安裝 demucs 套件）：{err}")
    return expected
