# -*- coding: utf-8 -*-
"""
Dreamer Studio Pro — DAW 級音訊雙軌混音與時間軸音量曲線引擎。
支援：
1. 人聲 (vocals) / 背景伴奏 (instrumental) 獨立增益與靜音混音
2. 時間軸關鍵影格音量折線（Master / Vocals / Instrumental，-24 dB ~ +12 dB）
3. 即時預覽低延遲記憶體混音（22.05kHz mono）與正式匯出 48kHz 立體聲防爆音混音
"""

import os
import tempfile
import wave
from functools import lru_cache
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from core.ambient_sfx import (
    AMBIENT_GAIN_DB_DEFAULT,
    AMBIENT_GAIN_DB_MAX,
    AMBIENT_GAIN_DB_MIN,
    VALID_AMBIENT_PRESETS,
    generate_ambient_array,
)
from core.audio_io import load_audio_stereo_ffmpeg
from core.logging_utils import get_logger

logger = get_logger("audio_mixer")

VOLUME_DB_MIN = -24.0
VOLUME_DB_MAX = 12.0
BG_AUDIO_DB_MIN = -30.0
BG_AUDIO_DB_MAX = 6.0
VALID_CURVE_TRACKS = ("master", "vocals", "instrumental")
VIDEO_EXTS = {".mp4", ".mov", ".avi", ".mkv", ".webm", ".m4v"}


def default_audio_mix_config() -> Dict[str, Any]:
    return {
        "master_gain_db": 0.0,
        "vocal_gain_db": 0.0,
        "inst_gain_db": 0.0,
        "vocal_mute": False,
        "inst_mute": False,
        "ambient_preset": "none",
        "ambient_gain_db": AMBIENT_GAIN_DB_DEFAULT,
        "ambient_path": "",
        "bg_video_audio_enabled": False,
        "bg_video_audio_db": -12.0,
        "sfx": [],
        "curves": {
            "master": [],
            "vocals": [],
            "instrumental": [],
        },
    }


def normalize_volume_curve(
    points: Optional[Sequence[Sequence[float]]],
    duration: Optional[float] = None,
) -> List[List[float]]:
    """正規化並依時間排序音量關鍵影格：[[time_sec, db], ...]"""
    if not points:
        return []
    cleaned: List[Tuple[float, float]] = []
    for pt in points:
        if not isinstance(pt, (list, tuple)) or len(pt) < 2:
            continue
        try:
            t = max(0.0, float(pt[0]))
            if duration is not None and duration > 0.0:
                t = min(float(duration), t)
            db = max(VOLUME_DB_MIN, min(VOLUME_DB_MAX, float(pt[1])))
            cleaned.append((round(t, 3), round(db, 2)))
        except (TypeError, ValueError):
            continue
    cleaned.sort(key=lambda item: item[0])
    # 合併時間極接近（< 5ms）的真正重複點，保留後者（允許 20ms 級快速階躍過渡）
    deduped: List[List[float]] = []
    for t, db in cleaned:
        if deduped and abs(t - deduped[-1][0]) < 0.005:
            deduped[-1] = [t, db]
        else:
            deduped.append([t, db])
    return deduped


def normalize_audio_mix_config(cfg: Optional[Dict[str, Any]], duration: Optional[float] = None) -> Dict[str, Any]:
    base = default_audio_mix_config()
    if not isinstance(cfg, dict):
        return base

    def _clamp_db(val: Any) -> float:
        try:
            return round(max(VOLUME_DB_MIN, min(VOLUME_DB_MAX, float(val))), 2)
        except (TypeError, ValueError):
            return 0.0

    base["master_gain_db"] = _clamp_db(cfg.get("master_gain_db", 0.0))
    base["vocal_gain_db"] = _clamp_db(cfg.get("vocal_gain_db", 0.0))
    base["inst_gain_db"] = _clamp_db(cfg.get("inst_gain_db", 0.0))
    base["vocal_mute"] = bool(cfg.get("vocal_mute", False))
    base["inst_mute"] = bool(cfg.get("inst_mute", False))
    amb_preset = str(cfg.get("ambient_preset", "none") or "none").strip().lower()
    base["ambient_preset"] = amb_preset if amb_preset in VALID_AMBIENT_PRESETS else "none"
    try:
        amb_db = float(cfg.get("ambient_gain_db", AMBIENT_GAIN_DB_DEFAULT))
    except (TypeError, ValueError):
        amb_db = AMBIENT_GAIN_DB_DEFAULT
    base["ambient_gain_db"] = round(max(AMBIENT_GAIN_DB_MIN, min(AMBIENT_GAIN_DB_MAX, amb_db)), 1)
    base["ambient_path"] = str(cfg.get("ambient_path", "") or "").strip()
    base["bg_video_audio_enabled"] = bool(cfg.get("bg_video_audio_enabled", False))
    try:
        bg_db = float(cfg.get("bg_video_audio_db", -12.0))
    except (TypeError, ValueError):
        bg_db = -12.0
    base["bg_video_audio_db"] = round(max(BG_AUDIO_DB_MIN, min(BG_AUDIO_DB_MAX, bg_db)), 1)
    base["sfx"] = [dict(item) for item in cfg.get("sfx") or () if isinstance(item, dict) and item.get("path")]
    raw_curves = cfg.get("curves") if isinstance(cfg.get("curves"), dict) else {}
    for k in VALID_CURVE_TRACKS:
        base["curves"][k] = normalize_volume_curve(raw_curves.get(k), duration=duration)
    return base


def _curve_has_effect(points: Sequence[Sequence[float]]) -> bool:
    for pt in points or ():
        if len(pt) >= 2 and abs(float(pt[1])) >= 0.05:
            return True
    return False


def needs_stems(mix_cfg: Optional[Dict[str, Any]]) -> bool:
    """是否需要人聲／伴奏分軌（只要有動到人聲/伴奏音量、靜音或分軌曲線即為 True）。"""
    cfg = normalize_audio_mix_config(mix_cfg)
    if cfg["vocal_mute"] or cfg["inst_mute"]:
        return True
    if abs(cfg["vocal_gain_db"]) >= 0.05 or abs(cfg["inst_gain_db"]) >= 0.05:
        return True
    if _curve_has_effect(cfg["curves"]["vocals"]) or _curve_has_effect(cfg["curves"]["instrumental"]):
        return True
    return False


def has_active_ambient(mix_cfg: Optional[Dict[str, Any]]) -> bool:
    """是否啟用了有效的背景環境音（內建預設或存在的自訂環境音檔）。"""
    cfg = normalize_audio_mix_config(mix_cfg)
    preset = cfg["ambient_preset"]
    if preset == "none":
        return False
    if preset == "custom":
        return bool(cfg["ambient_path"] and os.path.isfile(cfg["ambient_path"]))
    return True


def active_sfx(mix_cfg: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """音效軌中實際會發聲的項目（檔案存在且長度大於 0）。"""
    return [item for item in (mix_cfg or {}).get("sfx") or ()
            if isinstance(item, dict) and os.path.isfile(str(item.get("path") or ""))
            and float(item.get("end_sec") or 0) > float(item.get("start_sec") or 0)]


@lru_cache(maxsize=12)
def _load_sfx(path: str, modified: int, sr: int) -> np.ndarray:
    return load_audio_stereo_ffmpeg(path, sr=sr)[0]


def add_sfx(mixed: np.ndarray, sr: int, items: Sequence[Dict[str, Any]]) -> np.ndarray:
    """把音效依歌曲時間疊加到混音上；每一段頭尾都有極短淡化，避免切斷時的爆音。"""
    for item in items:
        path = str(item["path"])
        try:
            sound = _load_sfx(path, os.stat(path).st_mtime_ns, int(sr))
        except Exception:
            logger.warning("音效無法讀取，已略過：%s", path, exc_info=True)
            continue
        first = int(round(max(0.0, float(item.get("clip_in") or 0)) * sr))
        length = float(item["end_sec"]) - float(item["start_sec"])
        sound = sound[first:first + int(round(length * sr))]
        at = int(round(float(item["start_sec"]) * sr))
        if at < 0:
            sound, at = sound[-at:], 0
        n = len(sound)
        if n == 0 or at >= len(mixed):
            continue
        gain = np.full(n, db_to_linear(max(-60.0, min(12.0, float(item.get("gain_db") or 0)))), np.float32)
        for key, edge in (("fade_in", slice(None)), ("fade_out", slice(None, None, -1))):
            fade = min(n, max(int(sr * 0.003), int(round(float(item.get(key) or 0) * sr))))
            gain[edge][:fade] *= np.linspace(0, 1, fade, endpoint=False, dtype=np.float32)
        n = min(n, len(mixed) - at)
        part = sound[:n] * gain[:n, None]
        mixed[at:at + n] += part if mixed.ndim == 2 else part.mean(axis=1)
    return mixed


def is_mix_active(mix_cfg: Optional[Dict[str, Any]]) -> bool:
    """混音器是否有任何非零調整（若為 False 則正式輸出可直接零損耗沿用原音檔）。"""
    cfg = normalize_audio_mix_config(mix_cfg)
    if needs_stems(cfg):
        return True
    if has_active_ambient(cfg):
        return True
    if active_sfx(cfg):
        return True
    if cfg["bg_video_audio_enabled"]:
        return True
    if abs(cfg["master_gain_db"]) >= 0.05:
        return True
    if _curve_has_effect(cfg["curves"]["master"]):
        return True
    return False


def db_to_linear(db: float) -> float:
    return float(10.0 ** (float(db) / 20.0))


def evaluate_volume_curve(
    points: Optional[Sequence[Sequence[float]]],
    n_samples: int,
    sr: int,
    base_gain_db: float = 0.0,
) -> np.ndarray:
    """
    將時間軸關鍵影格 [[t_sec, db], ...] 內插為長度 n_samples 的線性增益曲線 (float32)。
    在 dB 域線性內插，聽感平滑自然；端點外維持首尾節點增益。
    """
    n = max(0, int(n_samples))
    if n == 0:
        return np.zeros(0, dtype=np.float32)

    pts = normalize_volume_curve(points)
    if not pts:
        gain = db_to_linear(base_gain_db)
        return np.full(n, gain, dtype=np.float32)

    xs = np.array([p[0] for p in pts], dtype=np.float64)
    ys = np.array([p[1] for p in pts], dtype=np.float64) + float(base_gain_db)
    t_grid = np.arange(n, dtype=np.float64) / float(max(1, int(sr)))
    db_env = np.interp(t_grid, xs, ys)
    db_env = np.clip(db_env, -48.0, 24.0)
    return np.power(10.0, db_env / 20.0).astype(np.float32)


def soft_limit(audio: np.ndarray, threshold: float = 0.94, ceiling: float = 0.99) -> np.ndarray:
    """
    柔順防爆音軟限幅器（Soft Knee Limiter）：
    低於 threshold 的訊號 100% 無損通過，超過 threshold 平滑壓縮至 ceiling 以內，避免數位削波爆音。
    """
    if audio.size == 0:
        return audio
    out = audio.astype(np.float32, copy=True)
    peak = float(np.max(np.abs(out)))
    if peak <= threshold:
        return out
    headroom = max(1e-4, ceiling - threshold)
    mag = np.abs(out)
    over = mag > threshold
    excess = (mag[over] - threshold) / headroom
    compressed = threshold + headroom * np.tanh(excess)
    out[over] = np.sign(out[over]) * compressed
    return out


def _align_lengths(a: np.ndarray, b: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    n = min(len(a), len(b))
    return a[:n], b[:n]


def _tile_audio_to_length(audio: np.ndarray, target_len: int, fade_samples: int = 1024) -> np.ndarray:
    """將背景影片原音無縫循環或裁切至 target_len（循環接點套用短淡入淡出避免爆音）。"""
    n_src = len(audio)
    if n_src <= 0 or target_len <= 0:
        return np.zeros((target_len, audio.shape[1]) if audio.ndim == 2 else (target_len,), dtype=np.float32)
    src = audio.astype(np.float32, copy=True)
    if n_src >= target_len:
        return src[:target_len]
    # 循環邊界套用微小頭尾淡入淡出，確保無縫循環不出現咔嗒聲
    fade = min(fade_samples, n_src // 6)
    if fade > 8:
        ramp = np.linspace(0.0, 1.0, fade, dtype=np.float32)
        if src.ndim == 2:
            ramp = ramp[:, None]
        src[:fade] *= ramp
        src[-fade:] *= ramp[::-1]
    reps = (target_len + n_src - 1) // n_src
    tiled = np.tile(src, (reps, 1)) if src.ndim == 2 else np.tile(src, reps)
    return tiled[:target_len]


def is_video_file_path(path: Optional[str]) -> bool:
    if not path or not os.path.isfile(path):
        return False
    return os.path.splitext(path)[1].lower() in VIDEO_EXTS


def mix_audio_arrays(
    orig_audio: Optional[np.ndarray],
    sr: int,
    mix_cfg: Optional[Dict[str, Any]],
    vocals_audio: Optional[np.ndarray] = None,
    inst_audio: Optional[np.ndarray] = None,
    bg_video_audio: Optional[np.ndarray] = None,
) -> np.ndarray:
    """
    通用音訊混音核心（同時支援 1D mono 與 2D (N, 2) stereo float32 陣列）。
    """
    cfg = normalize_audio_mix_config(mix_cfg)
    use_stems = needs_stems(cfg) and (vocals_audio is not None) and (inst_audio is not None)

    if use_stems:
        v_arr, i_arr = _align_lengths(vocals_audio, inst_audio)
        n = len(v_arr)
        if n == 0:
            return np.zeros_like(v_arr, dtype=np.float32)
        if cfg["vocal_mute"]:
            v_part = np.zeros_like(v_arr, dtype=np.float32)
        else:
            v_env = evaluate_volume_curve(cfg["curves"]["vocals"], n, sr, base_gain_db=cfg["vocal_gain_db"])
            v_part = v_arr * (v_env[:, None] if v_arr.ndim == 2 else v_env)
        if cfg["inst_mute"]:
            i_part = np.zeros_like(i_arr, dtype=np.float32)
        else:
            i_env = evaluate_volume_curve(cfg["curves"]["instrumental"], n, sr, base_gain_db=cfg["inst_gain_db"])
            i_part = i_arr * (i_env[:, None] if i_arr.ndim == 2 else i_env)
        mixed = v_part + i_part
    else:
        if orig_audio is None or len(orig_audio) == 0:
            return np.zeros(0, dtype=np.float32)
        mixed = orig_audio.astype(np.float32, copy=True)

    n = len(mixed)
    if n == 0:
        return mixed
    if abs(cfg["master_gain_db"]) >= 0.05 or _curve_has_effect(cfg["curves"]["master"]):
        m_env = evaluate_volume_curve(cfg["curves"]["master"], n, sr, base_gain_db=cfg["master_gain_db"])
        mixed = mixed * (m_env[:, None] if mixed.ndim == 2 else m_env)

    if has_active_ambient(cfg):
        ch = 2 if (mixed.ndim == 2 and mixed.shape[1] == 2) else 1
        amb = generate_ambient_array(
            preset=cfg["ambient_preset"],
            n_samples=n,
            sr=sr,
            channels=ch,
            custom_path=cfg["ambient_path"],
        )
        if amb is not None and len(amb) == n:
            amb_gain = db_to_linear(cfg["ambient_gain_db"])
            mixed = mixed + amb * amb_gain

    if cfg["bg_video_audio_enabled"] and bg_video_audio is not None and len(bg_video_audio) > 0:
        bg_arr = bg_video_audio
        if mixed.ndim == 2 and bg_arr.ndim == 1:
            bg_arr = np.stack([bg_arr, bg_arr], axis=1)
        elif mixed.ndim == 1 and bg_arr.ndim == 2:
            bg_arr = bg_arr.mean(axis=1)
        bg_tiled = _tile_audio_to_length(bg_arr, n, fade_samples=max(64, int(sr * 0.04)))
        mixed = mixed + bg_tiled * db_to_linear(cfg["bg_video_audio_db"])

    sounds = active_sfx(cfg)
    if sounds:
        mixed = add_sfx(np.array(mixed, np.float32), sr, sounds)  # 自己的副本，不改動來源

    return soft_limit(mixed)


def write_wav_pcm16(audio: np.ndarray, sr: int, out_wav_path: str) -> str:
    """將 mono (N,) 或 stereo (N, 2) float32 [-1, 1] 寫成標準 16-bit PCM WAV。"""
    os.makedirs(os.path.dirname(os.path.abspath(out_wav_path)), exist_ok=True)
    arr = np.clip(audio, -1.0, 1.0)
    channels = 2 if (arr.ndim == 2 and arr.shape[1] == 2) else 1
    pcm16 = np.round(arr * 32767.0).astype("<i2")
    with wave.open(out_wav_path, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(int(sr))
        wf.writeframes(pcm16.tobytes())
    return out_wav_path


def mix_to_temp_wav(audio_path, mix_cfg, bg_video_path, report, cancel_event=None) -> Optional[str]:
    """依混音設定產生暫存 WAV；沒有任何調整時回傳 None。呼叫端負責刪除。report(百分比, 訊息)"""
    mix_cfg = normalize_audio_mix_config(mix_cfg)
    if not is_mix_active(mix_cfg):
        return None
    v_stem, i_stem = None, None
    if needs_stems(mix_cfg):
        from core.audio_io import separate_stems_demucs
        report(3.0, "正在以 Demucs 準備人聲／伴奏雙軌進行混音...")
        v_stem, i_stem = separate_stems_demucs(
            audio_path, cancel_event=cancel_event,
            progress=lambda pct: report(3.0, f"正在分離人聲與伴奏 {pct}%（同一首歌只需一次）"))
    report(6.0, "正在渲染 DAW 雙軌混音與時間軸音量曲線...")
    fd, out = tempfile.mkstemp(prefix="dreamer_mix_", suffix=".wav")
    os.close(fd)
    try:
        render_mixed_audio_wav(audio_path=audio_path, mix_cfg=mix_cfg, out_wav_path=out, vocals_path=v_stem,
                               inst_path=i_stem, bg_video_path=bg_video_path)
    except BaseException:
        os.remove(out)
        raise
    return out


def render_mixed_audio_wav(
    audio_path: str,
    mix_cfg: Optional[Dict[str, Any]],
    out_wav_path: str,
    vocals_path: Optional[str] = None,
    inst_path: Optional[str] = None,
    bg_video_path: Optional[str] = None,
    sr: int = 48000,
) -> str:
    """
    正式匯出用：以 48kHz 立體聲解碼、套用人聲／伴奏雙軌增益、背景影片原音與時間軸音量曲線，
    輸出高音質 16-bit PCM WAV 供 FFmpeg 無損封裝與響度標準化。
    """
    cfg = normalize_audio_mix_config(mix_cfg)
    bg_st: Optional[np.ndarray] = None
    if cfg["bg_video_audio_enabled"] and is_video_file_path(bg_video_path):
        try:
            bg_st, _ = load_audio_stereo_ffmpeg(bg_video_path, sr=sr)
            if bg_st is not None and len(bg_st) == 0:
                bg_st = None
        except Exception:
            bg_st = None

    want_stems = needs_stems(cfg) and bool(vocals_path and inst_path and os.path.isfile(vocals_path) and os.path.isfile(inst_path))
    if want_stems:
        v_st, _ = load_audio_stereo_ffmpeg(vocals_path, sr=sr)
        i_st, _ = load_audio_stereo_ffmpeg(inst_path, sr=sr)
        mixed = mix_audio_arrays(None, sr=sr, mix_cfg=cfg, vocals_audio=v_st, inst_audio=i_st, bg_video_audio=bg_st)
    else:
        orig_st, _ = load_audio_stereo_ffmpeg(audio_path, sr=sr)
        mixed = mix_audio_arrays(orig_st, sr=sr, mix_cfg=cfg, bg_video_audio=bg_st)
    return write_wav_pcm16(mixed, sr=sr, out_wav_path=out_wav_path)
