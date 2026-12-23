"""Produce editable shot lists without changing the current project until Apply."""

from bisect import bisect_left, bisect_right
from math import ceil, floor
from random import Random
from uuid import uuid4

from core.clip_track import MIN, check, tail


def pattern(track, selected):
    if not selected:
        raise ValueError("請先在影像軌選取一個或多個片段")
    parts = []
    t = 0.0
    for i in sorted(selected):
        s = track[i]
        end = round(t + s["end_sec"] - s["start_sec"], 2)
        part = dict(s, start_sec=t, end_sec=end)
        for key in ("locked", "group", "fill"):
            part.pop(key, None)
        parts.append(part)
        t = end
    check(parts, t)
    return parts


def repeat(track, parts, start, end, duration, background, count=None):
    if not parts:
        raise ValueError("沒有可重複的片段")
    if count is not None:
        if count < 1:
            raise ValueError("至少重複一次")
        end = round(start + count * parts[-1]["end_sec"], 2)
    if not 0 <= start < end <= round(duration, 2) or end - start < MIN:
        raise ValueError("請檢查範圍或次數，放置後不可超出歌曲")
    check(parts, parts[-1]["end_sec"])
    old = track or [
        dict(path=background, fill=True, start_sec=0.0, end_sec=round(duration, 2))
    ]
    result = []
    for i, shot in enumerate(old):
        a, b = shot["start_sec"], shot["end_sec"]
        if b <= start or a >= end:
            result.append(shot)
        elif shot.get("locked"):
            raise ValueError("範圍內有鎖定片段，請改選區間")
        else:
            if a < start:
                result.append(dict(shot, end_sec=start))
            if end < b:
                result.append(tail(old, i, end))
    t = start
    while t < end:
        token = uuid4().hex if len(parts) > 1 else ""
        for part in parts:
            stop = min(end, round(t + part["end_sec"] - part["start_sec"], 2))
            if end - stop < MIN:
                stop = end
            result.append(dict(part, start_sec=t, end_sec=stop, group=token))
            t = stop
            if t >= end:
                break
    result.sort(key=lambda s: s["start_sec"])
    check(result, duration)
    return result


def cuts(a, b, minimum, maximum, goal, targets, beats, follow=False):
    # Use integer centiseconds to keep the final shot inside both length bounds.
    a, b, lo, hi, want = [round(v * 100) for v in (a, b, minimum, maximum, goal)]
    if b - a < lo or ceil((b - a) / hi) > floor((b - a) / lo):
        raise ValueError(
            f"{a/100:.2f}–{b/100:.2f} 秒無法符合鏡長限制，請降低最短或提高最長秒數"
        )
    edges = [a / 100]
    while b - a >= lo:
        left = b - a
        n = max(ceil(left / hi), min(left // lo, round(left / want)))
        if follow:
            options = targets[
                bisect_left(targets, a + lo) : bisect_right(
                    targets, min(b - lo, a + hi)
                )
            ]
            pick = next(
                (v for v in options if ceil((b - v) / hi) <= floor((b - v) / lo)), None
            )
            if pick is not None:
                a = pick
                edges.append(a / 100)
                continue
        if n == 1:
            edges.append(b / 100)
            break
        lower, upper = a + max(lo, left - (n - 1) * hi), a + min(
            hi, left - (n - 1) * lo
        )
        best = a + round(left / n)
        for options in (targets, beats):
            choices = options[
                bisect_left(options, lower) : bisect_right(options, upper)
            ]
            if choices:
                best = min(choices, key=lambda x: abs(x - best))
                break
        a = max(lower, min(upper, best))
        edges.append(a / 100)
    return list(zip(edges, edges[1:]))


def arrange(
    track,
    duration,
    paths,
    *,
    chorus_paths=(),
    choruses=(),
    beats=(),
    lyrics=(),
    sections=(),
    strategy="smart",
    timing="equal",
    minimum=2,
    maximum=8,
    goal=5,
    every=1,
    snap=True,
    gap=0,
    avoid=True,
    reuse=True,
    transition=True,
    seed=0,
    mirror=False,
    zoom=False,
    motion=False,
    speed=False,
):
    if minimum < MIN or not minimum <= goal <= maximum or every < 1 or duration < MIN:
        raise ValueError("請確認歌曲與鏡長設定，最短 ≤ 目標 ≤ 最長，最短至少 0.5 秒")
    paths = list(dict.fromkeys(paths))
    if not paths:
        raise ValueError("請勾選一般素材")
    rng = Random(seed)
    end = round(duration, 2)
    locked = [dict(s) for s in track if s.get("locked")]
    if chorus_paths and not choruses:
        raise ValueError("尚未偵測副歌，請輸入副歌範圍")
    ranges = sorted((round(a, 2), round(b, 2)) for a, b in choruses)
    if any(not 0 <= a < b <= end for a, b in ranges) or any(
        ranges[i][0] < ranges[i - 1][1] for i in range(1, len(ranges))
    ):
        raise ValueError("副歌範圍重疊或超出歌曲")

    def in_chorus(t):
        return any(a <= t < b for a, b in ranges)

    anchors = {0.0, end}
    if chorus_paths or strategy == "section" or timing == "section":
        anchors.update(t for r in ranges for t in r)
    for s in locked:
        anchors.update((s["start_sec"], s["end_sec"]))
    anchors = sorted(
        t for t in anchors if not any(s["start_sec"] < t < s["end_sec"] for s in locked)
    )

    def times(seq):
        return sorted(set(round(t * 100) for t in seq))

    beat_pts = times(beats)
    lyric_pts = times(sorted(set(lyrics))[::every])
    if timing == "lyrics" and not lyric_pts:
        raise ValueError("沒有可用的歌詞時間，請先完成對齊")
    if timing == "beat" and not beat_pts:
        raise ValueError("請先載入含節拍分析的音樂")
    if (timing == "section" or strategy == "section") and not sections and not ranges:
        raise ValueError("沒有歌曲段落資料，請先分析歌曲或輸入副歌範圍")
    targets = {
        "lyrics": lyric_pts,
        "beat": beat_pts,
        "section": times(sections),
        "equal": [],
    }[timing]
    if strategy == "section":
        targets = sorted(set(targets + times(sections)))
    slots = []
    for a, b in zip(anchors, anchors[1:]):
        fixed = next((s for s in locked if s["start_sec"] == a), None)
        if fixed:
            slots.append((a, b, fixed))
        else:
            slots.extend(
                (x, y, None)
                for x, y in cuts(
                    a,
                    b,
                    minimum,
                    maximum,
                    goal,
                    targets,
                    beat_pts if snap else [],
                    timing in ("lyrics", "section") or strategy == "section",
                )
            )
    if all(s for _, _, s in slots):
        raise ValueError("全軌均已鎖定")
    result = []
    last = {}
    counts = {}
    pairs = {}
    cursors = {False: 0, True: 0}
    for i, (a, b, fixed) in enumerate(slots):
        if fixed:
            result.append(fixed)
            last[fixed["path"]] = b
            continue
        chorus = in_chorus(a)
        pool = list(chorus_paths) if chorus and chorus_paths else paths

        def allowed(p):
            if not reuse and (p in last or any(s["path"] == p for s in locked)):
                return False
            if p in last and round(a - last[p], 2) < gap:
                return False
            if avoid and result and result[-1]["path"] == p:
                return False
            return not any(
                s["path"] == p
                and s["start_sec"] >= b
                and (
                    round(s["start_sec"] - b, 2) < gap
                    or (avoid and s["start_sec"] == b)
                )
                for s in locked
            )

        if strategy == "section" and (
            a in sections or any(a == x for pair in ranges for x in pair)
        ):
            cursors[chorus] = 0
        cursor = cursors[chorus]
        order = pool[cursor:] + pool[:cursor]
        eligible = [p for p in order if allowed(p)]
        # Leave a unique mandatory asset free for the next chorus or verse.
        if avoid and i + 1 < len(slots) and slots[i + 1][2] is None:
            following = chorus_paths if in_chorus(b) and chorus_paths else paths
            if len(following) == 1:
                eligible = [p for p in eligible if p != following[0]]
        if not eligible:
            raise ValueError(
                f"{a:.2f} 秒沒有符合間隔與重複條件的素材，請增加素材或調整限制"
            )
        if strategy == "random":
            p = rng.choice(eligible)
        elif strategy == "smart":
            p = min(
                eligible,
                key=lambda x: (
                    counts.get(x, 0),
                    pairs.get((result[-1]["path"], x), 0) if result else 0,
                    rng.random(),
                ),
            )
        else:
            p = eligible[0]
        cursors[chorus] = (pool.index(p) + 1) % len(pool)
        shot = dict(path=p, start_sec=a, end_sec=b, hard_cut=not transition)
        if mirror:
            shot["mirror_x"] = bool(rng.randrange(2))
        if zoom:
            shot["zoom"] = round(rng.uniform(1.02, 1.12), 2)
        if motion:
            shot.update(
                camera=rng.choice(["left", "right", "in", "out", "up", "down"]),
                camera_seconds=round(b - a, 2),
            )
        if speed and p.lower().endswith((".mp4", ".avi", ".mov", ".mkv", ".webm")):
            shot["speed"] = rng.choice([0.85, 0.9, 1.0, 1.1, 1.15])
        if result:
            pair = (result[-1]["path"], p)
            pairs[pair] = pairs.get(pair, 0) + 1
        last[p] = b
        counts[p] = counts.get(p, 0) + 1
        result.append(shot)
    check(result, duration)
    return result
