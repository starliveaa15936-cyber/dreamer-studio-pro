"""Spread pictures over a song by its sections, for pictures whose names say nothing about the lyrics."""

from core.arrangement import cuts

# Seconds a picture stays: shortest, longest, wanted.
VERSE, CHORUS = (5.0, 14.0, 9.0), (3.0, 8.0, 5.0)


def sections(duration, rhythm):
    """[(start, end, is chorus)]"""
    end = round(duration, 2)
    choruses = [(a, b) for a, b in (rhythm or {}).get("chorus_ranges") or []]
    edges = [0.0]
    for t in sorted((rhythm or {}).get("section_cuts") or []):
        if t - edges[-1] >= 3 and end - t >= 3:
            edges.append(round(t, 2))
    edges.append(end)
    return [(a, b, any(x <= (a + b) / 2 <= y for x, y in choruses)) for a, b in zip(edges, edges[1:])]


def _slots(parts, lines, beats, scale):
    out = []
    for a, b, chorus in parts:
        low, high, goal = (max(2.0, v * scale) for v in (CHORUS if chorus else VERSE))
        try:
            pieces = cuts(a, b, low, high, goal, lines, beats)
        except ValueError:  # Too short to divide.
            pieces = [(a, b)]
        out += [(x, y, chorus, x == a) for x, y in pieces]
    return out


def spread(paths, duration, rhythm=None, line_starts=()):
    """Shots for the whole song. A change lands on the start of a line near the wanted length, else on a beat.

    Pictures go in the given order. When they run out, a chorus shows those of the first chorus again and
    the rest shows the ones seen least, never the same picture twice in a row.
    """
    hundredths = lambda seq: sorted({round(t * 100) for t in seq if 0 < t < duration})
    parts, lines, beats = sections(duration, rhythm), hundredths(line_starts), hundredths((rhythm or {}).get("beats") or [])
    for scale in (1, .75, .5, .35):  # Quicker changes when there are more pictures than places.
        slots = _slots(parts, lines, beats, scale)
        if len(slots) >= len(paths):
            break
    track, seen, first, waiting, at = [], dict.fromkeys(paths, 0), [], list(paths), 0
    song_chorus = 0
    for start, end, chorus, opens in slots:
        if opens:
            at, song_chorus = 0, song_chorus + chorus
        last = track[-1]["path"] if track else None
        if waiting:
            path = waiting.pop(0)
        else:
            path = first[at % len(first)] if chorus and first and song_chorus > 1 else None
            if path in (None, last):
                path = min((p for p in paths if p != last or len(paths) == 1), key=lambda p: seen[p])
        if chorus and song_chorus == 1:
            first.append(path)
        seen[path] += 1
        at += 1
        # Inside a chorus pictures change at once; elsewhere they fade where that is possible.
        track.append(dict(path=path, start_sec=start, end_sec=end, hard_cut=True, auto_transition=opens or not chorus))
    return track
