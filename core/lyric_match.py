"""Place pictures and videos on the lyric line their file name quotes. Nothing here changes the project."""

import os
import re
import unicodedata
from bisect import bisect_right
from collections import defaultdict
from difflib import SequenceMatcher

from core import clip_track as edits
from core.lyrics_ops import strip_climax_marker

SURE = 1.0
CLOSE = 0.75  # One wrong character in four; "我愛你" never becomes "我愛她".
TIE = 0.05
_COPY = re.compile(r"(?:\s*\(\d+\)|\s*-\s*(?:複製|复制|副本|copy))+$", re.I)
_NUMBER = re.compile(r"^\d+(?:\s*[_\-.、]\s*|\s+)")
_TIMES = re.compile(r"_(\d{1,2})$")


def natural(path):
    return [int(s) if s.isdecimal() else s.casefold() for s in re.split(r"(\d+)", os.path.basename(path))]


def _simplified(text):
    try:
        import lyrics_aligner as la

        if la._OPENCC_T2S is not None:
            return la._OPENCC_T2S.convert(text)
        return text.translate(la._T2S_TABLE)
    except Exception:  # noqa: BLE001 - matching still works within one script
        return text


def key(text):
    """Letters and digits only: a file name cannot hold every mark that a lyric can."""
    return "".join(c for c in unicodedata.normalize("NFKC", _simplified(text)).casefold() if c.isalnum())


def line_keys(text):
    """The whole line, and each language of a bilingual one."""
    text = strip_climax_marker(text)[0]
    parts = [text, *re.split(r"\s*\|\|\s*|\s+/\s+", text)]
    return [k for k in dict.fromkeys(map(key, parts)) if k]


def name_keys(path):
    """[(key, which time the line is sung or None)], the complete name first."""
    stem = os.path.splitext(os.path.basename(path))[0]
    found = {key(stem): None}
    stem = _COPY.sub("", stem)
    found.setdefault(key(stem), None)
    times = _TIMES.search(stem)
    nth = int(times[1]) or None if times else None
    if nth:
        stem = stem[: times.start()]
        found.setdefault(key(_COPY.sub("", stem)), nth)
    found.setdefault(key(_NUMBER.sub("", _COPY.sub("", stem))), nth)
    return [(k, n) for k, n in found.items() if k]


def _telling(text):
    return len(text) >= (8 if text.isascii() else 4)


def score(name, line):
    if name == line:
        return SURE
    short, long = sorted((name, line), key=len)
    if short in long:
        return 0.8 + 0.19 * len(short) / len(long) if _telling(short) else 0.0
    if 2 * len(short) / (len(short) + len(long)) < CLOSE:
        return 0.0
    ratio = SequenceMatcher(None, name, line, autojunk=False)
    if ratio.quick_ratio() < CLOSE:
        return 0.0
    found = ratio.ratio()
    return min(found, 0.99) if found >= CLOSE else 0.0


def _find(path, groups):
    """(score, keys of the lines it quotes, which time, reason if it cannot be placed)"""
    names = name_keys(path)
    for name, nth in names:
        same = [whole for whole, keys in groups.items() if name in keys]
        if same:
            return SURE, same, nth, ""
    rated = sorted(((max(score(n, k) for n, _ in names for k in keys), whole) for whole, keys in groups.items()),
                   key=lambda r: -r[0]) if names else []
    if not rated or rated[0][0] < CLOSE:
        return 0.0, [], None, "跟歌詞都不像"
    if len(rated) > 1 and rated[0][0] - rated[1][0] < TIE:
        return 0.0, [], None, "像好幾句歌詞，請自行指定"
    best, whole = rated[0]
    nth = next(n for n_key, n in names if max(score(n_key, k) for k in groups[whole]) == best)
    return best, [whole], nth, ""


def match(paths, lines):
    """lines: the lyric texts in song order. Returns ({line: (path, sure)}, [(path, reason)])."""
    groups, places = {}, defaultdict(list)
    for i, text in enumerate(lines):
        keys = line_keys(text)
        if keys:
            groups[keys[0]] = keys
            places[keys[0]].append(i)
    claims, reasons = defaultdict(list), {}
    paths = sorted(dict.fromkeys(paths), key=natural)
    for order, path in enumerate(paths):
        best, wholes, nth, reasons[path] = _find(path, groups)
        spots = sorted(i for whole in wholes for i in places[whole])
        if nth and spots:
            if nth > len(spots):
                reasons[path] = f"這句只出現 {len(spots)} 次"
            spots = spots[nth - 1 : nth]
        for i in spots:
            # The numbered file knows its place; after that the closer name wins.
            claims[i].append((best < SURE, not nth, -best, order, path))
    picks = {}
    for i, found in sorted(claims.items()):
        found.sort()
        first = found[0]
        rival = len(found) > 1 and found[1][:3] == first[:3]
        picks[i] = (first[-1], not first[0] and not rival)
    used = {path for path, _ in picks.values()}
    winner = {path: picks[i][0] for i, found in claims.items() for *_, path in found}
    return picks, [
        (p, reasons[p] or f"這句已用「{os.path.basename(winner[p])}」") for p in paths if p not in used
    ]


def _put(track, path, start, end, floor):
    """Lay one clip over the track. Leftovers shorter than a clip may be, join their neighbour."""
    shot = dict(path=path, start_sec=start, end_sec=end, hard_cut=True, auto_transition=True)
    track = edits.overwrite(track, shot)
    i = track.index(shot)
    if i and track[i - 1]["end_sec"] - track[i - 1]["start_sec"] < edits.MIN - 0.001:
        rest = track.pop(i - 1)
        i -= 1
        if i and rest["start_sec"] > floor and not track[i - 1].get("locked"):
            track[i - 1] = dict(track[i - 1], end_sec=start)  # The line keeps its exact start.
        else:
            shot["start_sec"] = rest["start_sec"]
    if i + 1 < len(track) and track[i + 1]["end_sec"] - track[i + 1]["start_sec"] < edits.MIN - 0.001:
        shot["end_sec"] = track.pop(i + 1)["end_sec"]
    return track


def arrange(track, lines, picks, background, duration, floor=0.0, ceiling=None, keep=False):
    """picks: {line: path}. A clip plays until the next placed line, or with keep until the next line.

    Returns (track, {line: why it was left out}). Locked shots stay as they are.
    """
    duration = round(duration, 2)
    floor, ceiling = round(floor, 2), round(min(ceiling or duration, duration), 2)
    if not track:
        track = [dict(path=background, fill=True, start_sec=0.0, end_sec=duration, hard_cut=True)]
        track = edits.isolate_range(track, floor, ceiling)
    locked = [(s["start_sec"], s["end_sec"]) for s in track if s.get("locked")]
    starts = sorted(round(line[0], 2) for line in lines)
    left_out, slots = {}, []
    for i in sorted(picks, key=lambda n: (lines[n][0], n)):
        start, sung = round(lines[i][0], 2), lines[i][1]
        if start >= ceiling or (start < floor and sung <= floor):
            left_out[i] = "主片範圍外"
            continue
        start = max(start, floor)
        if any(a <= start < b for a, b in locked):
            left_out[i] = "片段已鎖定"
            continue
        slots.append((i, start))
    placed, end_of = [], ceiling
    for i, start in reversed(slots):
        end = end_of
        if keep:
            later = bisect_right(starts, start)
            end = min(end, starts[later] if later < len(starts) else ceiling)
        end = min([end, *(a for a, _ in locked if a > start)])
        if round(end - start, 2) < edits.MIN:
            left_out[i] = "時間太短"
            continue
        placed.append((i, start, end))
        end_of = start
    result = [dict(s) for s in track]
    for i, start, end in reversed(placed):
        result = _put(result, picks[i], start, end, floor)
    edits.check(result, duration)
    return result, left_out
