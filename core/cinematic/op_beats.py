"""Align opening keyframes to local attacks without retiming the soundtrack."""

import logging
import math

import numpy as np

from core.beat_analyzer import analyze_audio_rhythm
from lyrics_aligner import load_audio_pcm

from .op_shots import OP1, OP2

SR = 22050
HOP = 110  # about 5 ms
WINDOW = 1024
logger = logging.getLogger(__name__)


def _strength(flux):
    # Subtract the local noise floor independently for kick and mid/high attacks.
    baseline = np.convolve(flux, np.ones(41) / 41, mode="same")
    above = np.maximum(0, flux - 1.15 * baseline)
    scale = max(np.percentile(above, 99), above.max() * .22, 1e-6)
    return np.minimum(above / scale, 1.6)


def detect_attacks(samples, rhythm=None):
    """Return (seconds, weight) peaks. A predicted beat alone is not an onset."""
    if len(samples) < SR or np.max(np.abs(samples)) < 1e-4:
        return []
    rhythm = rhythm or analyze_audio_rhythm(samples, SR)
    beats = np.asarray(rhythm["beats"])
    frames = np.lib.stride_tricks.sliding_window_view(samples, WINDOW)[::HOP]
    window = np.hanning(WINDOW).astype(np.float32)
    # Batch the FFT to bound temporary memory on long instrumental introductions.
    bands = []
    for i in range(0, len(frames), 512):
        start = max(0, i - 1)
        spectrum = np.abs(np.fft.rfft(frames[start:i + 512] * window, axis=1))
        delta = np.maximum(0, np.diff(spectrum, axis=0))
        bands.append(np.stack((delta[:, 2:8].sum(1), delta[:, 8:280].sum(1))))
    low, high = np.concatenate(bands, axis=1)
    # Normalizing stationary noise alone would turn random fluctuations into hits.
    if (np.percentile(high, 99) < 1.6 * high.mean()
            and np.percentile(low, 99) < 4 * low.mean()):
        return []
    kick, attack = _strength(low), _strength(high)
    strength = .46 * kick + .76 * attack
    # Suppress sustained tones and random fluctuations without distinct hits.
    threshold = max(.075, np.median(strength) * 5)
    peaks = np.flatnonzero((strength > threshold)
                           & (strength >= np.roll(strength, 1))
                           & (strength > np.roll(strength, -1)))
    result = []
    for i in peaks:
        # Timestamp the centre of the two windows being differenced.
        sec = float((WINDOW / 2 + (i + .5) * HOP) / SR)
        score = float(strength[i])
        if len(beats) and np.min(abs(beats + WINDOW / 2 / SR - sec)) < .042:
            # The beat tracker corroborates even soft hits in a quiet passage.
            score += .40
        elif score < .30:
            continue
        if result and sec - result[-1][0] < .105:
            if score <= result[-1][1]:
                continue
            result.pop()
        result.append((sec, score))
    return result if len(result) >= 3 else []


def sync_clock(clock, fps, style, attacks, impacts):
    """Select ordered frame anchors jointly, then interpolate the camera between them."""
    if not attacks or len(clock) < 3:
        return clock, []
    shots = OP1 if style == "op1" else OP2
    keys = sorted({s.start for s in shots} | set(impacts))
    keys = [k for k in keys if clock[0] < k < clock[-1]]
    if not keys:
        return clock, []
    keys = [clock[0], *keys, clock[-1]]
    nominal = np.interp(keys, clock, np.arange(len(clock)))
    # Each cue may also keep its original timing. Lock the first and last frames.
    states = [(0, 0., [])]
    for j, key in enumerate(keys[1:], 1):
        gap = nominal[j] - nominal[j - 1]
        options = [(nominal[j], 0., None)]
        if j < len(keys) - 1:
            radius = min(.36, max(.11, .48 * max(gap, nominal[j + 1] - nominal[j]) / fps))
            for sec, strength in attacks:
                diff = abs(sec - nominal[j] / fps)
                if diff <= radius:
                    gain = .64 + strength - .88 * (diff / radius) ** 2
                    options.append((round(sec * fps), gain, sec))
        best = []
        for frame, gain, sec in options:
            choices = []
            for prev, score, path in states:
                rate = (frame - prev) / gap
                if .52 <= rate <= 1.75:
                    choices.append((score + gain - 1.35 * math.log(rate) ** 2, path))
            if choices:
                score, path = max(choices, key=lambda item: item[0])
                best.append((frame, score, path + [(key, frame, sec)]))
        states = best
    path = max(states, key=lambda item: item[1])[2]
    matches = [item for item in path if item[2] is not None]
    if not matches:
        return clock, []
    frames = [0] + [entry[1] for entry in path]
    return np.interp(np.arange(len(clock)), frames, keys), matches


def music_clock(clock, fps, style, impacts, audio, start, report, cancel):
    if not audio or len(clock) < 3 * fps:
        return clock
    if cancel and cancel.is_set():
        raise InterruptedError("使用者已取消前奏")
    report(0, "分析前奏鼓點與重音…")
    try:
        samples = load_audio_pcm(str(audio), SR, start=start, duration=len(clock) / fps)
        attacks = detect_attacks(samples)
    except InterruptedError:
        raise
    except (OSError, RuntimeError, ValueError):
        logger.warning("無法分析前奏鼓點，沿用原節奏", exc_info=True)
        attacks = []
    if cancel and cancel.is_set():
        raise InterruptedError("使用者已取消前奏")
    adjusted, matches = sync_clock(clock, fps, style, attacks, impacts)
    if matches:
        report(0, f"已依原曲卡拍，共 {len(matches)} 個運鏡與特效時間點")
    else:
        report(0, "前奏節拍不明顯，沿用原節奏")
    return adjusted
