# -*- coding: utf-8 -*-
"""
Dreamer Studio Pro — 背景環境音（氛圍軌）程序化立體聲合成與自訂音檔無縫循環引擎。
純 NumPy + FFmpeg 解碼，無外部音效檔依賴，支援：
  - none  ：關閉
  - rain  ：細雨聲（粉紅雨幕底噪 + 緩慢立體聲呼吸起伏 + 稀疏雨滴微瞬態）
  - vinyl ：黑膠底噪（溫暖類比底噪 + 33⅓ RPM 微幅律動 + 真實黑膠細微炒豆聲）
  - pink  ：柔暖粉紅噪音（1/f 頻譜自然底噪，溫暖不刺耳）
  - white ：柔和白噪音（帶人耳舒適高/低通滾降的平滑白噪音）
  - custom：匯入自訂環境音檔（.mp3/.wav/.flac/.m4a/.ogg），自動以等功率交叉淡化無縫循環
"""

import os
from collections import OrderedDict
from typing import Dict, Optional, Tuple

import numpy as np

from core.audio_io import load_audio_stereo_ffmpeg

AMBIENT_PRESETS: Tuple[Tuple[str, str], ...] = (
    ("none", "關閉（無背景環境音）"),
    ("rain", "🌧️ 細雨聲（Rain）"),
    ("vinyl", "📻 黑膠底噪（Vinyl Crackle）"),
    ("pink", "〰️ 柔暖粉紅噪音（Pink Noise）"),
    ("white", "❄️ 柔和白噪音（White Noise）"),
    ("custom", "📂 自訂環境音檔…"),
)

VALID_AMBIENT_PRESETS = tuple(k for k, _ in AMBIENT_PRESETS)
AMBIENT_GAIN_DB_MIN = -40.0
AMBIENT_GAIN_DB_MAX = -4.0
AMBIENT_GAIN_DB_DEFAULT = -22.0

# 目標基準 RMS（在套用 ambient_gain_db 之前），讓所有預設與自訂音檔在相同 dB 下聽感一致
_TARGET_BASE_RMS = 0.18
# 小型記憶體快取：拖曳音量滑桿即時預覽時免重複合成，最多保留 3 筆
_AMBIENT_CACHE: "OrderedDict[Tuple[str, str, int, int, int], np.ndarray]" = OrderedDict()
_AMBIENT_CACHE_MAX = 3


def _normalize_rms(arr: np.ndarray, target_rms: float = _TARGET_BASE_RMS) -> np.ndarray:
    rms = float(np.sqrt(np.mean(arr.astype(np.float64) ** 2)))
    if rms < 1e-8:
        return arr.astype(np.float32, copy=False)
    scale = target_rms / rms
    out = (arr * scale).astype(np.float32)
    peak = float(np.max(np.abs(out)))
    if peak > 0.95:
        out *= 0.95 / peak
    return out


def _apply_edge_fades(arr: np.ndarray, sr: int, fade_in_sec: float = 1.5, fade_out_sec: float = 2.0) -> np.ndarray:
    n = len(arr)
    if n <= 16:
        return arr
    fi = min(int(round(fade_in_sec * sr)), n // 4)
    fo = min(int(round(fade_out_sec * sr)), n // 4)
    if fi > 1:
        ramp_in = (0.5 - 0.5 * np.cos(np.linspace(0.0, np.pi, fi, dtype=np.float32)))
        if arr.ndim == 2:
            arr[:fi] *= ramp_in[:, None]
        else:
            arr[:fi] *= ramp_in
    if fo > 1:
        ramp_out = (0.5 + 0.5 * np.cos(np.linspace(0.0, np.pi, fo, dtype=np.float32)))
        if arr.ndim == 2:
            arr[-fo:] *= ramp_out[:, None]
        else:
            arr[-fo:] *= ramp_out
    return arr


def _spectral_shape_noise(
    rng: np.random.Generator,
    n: int,
    sr: int,
    slope_exp: float,
    hp_hz: float = 40.0,
    lp_hz: float = 12000.0,
) -> np.ndarray:
    """在頻域以 FFT 產生指定斜率（0=白、0.5=粉紅、1.0=棕）與帶通滾降的平滑 1D 噪音。"""
    white = rng.standard_normal(n).astype(np.float32)
    spec = np.fft.rfft(white)
    freqs = np.fft.rfftfreq(n, d=1.0 / float(sr)).astype(np.float32)
    # 避免 DC 除以 0
    safe_f = np.maximum(freqs, 1.0)
    weight = np.power(safe_f, -float(slope_exp))
    weight[0] = 0.0
    if hp_hz > 0.0:
        hp = (freqs ** 2) / (freqs ** 2 + float(hp_hz) ** 2)
        weight *= hp
    if lp_hz > 0.0:
        lp = 1.0 / np.sqrt(1.0 + (freqs / float(lp_hz)) ** 4)
        weight *= lp
    shaped = np.fft.irfft(spec * weight, n=n).astype(np.float32)
    return shaped


def _synthesize_rain_channel(rng: np.random.Generator, n: int, sr: int, phase_offset: float) -> np.ndarray:
    # 1. 穩定細雨主體（略偏粉紅的寬頻雨幕 + 柔和低頻遠雷/空氣感）
    bed = _spectral_shape_noise(rng, n, sr, slope_exp=0.58, hp_hz=90.0, lp_hz=7200.0)
    bed = _normalize_rms(bed, 0.16)

    # 2. 緩慢自然的雨勢呼吸起伏（0.08~0.15 Hz）
    t = np.arange(n, dtype=np.float32) / float(sr)
    swell = (
        0.86
        + 0.09 * np.sin(2.0 * np.pi * 0.09 * t + phase_offset)
        + 0.05 * np.sin(2.0 * np.pi * 0.17 * t + phase_offset * 1.7)
    ).astype(np.float32)
    sig = bed * swell

    # 3. 稀疏輕柔雨滴微瞬態（每秒約 14 滴，短促柔和不刺耳）
    dur_sec = n / float(sr)
    n_drops = max(1, int(dur_sec * 14))
    drop_len = max(16, int(sr * 0.009))
    drop_t = np.arange(drop_len, dtype=np.float32) / float(sr)
    positions = rng.integers(0, max(1, n - drop_len), size=n_drops)
    freqs = rng.uniform(1400.0, 4200.0, size=n_drops).astype(np.float32)
    amps = rng.uniform(0.03, 0.11, size=n_drops).astype(np.float32)
    env = np.exp(-drop_t * 360.0).astype(np.float32) * (1.0 - np.exp(-drop_t * 2400.0)).astype(np.float32)
    for idx in range(n_drops):
        pos = int(positions[idx])
        sig[pos : pos + drop_len] += np.sin(2.0 * np.pi * freqs[idx] * drop_t) * env * amps[idx]

    return _normalize_rms(sig, _TARGET_BASE_RMS)


def _synthesize_vinyl_channel(rng: np.random.Generator, n: int, sr: int, phase_offset: float) -> np.ndarray:
    # 1. 類比唱針暖底噪（粉紅偏棕，低通 4.8kHz）
    hiss = _spectral_shape_noise(rng, n, sr, slope_exp=0.72, hp_hz=65.0, lp_hz=4800.0)
    hiss = _normalize_rms(hiss, 0.12)

    # 2. 33⅓ RPM (0.555 Hz) 輕微週期呼吸感
    t = np.arange(n, dtype=np.float32) / float(sr)
    rpm_mod = (0.92 + 0.08 * np.sin(2.0 * np.pi * 0.555 * t + phase_offset)).astype(np.float32)
    sig = hiss * rpm_mod

    # 3. 細碎灰塵劈啪聲（crackle + 偶發柔和 pop）
    dur_sec = n / float(sr)
    n_crackles = max(1, int(dur_sec * 9))
    c_len = max(12, int(sr * 0.0035))
    ct = np.arange(c_len, dtype=np.float32) / float(sr)
    c_env = np.exp(-ct * 1100.0).astype(np.float32)
    c_pos = rng.integers(0, max(1, n - c_len), size=n_crackles)
    c_amp = rng.uniform(0.08, 0.28, size=n_crackles).astype(np.float32)
    c_sign = rng.choice(np.array([-1.0, 1.0], dtype=np.float32), size=n_crackles)
    for idx in range(n_crackles):
        pos = int(c_pos[idx])
        burst = rng.standard_normal(c_len).astype(np.float32) * c_env
        sig[pos : pos + c_len] += burst * (c_amp[idx] * c_sign[idx])

    # 偶發較明顯一點的溫潤 pop（每秒約 1.4 次）
    n_pops = max(1, int(dur_sec * 1.4))
    p_len = max(16, int(sr * 0.005))
    pt = np.arange(p_len, dtype=np.float32) / float(sr)
    p_pos = rng.integers(0, max(1, n - p_len), size=n_pops)
    p_amp = rng.uniform(0.18, 0.42, size=n_pops).astype(np.float32)
    p_env = np.exp(-pt * 750.0).astype(np.float32)
    for idx in range(n_pops):
        pos = int(p_pos[idx])
        sig[pos : pos + p_len] += np.sin(2.0 * np.pi * 2400.0 * pt) * p_env * p_amp[idx]

    return _normalize_rms(sig, _TARGET_BASE_RMS)


def _loop_custom_audio(file_path: str, n_samples: int, sr: int, channels: int) -> Optional[np.ndarray]:
    if not file_path or not os.path.isfile(file_path):
        return None
    st, _ = load_audio_stereo_ffmpeg(file_path, sr=sr)
    if st is None or len(st) == 0:
        return None
    src = st if channels == 2 else st.mean(axis=1).astype(np.float32)
    src = _normalize_rms(src, _TARGET_BASE_RMS)
    src_len = len(src)
    if src_len >= n_samples:
        return src[:n_samples].copy()

    # 等功率交叉淡化無縫循環（0.5 秒交叉重疊）
    xfade = min(int(round(0.5 * sr)), src_len // 4)
    if xfade < 16:
        reps = int(np.ceil(n_samples / float(src_len)))
        tiled = np.tile(src, (reps, 1)) if channels == 2 else np.tile(src, reps)
        return tiled[:n_samples].astype(np.float32, copy=False)

    step = src_len - xfade
    out_shape = (n_samples, 2) if channels == 2 else (n_samples,)
    out = np.zeros(out_shape, dtype=np.float32)
    fade_in = np.sin(np.linspace(0.0, np.pi * 0.5, xfade, dtype=np.float32))
    fade_out = np.cos(np.linspace(0.0, np.pi * 0.5, xfade, dtype=np.float32))
    if channels == 2:
        fade_in = fade_in[:, None]
        fade_out = fade_out[:, None]

    pos = 0
    first = True
    while pos < n_samples:
        rem = n_samples - pos
        chunk = src[: min(src_len, rem)].copy()
        clen = len(chunk)
        if not first:
            ov = min(xfade, clen)
            out[pos : pos + ov] *= fade_out[:ov]
            chunk[:ov] *= fade_in[:ov]
        out[pos : pos + clen] += chunk
        pos += step
        first = False
    return out


def generate_ambient_array(
    preset: str,
    n_samples: int,
    sr: int,
    channels: int = 2,
    custom_path: str = "",
) -> Optional[np.ndarray]:
    """
    產生長度為 n_samples 的背景環境音陣列（float32，1D mono 或 2D (N, 2) stereo）。
    回傳值已做基準 RMS 正規化與頭尾柔順淡入淡出，可直接乘以線性增益與主音訊相加。
    """
    key = str(preset or "none").strip().lower()
    if key == "none" or key not in VALID_AMBIENT_PRESETS or n_samples <= 0:
        return None

    c_path = os.path.abspath(custom_path) if (key == "custom" and custom_path) else ""
    if key == "custom" and (not c_path or not os.path.isfile(c_path)):
        return None

    ch = 2 if int(channels) == 2 else 1
    cache_key = (key, c_path, int(n_samples), int(sr), ch)
    cached = _AMBIENT_CACHE.get(cache_key)
    if cached is not None:
        _AMBIENT_CACHE.move_to_end(cache_key)
        return cached

    if key == "custom":
        arr = _loop_custom_audio(c_path, int(n_samples), int(sr), ch)
        if arr is None:
            return None
    else:
        seed_map: Dict[str, int] = {"rain": 202601, "vinyl": 202602, "pink": 202603, "white": 202604}
        rng = np.random.default_rng(seed_map.get(key, 202600))

        def _make_ch(phase_off: float) -> np.ndarray:
            if key == "rain":
                return _synthesize_rain_channel(rng, int(n_samples), int(sr), phase_off)
            if key == "vinyl":
                return _synthesize_vinyl_channel(rng, int(n_samples), int(sr), phase_off)
            if key == "pink":
                return _normalize_rms(_spectral_shape_noise(rng, int(n_samples), int(sr), slope_exp=0.5, hp_hz=40.0, lp_hz=10500.0))
            # white
            return _normalize_rms(_spectral_shape_noise(rng, int(n_samples), int(sr), slope_exp=0.0, hp_hz=45.0, lp_hz=13500.0))

        if ch == 2:
            left = _make_ch(0.0)
            right = _make_ch(1.37)
            arr = np.stack([left, right], axis=1).astype(np.float32)
        else:
            arr = _make_ch(0.0).astype(np.float32)

    arr = _apply_edge_fades(arr, int(sr))

    _AMBIENT_CACHE[cache_key] = arr
    while len(_AMBIENT_CACHE) > _AMBIENT_CACHE_MAX:
        _AMBIENT_CACHE.popitem(last=False)
    return arr
