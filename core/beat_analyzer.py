# -*- coding: utf-8 -*-
"""
Dreamer Studio Pro — 純 NumPy 高速節拍、鼓點與副歌段落偵測引擎（零 librosa/numba 相依衝突）。

演算法核心：
1. 漢寧窗 STFT 計算正值對數頻譜通量（Spectral Flux Onset Envelope）
2. 感知先驗自相關估算歌曲 BPM（65–175 BPM）與動態規劃（Ellis 2007）鎖定精準重拍時間點
3. 滑動 RMS 能量曲線偵測副歌／高能量段落（Chorus Sections）與自然視覺切點
4. 提供多圖故事板排程（Storyboard Schedule）與平滑 Crossfade 混合查詢
"""

import bisect
import math
from typing import Dict, List, Optional, Tuple

import numpy as np


def analyze_audio_rhythm(y_mono: np.ndarray, sr: int = 22050, duration: Optional[float] = None) -> Dict:
    """
    對整首單聲道音訊執行高速節拍與副歌段落分析（3 分鐘歌曲約 0.25–0.45 秒）。
    回傳純 Python / list 友善結構（可直接跨 multiprocessing pickle 傳遞）。
    """
    if y_mono is None or len(y_mono) < 2048:
        dur = float(duration or 0.0)
        return {
            "bpm": 120.0,
            "beats": [],
            "chorus_ranges": [],
            "section_cuts": [],
            "onset_fps": 43.0664,
            "onset_env": [],
            "duration": dur,
        }

    y = np.nan_to_num(np.asarray(y_mono, dtype=np.float32), nan=0.0, posinf=0.0, neginf=0.0)
    dur = float(duration) if (duration is not None and duration > 0) else (len(y) / float(sr))

    # 全靜音或近靜音保護：避免對全 0 頻譜做自相關誤報 175 BPM 或將整段靜音標成副歌
    if float(np.max(np.abs(y))) < 1e-4:
        return {
            "bpm": 120.0,
            "beats": [],
            "chorus_ranges": [],
            "section_cuts": [],
            "onset_fps": float(sr) / 512.0,
            "onset_env": [],
            "duration": dur,
        }

    n_fft = 1024
    hop = 512
    env_fps = float(sr) / float(hop)
    n_frames = max(1, (len(y) - n_fft) // hop + 1)

    # 向量化分幀 + Hann 窗 STFT
    strides = (y.strides[0] * hop, y.strides[0])
    frames = np.lib.stride_tricks.as_strided(y, shape=(n_frames, n_fft), strides=strides)
    window = np.hanning(n_fft).astype(np.float32)
    spec = np.abs(np.fft.rfft(frames * window, axis=1))

    # 1. 對數頻譜通量（專注 30Hz–6000Hz 人耳鼓點與和聲敏感頻帶）
    freqs = np.fft.rfftfreq(n_fft, d=1.0 / sr)
    band_mask = (freqs >= 30.0) & (freqs <= 6000.0)
    log_spec = np.log1p(12.0 * spec[:, band_mask])
    diff = np.diff(log_spec, axis=0, prepend=log_spec[:1])
    flux = np.maximum(0.0, diff).mean(axis=1)

    # 局部平均基線扣除（凸顯瞬態鼓點）
    k_loc = max(5, int(round(0.35 * env_fps)))
    kernel_loc = np.ones(k_loc, dtype=np.float32) / float(k_loc)
    local_mean = np.convolve(flux, kernel_loc, mode="same")
    onset = np.maximum(0.0, flux - local_mean * 1.05)
    p99 = float(np.percentile(onset, 99)) if len(onset) > 10 else float(np.max(onset) or 1.0)
    onset_norm = np.clip(onset / max(p99, 1e-6), 0.0, 1.0).astype(np.float32)

    # 2. 自相關 BPM 估算（65–175 BPM，含 118 BPM 高斯感知先驗）
    min_lag = max(4, int(round(env_fps * 60.0 / 175.0)))
    max_lag = min(max(min_lag + 2, n_frames // 3), int(round(env_fps * 60.0 / 65.0)))
    bpm = 120.0
    if max_lag > min_lag + 2 and n_frames > max_lag * 2:
        centered = onset_norm - float(np.mean(onset_norm))
        fft_len = 1 << (n_frames * 2 - 1).bit_length()
        ac = np.fft.irfft(np.abs(np.fft.rfft(centered, n=fft_len)) ** 2, n=fft_len)[: max_lag + 1]
        lags = np.arange(min_lag, max_lag + 1, dtype=np.float32)
        cand_bpms = 60.0 * env_fps / lags
        prior = np.exp(-0.5 * ((np.log2(cand_bpms / 118.0)) / 0.45) ** 2)
        scores = np.maximum(0.0, ac[min_lag : max_lag + 1]) * prior
        if float(np.max(scores)) > 1e-6:
            best_idx = int(np.argmax(scores))
            best_lag = float(lags[best_idx])
            bpm = round(float(60.0 * env_fps / best_lag), 1)
        else:
            best_lag = env_fps * 0.5
    else:
        best_lag = env_fps * 0.5

    # 3. 動態規劃節拍追蹤（鎖定真實鼓點峰值）
    period = max(4.0, best_lag)
    win_lo = max(2, int(round(period * 0.5)))
    win_hi = max(win_lo + 2, int(round(period * 1.8)))
    cum_score = np.zeros(n_frames, dtype=np.float32)
    backlink = np.full(n_frames, -1, dtype=np.int32)
    tightness = 18.0

    # 先對 onset 稍作平滑使節拍峰值更穩
    sm_k = np.array([0.2, 0.6, 0.2], dtype=np.float32)
    onset_sm = np.convolve(onset_norm, sm_k, mode="same")

    for i in range(n_frames):
        lo = max(0, i - win_hi)
        hi = i - win_lo
        if hi < lo:
            cum_score[i] = onset_sm[i]
            continue
        prev_idx = np.arange(lo, hi + 1)
        dt = (i - prev_idx).astype(np.float32)
        penalty = -tightness * (np.log(dt / period) ** 2)
        cand = cum_score[prev_idx] + penalty
        best_rel = int(np.argmax(cand))
        cum_score[i] = onset_sm[i] + float(cand[best_rel])
        backlink[i] = int(prev_idx[best_rel])

    beats_frames: List[int] = []
    if n_frames > 10:
        tail_start = max(0, n_frames - int(round(period * 1.5)))
        cur = tail_start + int(np.argmax(cum_score[tail_start:]))
        while cur >= 0:
            beats_frames.append(cur)
            cur = int(backlink[cur])
        beats_frames.reverse()
    beats = [round(f / env_fps, 3) for f in beats_frames]

    # 4. 滑動 RMS 能量偵測副歌（Chorus）高能量段落與自然段落切點
    rms = np.sqrt(np.mean(frames ** 2, axis=1) + 1e-10)
    win_sec = 3.5
    k_rms = max(9, int(round(win_sec * env_fps)))
    rms_smooth = np.convolve(rms, np.ones(k_rms, dtype=np.float32) / float(k_rms), mode="same")

    chorus_ranges: List[Tuple[float, float]] = []
    if dur >= 12.0 and len(rms_smooth) > k_rms:
        thresh = float(np.percentile(rms_smooth, 63))
        is_high = rms_smooth >= thresh
        raw_segs: List[Tuple[float, float]] = []
        st = None
        for idx, flag in enumerate(is_high):
            if flag and st is None:
                st = idx
            elif (not flag) and st is not None:
                raw_segs.append((st / env_fps, idx / env_fps))
                st = None
        if st is not None:
            raw_segs.append((st / env_fps, dur))

        # 合併間隙 < 2.8 秒的相鄰高能量段，過濾短於 5.5 秒的雜訊峰值
        merged: List[Tuple[float, float]] = []
        for s0, e0 in raw_segs:
            if merged and s0 - merged[-1][1] <= 2.8:
                merged[-1] = (merged[-1][0], e0)
            else:
                merged.append((s0, e0))
        for s0, e0 in merged:
            if e0 - s0 >= 5.5:
                chorus_ranges.append((round(s0, 2), round(e0, 2)))

    # 5. 建立視覺自然切點（優先副歌起點／副歌結束點，並吸附到最近重拍）
    def _snap_to_beat(t_val: float) -> float:
        if not beats:
            return round(t_val, 2)
        pos = bisect.bisect_left(beats, t_val)
        cands = []
        if pos < len(beats):
            cands.append(beats[pos])
        if pos > 0:
            cands.append(beats[pos - 1])
        best = min(cands, key=lambda b: abs(b - t_val))
        return round(best, 2) if abs(best - t_val) <= 0.65 else round(t_val, 2)

    cuts_set = set()
    for cs, ce in chorus_ranges:
        if 4.0 < cs < dur - 4.0:
            cuts_set.add(_snap_to_beat(cs))
        if 4.0 < ce < dur - 4.0:
            cuts_set.add(_snap_to_beat(ce))

    # 去除過近切點（間隔至少 6 秒）
    section_cuts: List[float] = []
    for ct in sorted(cuts_set):
        if not section_cuts or ct - section_cuts[-1] >= 6.0:
            section_cuts.append(ct)

    # 降採樣 onset_env 至 ~22Hz 節省跨處理序記憶體
    ds = 2
    onset_ds = onset_norm[::ds].tolist()
    return {
        "bpm": bpm,
        "beats": beats,
        "chorus_ranges": chorus_ranges,
        "section_cuts": section_cuts,
        "onset_fps": env_fps / float(ds),
        "onset_env": onset_ds,
        "duration": round(dur, 2),
    }


def sample_rhythm_at(rhythm_data: Optional[Dict], t: float) -> Tuple[float, bool]:
    """
    在時間點 t（秒）快速查詢：(beat_pulse 0..1, is_chorus bool)。
    beat_pulse 會在每個重拍／強鼓點瞬間拉高至 1.0 並於 0.20 秒內自然衰減，供畫面閃光與震動使用。
    """
    if not rhythm_data:
        return 0.0, False

    t = max(0.0, float(t))
    beat_pulse = 0.0
    beats = rhythm_data.get("beats") or []
    if beats:
        pos = bisect.bisect_right(beats, t) - 1
        if pos >= 0:
            dt = t - float(beats[pos])
            if 0.0 <= dt <= 0.24:
                beat_pulse = max(beat_pulse, math.exp(-dt * 11.5))

    onset_env = rhythm_data.get("onset_env") or []
    onset_fps = float(rhythm_data.get("onset_fps") or 0.0)
    if onset_env and onset_fps > 0:
        idx = int(t * onset_fps)
        if 0 <= idx < len(onset_env):
            beat_pulse = max(beat_pulse, float(onset_env[idx]) * 0.85)

    is_chorus = False
    for cs, ce in rhythm_data.get("chorus_ranges") or []:
        if cs <= t <= ce:
            is_chorus = True
            break

    return min(1.0, max(0.0, beat_pulse)), is_chorus


def plan_storyboard_schedule(
    num_images: int,
    duration: float,
    rhythm_data: Optional[Dict] = None,
    manual_starts: Optional[List[Optional[float]]] = None,
) -> List[Tuple[float, float, int]]:
    """
    為多段分鏡素材（2~N 張圖片或短片）規劃時間表 [(start_t, end_t, item_index), ...]。
    - 若使用者在 manual_starts 中有指定時間點（例如 [0.0, 45.0, 90.0]），完全尊重手動分鏡切點；
    - 否則自動優先把換景點對齊副歌／段落邊界，並吸附到最近重拍。
    """
    n = int(num_images)
    dur = max(1.0, float(duration))
    if n <= 1:
        return [(0.0, dur, 0)]

    # 若使用者指定了任何手動切點，依指定順序建立精準分鏡表（未填的時間自動線性內插）
    if manual_starts and any(s is not None for s in manual_starts[:n]):
        starts: List[Optional[float]] = list(manual_starts[:n])
        while len(starts) < n:
            starts.append(None)
        if starts[0] is None:
            starts[0] = 0.0
        # 對未填寫的中間／尾段時間做安全均分內插
        resolved: List[float] = [0.0] * n
        known = [(i, max(0.0, min(dur - 0.5, float(s)))) for i, s in enumerate(starts) if s is not None]
        if known[0][0] != 0:
            known.insert(0, (0, 0.0))
        known.append((n, dur))
        for k_i in range(len(known) - 1):
            i0, t0 = known[k_i]
            i1, t1 = known[k_i + 1]
            span = max(1, i1 - i0)
            for j in range(i0, i1):
                if j < n:
                    frac = (j - i0) / float(span)
                    resolved[j] = round(t0 + (t1 - t0) * frac, 2)
        # 確保單調遞增且每段至少 0.5 秒
        pairs = sorted([(resolved[i], i) for i in range(n)], key=lambda x: (x[0], x[1]))
        schedule_m: List[Tuple[float, float, int]] = []
        for idx_p, (s_t, item_idx) in enumerate(pairs):
            e_t = pairs[idx_p + 1][0] if idx_p + 1 < len(pairs) else dur
            if idx_p == 0:
                s_t = 0.0
            if e_t > s_t + 0.25:
                schedule_m.append((round(s_t, 2), round(e_t, 2), item_idx))
        if schedule_m:
            return schedule_m

    # 期望段落數：至少等於素材數；長歌每 18~28 秒換一鏡輪播更有節奏感
    target_segs = max(n, min(12, max(n, int(round(dur / 24.0)))))
    target_cuts = max(1, target_segs - 1)

    beats = (rhythm_data or {}).get("beats") or []
    raw_cuts = list((rhythm_data or {}).get("section_cuts") or [])
    cuts = [c for c in raw_cuts if 3.5 < c < dur - 3.5]

    def _snap_beat(t_val: float) -> float:
        if not beats:
            return round(t_val, 2)
        pos = bisect.bisect_left(beats, t_val)
        cands = []
        if pos < len(beats):
            cands.append(beats[pos])
        if pos > 0:
            cands.append(beats[pos - 1])
        best = min(cands, key=lambda b: abs(b - t_val))
        return round(best, 2) if abs(best - t_val) <= 0.8 else round(t_val, 2)

    # 若段落切點不夠，把最長的區間對半切並吸附到最近重拍
    while len(cuts) < target_cuts:
        bounds = [0.0] + sorted(cuts) + [dur]
        gaps = [(bounds[i + 1] - bounds[i], bounds[i], bounds[i + 1]) for i in range(len(bounds) - 1)]
        max_gap, g_s, g_e = max(gaps, key=lambda x: x[0])
        if max_gap < 5.0:
            break
        mid = _snap_beat((g_s + g_e) * 0.5)
        if g_s + 2.0 < mid < g_e - 2.0 and all(abs(mid - c) >= 2.0 for c in cuts):
            cuts.append(mid)
        else:
            cuts.append(round((g_s + g_e) * 0.5, 2))

    # 若切點過多，保留最接近理想均分位置的 target_cuts 個切點，確保各鏡長度均衡
    cuts = sorted(cuts)
    if len(cuts) > target_cuts:
        ideals = [dur * (k + 1) / float(target_cuts + 1) for k in range(target_cuts)]
        picked: List[float] = []
        pool = list(cuts)
        for target_t in ideals:
            if not pool:
                break
            best_c = min(pool, key=lambda c: abs(c - target_t))
            picked.append(best_c)
            pool.remove(best_c)
        cuts = sorted(picked)
    bounds = [0.0] + cuts + [dur]
    schedule: List[Tuple[float, float, int]] = []
    for seg_i in range(len(bounds) - 1):
        schedule.append((round(bounds[seg_i], 2), round(bounds[seg_i + 1], 2), seg_i % n))
    return schedule


def sample_storyboard_blend_ex(
    schedule: List[Tuple[float, float, int]],
    t: float,
    crossfade_sec: float = 0.95,
    shots=None,
) -> Tuple[int, float, Optional[int], float, float]:
    """
    擴充版分鏡查詢：額外回傳每一鏡的「有效起播時間」（從淡入淡出開始的那一刻起算），
    確保分鏡裡的影片片段從 0.0s 順暢淡入並無縫銜接跨過切換點，絕不發生切點回跳！
    回傳 (img_idx_a, start_a, img_idx_b_or_None, start_b, blend_alpha_0_to_1)。
    """
    def shot(index):
        return shots[index] if shots and index < len(shots) and isinstance(shots[index], dict) else {}

    def phase(index):
        return float(shot(index).get("phase") or 0)

    if not schedule:
        return 0, 0.0, None, 0.0, 0.0
    if len(schedule) == 1:
        return schedule[0][2], float(schedule[0][0]) - phase(schedule[0][2]), None, 0.0, 0.0

    def _seg_origin(seg_i: int) -> float:
        s_cur, _, idx_cur = schedule[seg_i]
        if seg_i <= 0 or shot(idx_cur).get("hard_cut"):
            return float(s_cur)
        prev_s, prev_e, prev_idx = schedule[seg_i - 1]
        prev_dur = max(0.5, prev_e - prev_s)
        cf_in = min(float(crossfade_sec), prev_dur * 0.35)
        if cf_in > 0.05 and idx_cur != prev_idx:
            return max(0.0, float(prev_e - cf_in))
        return float(s_cur)

    t = max(0.0, float(t))
    for i, (s_t, e_t, idx_a) in enumerate(schedule):
        if t < e_t or i == len(schedule) - 1:
            origin_a = _seg_origin(i) - phase(idx_a)
            if i + 1 < len(schedule):
                _, _, idx_b = schedule[i + 1]
                seg_dur = max(0.5, e_t - s_t)
                cf = min(float(crossfade_sec), seg_dur * 0.35)
                if cf > 0.05 and idx_b != idx_a and t >= e_t - cf and not shot(idx_b).get("hard_cut"):
                    ratio = max(0.0, min(1.0, (t - (e_t - cf)) / cf))
                    alpha = ratio * ratio * (3.0 - 2.0 * ratio)
                    # 轉場期間與跨過切換點後使用同一個起算點 (e_t - cf)，零回跳！
                    return idx_a, origin_a, idx_b, max(0.0, float(e_t - cf)) - phase(idx_b), alpha
            return idx_a, origin_a, None, 0.0, 0.0
    return schedule[-1][2], _seg_origin(len(schedule) - 1), None, 0.0, 0.0


def sample_storyboard_blend(
    schedule: List[Tuple[float, float, int]],
    t: float,
    crossfade_sec: float = 1.15,
) -> Tuple[int, Optional[int], float]:
    """
    查詢時間點 t 應顯示的主圖索引與轉場淡化資訊（向後相容舊介面）：
    回傳 (img_idx_a, img_idx_b_or_None, blend_alpha_0_to_1)。
    """
    idx_a, _, idx_b, _, alpha = sample_storyboard_blend_ex(schedule, t, crossfade_sec=crossfade_sec)
    return idx_a, idx_b, alpha


def _snap_time_to_beat(t_val: float, beats: List[float], tolerance: float = 0.85) -> float:
    if not beats:
        return float(t_val)
    pos = bisect.bisect_left(beats, t_val)
    cands = []
    if pos < len(beats):
        cands.append(float(beats[pos]))
    if pos > 0:
        cands.append(float(beats[pos - 1]))
    best = min(cands, key=lambda b: abs(b - t_val))
    return best if abs(best - t_val) <= tolerance else float(t_val)


def suggest_short_chorus_range(
    rhythm_data: Optional[Dict],
    duration: float,
    min_dur: float = 30.0,
    max_dur: float = 45.0,
) -> Tuple[float, float]:
    """
    依據副歌與節拍偵測結果，自動挑選出最抓耳的 9:16 短片區間：
      - 預設由「第一段副歌前 1 秒」起算並吸附到最近重拍
      - 長度落在 30～45 秒（優先完整包覆第一段副歌），終點亦吸附到重拍
    """
    dur = float(duration or 0.0)
    if dur <= 1.0:
        return 0.0, round(max(0.0, dur), 1)
    if dur <= min_dur + 0.5:
        return 0.0, round(dur, 1)

    beats = [float(b) for b in ((rhythm_data or {}).get("beats") or [])]
    choruses = list((rhythm_data or {}).get("chorus_ranges") or [])

    if choruses:
        # 優先挑第一段長度 >= 6 秒的實質副歌
        chosen = next(((float(cs), float(ce)) for cs, ce in choruses if float(ce) - float(cs) >= 6.0), (float(choruses[0][0]), float(choruses[0][1])))
        c_start, c_end = chosen
        raw_s = max(0.0, c_start - 1.0)
        s_t = _snap_time_to_beat(raw_s, beats, tolerance=0.85)
        s_t = max(0.0, min(s_t, max(0.0, dur - min_dur)))

        chorus_span = (c_end + 0.5) - s_t
        if min_dur <= chorus_span <= max_dur:
            target_len = chorus_span
        elif chorus_span < min_dur:
            target_len = min(max_dur, max(min_dur, 35.0))
        else:
            target_len = min(max_dur, 42.0)

        raw_e = min(dur, s_t + target_len)
        e_t = _snap_time_to_beat(raw_e, beats, tolerance=0.85)
        e_t = min(dur, max(s_t + min_dur, min(s_t + max_dur, e_t)))
        if e_t - s_t < min_dur and dur >= min_dur:
            s_t = max(0.0, _snap_time_to_beat(max(0.0, e_t - min_dur), beats, tolerance=0.85))
    else:
        raw_s = min(dur * 0.25, max(0.0, dur - 35.0))
        s_t = max(0.0, _snap_time_to_beat(raw_s, beats, tolerance=0.85))
        raw_e = min(dur, s_t + 35.0)
        e_t = min(dur, max(s_t + min_dur, _snap_time_to_beat(raw_e, beats, tolerance=0.85)))

    s_t = round(max(0.0, min(s_t, dur - 1.0)), 1)
    e_t = round(max(s_t + 1.0, min(dur, e_t)), 1)
    return s_t, e_t


def suggest_preview_10s_range(
    rhythm_data: Optional[Dict],
    duration: float,
    clip_start: float = 0.0,
    clip_end: Optional[float] = None,
    preview_len: float = 10.0,
) -> Tuple[float, float]:
    """
    在指定時間範圍內，自動挑選最具代表性的 10 秒副歌精華試看區間（對齊重拍）。
    """
    dur = float(duration or 0.0)
    lo = max(0.0, float(clip_start))
    hi = dur if clip_end is None else min(dur, float(clip_end))
    if hi <= lo + 0.5:
        return round(lo, 2), round(max(lo + 1.0, dur), 2)
    span = hi - lo
    if span <= preview_len + 0.3:
        return round(lo, 2), round(hi, 2)

    beats = [float(b) for b in ((rhythm_data or {}).get("beats") or [])]
    choruses = list((rhythm_data or {}).get("chorus_ranges") or [])

    target_s = None
    for cs, ce in choruses:
        ov_s = max(lo, float(cs))
        ov_e = min(hi, float(ce))
        if ov_e - ov_s >= 3.0:
            target_s = max(lo, ov_s - 0.5)
            break

    if target_s is None:
        target_s = lo + min(span * 0.28, max(0.0, span - preview_len))

    s_t = _snap_time_to_beat(target_s, beats, tolerance=0.75)
    s_t = max(lo, min(s_t, hi - preview_len))
    e_t = min(hi, s_t + preview_len)
    return round(s_t, 2), round(e_t, 2)


def suggest_multi_short_ranges(
    rhythm_data: Optional[Dict],
    duration: float,
    count: int = 3,
    min_dur: float = 28.0,
    max_dur: float = 42.0,
) -> List[Tuple[float, float, str]]:
    """
    從單首歌曲自動挑選多段（預設 2~3 段）不重疊的 9:16 精華短片區間：
      - 優先使用偵測到的各段副歌／高潮並吸附重拍
      - 若副歌段數不足，補上歌曲中後段均勻分佈的精華區間
    回傳：[(start_sec, end_sec, label), ...]
    """
    dur = float(duration or 0.0)
    if dur <= 1.0:
        return []
    if dur <= min_dur + 10.0:
        s0, e0 = suggest_short_chorus_range(rhythm_data, dur, min_dur=min_dur, max_dur=max_dur)
        return [(s0, e0, "副歌1")]

    target_cnt = max(1, min(int(count), max(1, int(dur // (min_dur + 4.0)))))
    beats = [float(b) for b in ((rhythm_data or {}).get("beats") or [])]
    choruses = list((rhythm_data or {}).get("chorus_ranges") or [])
    seg_len = min(max_dur, max(min_dur, 34.0))

    picked: List[Tuple[float, float]] = []

    def _overlaps(s: float, e: float) -> bool:
        for ps, pe in picked:
            if min(e, pe) - max(s, ps) > 4.0:
                return True
        return False

    # 1. 先從所有偵測到的副歌挑起
    for cs, ce in choruses:
        if len(picked) >= target_cnt:
            break
        s0 = max(0.0, _snap_time_to_beat(max(0.0, float(cs) - 1.0), beats, tolerance=0.85))
        raw_e = min(dur, max(s0 + min_dur, min(s0 + max_dur, float(ce) + 1.5)))
        e0 = min(dur, max(s0 + min_dur, _snap_time_to_beat(raw_e, beats, tolerance=0.85)))
        if e0 - s0 < min_dur and dur >= min_dur:
            s0 = max(0.0, e0 - min_dur)
        if e0 - s0 >= 10.0 and not _overlaps(s0, e0):
            picked.append((round(s0, 1), round(e0, 1)))

    # 2. 不足時從剩餘最大空檔中自動補齊不重疊精華段（對齊重拍）
    while len(picked) < target_cnt:
        picked.sort(key=lambda x: x[0])
        gaps: List[Tuple[float, float]] = []
        cursor = 0.0
        for ps, pe in picked:
            if ps - cursor >= min_dur:
                gaps.append((cursor, ps))
            cursor = max(cursor, pe)
        if dur - cursor >= min_dur:
            gaps.append((cursor, dur))
        if not gaps:
            break
        gs, ge = max(gaps, key=lambda g: g[1] - g[0])
        use_len = min(seg_len, ge - gs)
        raw_s = gs + max(0.0, (ge - gs - use_len) * 0.35)
        s0 = max(gs, _snap_time_to_beat(raw_s, beats, tolerance=0.85))
        if s0 + use_len > ge:
            s0 = max(gs, ge - use_len)
        e0 = min(ge, s0 + use_len)
        if e0 - s0 < 10.0:
            break
        picked.append((round(s0, 1), round(e0, 1)))

    picked.sort(key=lambda x: x[0])
    labels = ["副歌1", "高潮2", "尾段3", "精華4", "精華5"]
    return [(s, e, labels[i] if i < len(labels) else f"精華{i + 1}") for i, (s, e) in enumerate(picked)]
