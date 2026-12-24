"""Turn the pages of the classic opening on the beat and land the name on the strongest one."""

import logging
import math

import numpy as np

from core.beat_analyzer import analyze_audio_rhythm
from lyrics_aligner import load_audio_pcm

from .op_beats import SR, WINDOW, detect_attacks
from .prelude import HIT, IN_PLACE, PAGES_END, TITLE_END, _stage_frames, image_limit, page_edges, timing

SHORTEST = .18  # Seconds a page needs to be seen at all.
logger = logging.getLogger(__name__)


def level(samples, a, b):
    part = samples[max(0, round(a * SR)):max(0, round(b * SR))]
    return float(np.sqrt(np.mean(part ** 2))) if len(part) else 0.


def punches(samples, moments):
    """How much louder it gets at each moment, 1 being a strong hit. Bright but thin sounds stay low."""
    rise = np.array([max(0., level(samples, sec - .01, sec + .09) - level(samples, sec - .08, sec - .02))
                     for sec in moments])
    return np.minimum(1, rise / max(1e-6, np.percentile(rise, 85))) if len(rise) else rise


def on_the_beat(samples, attacks, beats):
    """The counted beats, moved by a part of a beat where the drums are actually heavier there."""
    beats = np.asarray(beats, float)
    if len(beats) < 4:
        return beats
    step = np.append(np.diff(beats), np.median(np.diff(beats)))
    phases = [beats + step * part for part in (0, .25, .5, .75)]
    weight = punches(samples, np.concatenate(phases)).reshape(4, -1).mean(1)
    best = int(np.argmax(weight))
    if weight[best] > 1.25 * weight[0] + .05:
        beats = phases[best]
    heard = [i for i, beat in enumerate(beats) if min(abs(beat - sec) for sec, _ in attacks) < .05]
    if heard and heard[0]:  # Before the first hit the counting is a guess, so count back from it.
        first, period = heard[0], float(np.median(np.diff(beats)))
        early = beats[first] - period * np.arange(int(beats[first] / period), 0, -1)
        beats = np.concatenate((early, beats[first:]))
    return beats


def spots(samples, attacks, beats):
    """Moments at which a page may land: (seconds, weight). Heard hits first, then the counted beat."""
    heavy = punches(samples, [sec for sec, _ in attacks])
    found = []
    for (sec, weight), punch in zip(attacks, heavy):
        counted = len(beats) and np.min(np.abs(beats - sec)) < .05
        found.append((sec, .25 + .2 * min(weight, 1.4) + .4 * punch + (.45 if counted else 0)))
    period = float(np.median(np.diff(beats))) if len(beats) > 2 else 0
    if period:
        for part, weight in ((1, .5), (2, .25), (4, 0.)):
            if period / part < SHORTEST:
                break
            for a, b in zip(beats, beats[1:]):
                found += [(a + (b - a) * i / part, weight) for i in range(part) if part == 1 or i % 2]
    chosen = []
    for sec, weight in sorted(found, key=lambda spot: -spot[1]):
        if all(abs(sec - other) > .07 for other, _ in chosen):
            chosen.append((sec, weight))
    return sorted(chosen), period


def strongest(samples, attacks, low, high):
    """The hit with the most weight, counting how much fuller the music is after it."""
    loudest = max((level(samples, sec, sec + .3) for sec, _ in attacks), default=0) or 1.
    heavy = punches(samples, [sec for sec, _ in attacks])
    best = None
    for (sec, weight), punch in zip(attacks, heavy):
        if low <= sec <= high:
            before, after = level(samples, sec - .5, sec - .03), level(samples, sec, sec + .5)
            rise = math.log2((after + 1e-4) / (before + 1e-4))
            score = .5 * weight + punch + .6 * min(2., max(0., rise)) + .8 * level(samples, sec, sec + .3) / loudest
            if best is None or score > best[0] + .02:
                best = score, sec
    return best and best[1]


def land(nominal, end, places, fps):
    """Give every page turn its own spot, in order, keeping close to the original rhythm."""
    least = max(SHORTEST - .02, 3 / fps)
    states = [(0., 0., [])]  # When the last page turned, score, chosen spots.
    for j, wanted in enumerate(nominal):
        gap = wanted - (nominal[j - 1] if j else 0)
        left = (len(nominal) - j) * least  # Room for the pages that follow.
        options = [(sec, weight, True) for sec, weight in places if sec <= end - left]
        options.append((min(wanted, end - left), -.6, False))
        reached = []
        for sec, weight, on in options:
            best = None
            for before, score, path in states:
                if sec - before >= least - 1e-9:
                    total = (score + weight - .8 * math.log((sec - before) / gap) ** 2
                             - .12 * ((sec - wanted) / gap) ** 2)
                    if best is None or total > best[1]:
                        best = sec, total, path + [(sec, on)]
            if best:
                reached.append(best)
        if not reached:
            return None
        states = reached
    return max(states, key=lambda state: state[1])[2]


def plan(count, fps, images, samples):
    """(clock, number of pages, hits) for this music, or None when it has no clear beat."""
    rhythm = analyze_audio_rhythm(samples, SR) if len(samples) >= SR else {"beats": []}
    attacks = detect_attacks(samples, rhythm)
    if not attacks:
        return None
    clock = timing(count, fps)
    comic, pull, hold, fade = _stage_frames(count, fps)
    usual = comic + pull * (HIT - PAGES_END) / (IN_PLACE - PAGES_END)
    settle = max(1, round(pull * (IN_PLACE - HIT) / (IN_PLACE - PAGES_END)))
    latest = count - fade - settle - min(hold, round(1.6 * fps))  # The name stays readable.
    title = strongest(samples, attacks, .78 * usual / fps, max(usual, latest) / fps)
    if title is None:
        return None
    beats = on_the_beat(samples, attacks, [sec + WINDOW / 2 / SR for sec in rhythm["beats"]])
    places, period = spots(samples, attacks, beats)
    run = (usual - comic) / fps
    ends = [(weight - 1.5 * math.log((title - sec) / run) ** 2, sec) for sec, weight in places
            if .55 * run < title - sec < 1.6 * run]
    end = max(ends)[1] if ends else title - run
    # More pages than half or quarter beats can carry would only flicker.
    unit = period or .25
    while unit / 2 >= SHORTEST:
        unit /= 2
    pages = min(images, image_limit(count, fps), max(2, int(end / unit)))
    turns = page_edges(pages)[1:-1]
    landed = land([edge / PAGES_END * end for edge in turns], end, places, fps)
    if landed is None:
        return None
    frames = [0, *(round(sec * fps) for sec, _ in landed), round(end * fps)]
    keys = [clock[0], *turns, PAGES_END]
    at = round(title * fps)  # A touch past the hit, so that the motion blur does not reach back before it.
    frames += [at, at + settle, count - fade - 1, count - 1]
    keys += [HIT + .005, IN_PLACE, TITLE_END, clock[-1]]
    if any(b <= a for a, b in zip(frames, frames[1:])):
        return None
    hits = [sec for sec, on in landed if on] + ([end] if ends else []) + [title]
    return np.interp(np.arange(count), frames, keys), pages, hits


def beat_clock(count, fps, images, audio, start, report, cancel):
    """(clock, number of pages, whether it follows the music)."""
    plain = timing(count, fps), min(images, image_limit(count, fps)), False
    if not audio or count < 3 * fps:
        return plain
    if cancel and cancel.is_set():
        raise InterruptedError("使用者已取消前奏")
    report(0, "分析前奏鼓點與重音…")
    try:
        found = plan(count, fps, images, load_audio_pcm(str(audio), SR, start=start, duration=count / fps))
    except (OSError, RuntimeError, ValueError):
        logger.warning("無法分析前奏鼓點，沿用原節奏", exc_info=True)
        found = None
    if cancel and cancel.is_set():
        raise InterruptedError("使用者已取消前奏")
    if not found:
        report(0, "前奏節拍不明顯，沿用原節奏")
        return plain
    report(0, f"已依原曲卡拍，共 {len(found[2])} 個翻頁與歌名時間點")
    return found[0], found[1], True
