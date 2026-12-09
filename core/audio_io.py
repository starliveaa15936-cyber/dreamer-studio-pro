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


def load_audio_stereo_ffmpeg(
    audio_path: str,
    sr: int = 48000,
    start_sec: Optional[float] = None,
    duration: Optional[float] = None,
) -> Tuple[np.ndarray, float]:
    """
    以 FFmpeg 解碼任意音訊／影片檔為立體聲 float32 波形，形狀 (N, 2)。
    回傳 (stereo_float32_array, actual_duration_sec)。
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
    cmd += ["-vn", "-ac", "2", "-ar", str(int(sr)), "-f", "f32le", "pipe:1"]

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
        raise RuntimeError(f"FFmpeg 立體聲音訊解碼失敗：{err}")

    raw = proc.stdout
    usable = (len(raw) // 8) * 8
    if usable <= 0:
        return np.zeros((0, 2), dtype=np.float32), 0.0
    stereo = np.frombuffer(raw[:usable], dtype=np.float32).reshape(-1, 2).copy()
    dur_sec = len(stereo) / float(sr)
    return stereo, dur_sec


def separate_stems_demucs(
    audio_path: str,
    cache_root: Optional[str] = None,
    model_name: str = "htdemucs",
    timeout_sec: float = 600.0,
) -> Tuple[str, str]:
    """
    使用本機 Demucs (--two-stems=vocals) 分離人聲與背景伴奏，
    同時回傳 (vocals_wav_path, no_vocals_wav_path)。
    依 (檔案路徑, 修改時間) 快取於 tempdir，同一首歌重複操作免重複分離。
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
    vocals_wav = os.path.join(job_dir, model_name, stem, "vocals.wav")
    inst_wav = os.path.join(job_dir, model_name, stem, "no_vocals.wav")
    if (
        os.path.isfile(vocals_wav) and os.path.getsize(vocals_wav) > 1024
        and os.path.isfile(inst_wav) and os.path.getsize(inst_wav) > 1024
    ):
        return vocals_wav, inst_wav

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
    if proc.returncode != 0 or not os.path.isfile(inst_wav) or not os.path.isfile(vocals_wav):
        err = proc.stderr.decode("utf-8", errors="replace").strip()[-350:]
        raise RuntimeError(f"Demucs 人聲分離失敗（請確認已安裝 demucs 套件）：{err}")
    return vocals_wav, inst_wav


def separate_instrumental_demucs(
    audio_path: str,
    cache_root: Optional[str] = None,
    model_name: str = "htdemucs",
    timeout_sec: float = 600.0,
) -> str:
    """
    使用本機 Demucs 分離人聲並取得純伴奏音軌 (no_vocals.wav)，供一鍵輸出 KTV 純伴唱版 MV。
    """
    _, inst_wav = separate_stems_demucs(
        audio_path=audio_path,
        cache_root=cache_root,
        model_name=model_name,
        timeout_sec=timeout_sec,
    )
    return inst_wav


def extend_audio_with_crossfade(
    main_audio_path: str,
    ext_audio_path: str,
    output_path: str,
    *,
    main_trim_end_sec: Optional[float] = None,
    ext_start_sec: float = 0.0,
    ext_end_sec: Optional[float] = None,
    crossfade_sec: float = 1.5,
    overlap_mode: str = "crossfade",
    fade_out_sec: float = 0.0,
    ext_gain_db: float = 0.0,
    sr: int = 48000,
) -> Tuple[str, float]:
    """
    將延長音檔無縫拼接至主音訊結尾（適用 Suno 結尾突兀截斷時補接尾奏／Extend 段落）。
    支援兩種重疊銜接模式（overlap_mode）：
      - "crossfade"（預設）：等功率餘弦／正弦交叉淡化，重疊區內主音訊平滑淡出、延長段平滑淡入。
      - "overlay"：直接疊音混合，重疊區內兩段同時完整播放（僅於邊界加極短 30ms 防爆音微淡入/出），
        適合主歌尾音尚未散盡、延長段準拍直接疊入的場景。
    並可選裁切主音訊尾端雜音、指定延長段起終點、微調延長段音量與加上結尾平滑淡出。
    回傳 (output_wav_path, total_duration_sec)。
    """
    import wave

    if not main_audio_path or not os.path.exists(main_audio_path):
        raise FileNotFoundError(f"找不到主音訊檔案：{main_audio_path}")
    if not ext_audio_path or not os.path.exists(ext_audio_path):
        raise FileNotFoundError(f"找不到延長音訊檔案：{ext_audio_path}")

    main_dur_limit = float(main_trim_end_sec) if (main_trim_end_sec is not None and float(main_trim_end_sec) > 0.2) else None
    main_arr, _ = load_audio_stereo_ffmpeg(main_audio_path, sr=sr, start_sec=0.0, duration=main_dur_limit)
    if main_arr.shape[0] == 0:
        raise ValueError("主音訊解碼後長度為 0，無法拼接。")

    ext_s = max(0.0, float(ext_start_sec or 0.0))
    ext_dur_limit = None
    if ext_end_sec is not None and float(ext_end_sec) > ext_s + 0.1:
        ext_dur_limit = float(ext_end_sec) - ext_s
    ext_arr, _ = load_audio_stereo_ffmpeg(ext_audio_path, sr=sr, start_sec=ext_s, duration=ext_dur_limit)
    if ext_arr.shape[0] == 0:
        raise ValueError("延長音檔解碼後長度為 0，請檢查延長起終點設定。")

    gain_db = max(-24.0, min(24.0, float(ext_gain_db or 0.0)))
    if abs(gain_db) > 0.01:
        ext_arr = ext_arr * float(10.0 ** (gain_db / 20.0))

    cf_sec = max(0.0, float(crossfade_sec or 0.0))
    cf_n = int(round(cf_sec * sr))
    max_cf = max(0, min(main_arr.shape[0] - 1, ext_arr.shape[0]))
    cf_n = max(0, min(cf_n, max_cf))
    mode_key = "overlay" if str(overlap_mode or "").strip().lower() == "overlay" else "crossfade"

    if cf_n > 0:
        if mode_key == "overlay":
            m_seg = main_arr[-cf_n:].copy()
            e_seg = ext_arr[:cf_n].copy()
            ramp_n = min(int(round(0.03 * sr)), cf_n // 4)
            if ramp_n > 1:
                r_in = np.linspace(0.0, 1.0, ramp_n, dtype=np.float32)[:, None]
                r_out = np.linspace(1.0, 0.0, ramp_n, dtype=np.float32)[:, None]
                e_seg[:ramp_n] *= r_in
                m_seg[-ramp_n:] *= r_out
            overlap = m_seg + e_seg
        else:
            theta = np.linspace(0.0, np.pi * 0.5, cf_n, dtype=np.float32)[:, None]
            overlap = main_arr[-cf_n:] * np.cos(theta) + ext_arr[:cf_n] * np.sin(theta)
        out = np.concatenate([main_arr[:-cf_n], overlap, ext_arr[cf_n:]], axis=0)
    else:
        out = np.concatenate([main_arr, ext_arr], axis=0)

    fo_sec = max(0.0, float(fade_out_sec or 0.0))
    fo_n = min(int(round(fo_sec * sr)), out.shape[0] // 2)
    if fo_n > 0:
        curve = (0.5 * (1.0 + np.cos(np.linspace(0.0, np.pi, fo_n, dtype=np.float32))))[:, None]
        out[-fo_n:] = out[-fo_n:] * curve

    from core.audio_mixer import soft_limit

    out = soft_limit(out, threshold=0.94, ceiling=0.99)
    out = np.clip(out, -1.0, 1.0)
    pcm16 = (out * 32767.0).astype("<i2")

    out_dir = os.path.dirname(os.path.abspath(output_path))
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    tmp_wav = f"{output_path}.tmp_{os.getpid()}.wav"
    try:
        with wave.open(tmp_wav, "wb") as wf:
            wf.setnchannels(2)
            wf.setsampwidth(2)
            wf.setframerate(int(sr))
            wf.writeframes(pcm16.tobytes())
        os.replace(tmp_wav, output_path)
    finally:
        if os.path.exists(tmp_wav):
            try:
                os.remove(tmp_wav)
            except OSError:
                pass

    total_dur = float(out.shape[0]) / float(sr)
    return output_path, total_dur
