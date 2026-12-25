"""Non-destructive edits on a continuous single visual track, in song seconds."""

from uuid import uuid4

MIN = 0.5
IMAGES = (".jpg", ".jpeg", ".png", ".webp")
VIDEOS = (".mp4", ".mov", ".avi", ".mkv", ".webm")


def can_transition(left, right):
    return (not left.get("fill") and not right.get("fill")
            and left["path"].lower().endswith(IMAGES + VIDEOS)
            and right["path"].lower().endswith(IMAGES + VIDEOS))


def settle_transitions(track, floor, ceiling):
    """Give every clip placed with the automatic transition a real transition or a cut."""
    for i, shot in enumerate(track):
        if shot.get("auto_transition") and not shot.get("locked") and floor <= shot["start_sec"] < ceiling:
            # Resolve after trims, moves and gap fills, not only at drop time.
            shot["hard_cut"] = not (
                i > 0 and shot["start_sec"] > floor
                and can_transition(track[i - 1], shot)
                and (track[i - 1]["path"] != shot["path"] or not shot.get("phase"))
            )


def materialize(items, schedule, duration):
    if not items:
        return []
    if not schedule:
        schedule = [(0, duration, 0)]
    return [
        dict(items[i], start_sec=round(a, 2), end_sec=round(b, 2))
        for a, b, i in schedule
    ]


def serialize(track):
    return [{k: v for k, v in shot.items() if k != "end_sec"} for shot in track]


def check(track, duration):
    cursor = 0
    for shot in track:
        if abs(shot["start_sec"] - cursor) > 0.011:
            raise ValueError("片段之間有空隙或重疊")
        if shot["end_sec"] - cursor < MIN - 0.001:
            raise ValueError("片段至少需 0.5 秒，請移近切點或放大時間軸")
        cursor = shot["end_sec"]
    if track and abs(cursor - duration) > 0.011:
        raise ValueError("片段超出歌曲範圍")


def unlocked(track, chosen):
    if not chosen:
        raise ValueError("請先選取影像片段")
    if any(track[i].get("locked") for i in chosen):
        raise ValueError("選取範圍有已鎖定片段")


def group(track, chosen, remove=False):
    unlocked(track, chosen)
    if not remove and len(chosen) < 2:
        raise ValueError("按住 Shift 點選多個片段再群組")
    token = uuid4().hex if not remove else ""
    return [dict(s, group=token) if i in chosen else s for i, s in enumerate(track)]


def _advance(shot, seconds):
    """Continue the source and the camera from a later point of the same shot."""
    for key in ("phase", "camera_phase"):
        if key == "phase" or shot.get(key) is not None:
            shot[key] = round((shot.get(key) or 0) + seconds, 3)
    return shot


def _lead(track, i):
    """Seconds that shot i already plays inside the transition from the shot before it."""
    if not i or track[i].get("hard_cut"):
        return 0.0
    before = track[i - 1]
    lead = min(0.95, 0.35 * max(0.5, before["end_sec"] - before["start_sec"]))
    return min(lead, before["end_sec"])


def origin(track, i):
    """The song time at which shot i shows the first moment of its source."""
    return track[i]["start_sec"] - _lead(track, i) - (track[i].get("phase") or 0)


def anchor(track, i, when):
    """Trimming the left edge must not move the picture: keep every source moment at its song time.

    A longer clip first uncovers what In has cut off. There is nothing before the first moment
    of a source, so beyond that the clip simply starts with it.
    """
    from core.overlay_track import is_video
    from core.shot_effects import has_camera

    shot = track[i]
    if not (shot.get("phase") or is_video(shot["path"]) or has_camera(shot)):
        return
    old = shot.get("phase") or 0
    phase = shot["start_sec"] - _lead(track, i) - when
    if phase < 0 and shot.get("clip_in") and not shot.get("reverse"):
        speed = float(shot.get("speed") or 1)
        uncovered = min(float(shot["clip_in"]), -phase * speed)
        shot["clip_in"] = round(shot["clip_in"] - uncovered, 3)
        phase += uncovered / speed
    phase = round(max(0.0, phase), 3)
    if shot.get("camera_phase") is not None:
        shot["camera_phase"] = round(max(0.0, shot["camera_phase"] + phase - old), 3)
    if phase:
        shot["phase"] = phase
    else:
        shot.pop("phase", None)


def tail(track, i, start):
    shot = track[i]
    return _advance(dict(shot, start_sec=start, hard_cut=True), start - shot["start_sec"] + _lead(track, i))


def set_speed(shot, speed):
    """Change the speed but keep the first visible source frame and the camera move.

    phase counts song seconds, so the source position is phase * speed.
    """
    phase, old = shot.get("phase") or 0, shot.get("speed") or 1
    if phase and speed != old:
        if shot.get("camera_phase") is None:
            shot["camera_phase"] = phase
        shot["phase"] = round(phase * old / speed, 3)
    shot["speed"] = speed


def isolate_range(track, start, end):
    """Build an editable view without changing the stored schedule on selection."""
    for boundary in (start, end):
        for i, shot in enumerate(track):
            a, b = shot["start_sec"], shot["end_sec"]
            if not a < boundary < b:
                continue
            if shot.get("locked") or min(boundary - a, b - boundary) < MIN - .001:
                break
            head = dict(shot, end_sec=boundary)
            follow = tail(track, i, boundary)
            for part in (head, follow):
                part.pop("slide_duration", None)
            track = track[:i] + [head, follow] + track[i+1:]
            break
    return track


def split(track, t):
    t = round(t, 2)
    for i, s in enumerate(track):
        if s["start_sec"] < t < s["end_sec"]:
            unlocked(track, {i})
            follow = tail(track, i, t)
            head = dict(s, end_sec=t)
            head.pop("slide_duration", None)
            follow.pop("slide_duration", None)
            result = track[:i] + [head, follow] + track[i + 1 :]
            check(result, track[-1]["end_sec"])
            return result
    raise ValueError("請將播放游標移至片段內")


def resize(track, edge, t, background=None):
    if edge in (0, len(track)):
        unlocked(track, {0 if not edge else len(track) - 1})
        duration = track[-1]["end_sec"]
        fill = dict(path=background or track[0]["path"], fill=True, hard_cut=True)
        if edge == 0:
            result = [
                dict(fill, start_sec=0, end_sec=t),
                dict(track[0], start_sec=t),
            ] + track[1:]
        else:
            result = track[:-1] + [
                dict(track[-1], end_sec=t),
                dict(fill, start_sec=t, end_sec=duration),
            ]
        check(result, duration)
        return result
    unlocked(track, {edge - 1, edge})
    left, right = track[edge - 1 : edge + 1]
    t = round(max(left["start_sec"] + MIN, min(right["end_sec"] - MIN, t)), 2)
    return (
        track[: edge - 1]
        + [dict(left, end_sec=t), dict(right, start_sec=t)]
        + track[edge + 1 :]
    )


def parse_clock(text):
    import re
    raw = text.strip()
    if not re.fullmatch(r"(?:[0-9]{1,4}:[0-5]?[0-9]|[0-9]{1,5})(?:[.][0-9]{1,2})?", raw):
        raise ValueError("請輸入秒數或分:秒，例如 17、01:17.50")
    minutes, _, seconds = raw.rpartition(":")
    return round(int(minutes or 0) * 60 + float(seconds), 2)


def parse_range(start, end, duration=0.0):
    """The part of the song the main video covers; without an end it runs to the end of the song."""
    a = parse_clock(str(start or "0"))
    b = parse_clock(str(end)) if end else None
    if duration > .5 and (a > duration - .5 or (b is not None and b > duration + .005)):
        raise ValueError("主片時間超出歌曲範圍")
    if b is not None and b - a < .499:
        raise ValueError("主片終點須比起點晚至少 0.5 秒")
    return a, b


def clock_text(value):
    minutes, centis = divmod(round(value * 100), 6000)
    return f"{minutes:02d}:{centis / 100:05.2f}"


def adjust_clip(track, index, edge, target, floor=0.0, ceiling=None, roll=False, bounds=None):
    unlocked(track, {index})
    clip = dict(track[index])
    a, b = old_start, old_end = clip["start_sec"], clip["end_sec"]
    ceiling = ceiling if ceiling is not None else track[-1]["end_sec"]
    if clip.get("fill") or b <= floor or a >= ceiling:
        raise ValueError("請拖曳主片範圍內的影像")
    left, right = index, index + 1
    while left and track[left-1].get("fill") and not track[left-1].get("locked"):
        left -= 1
    while right < len(track) and track[right].get("fill") and not track[right].get("locked"):
        right += 1
    start = track[left]["start_sec"]
    end = track[right-1]["end_sec"]
    lower, upper = max(start, floor), min(end, ceiling)
    target = round(target, 2)
    if upper - lower < MIN - .001:
        raise ValueError("主片內可用時間不足 0.5 秒")
    if bounds is not None:
        a, b = bounds
        if a < lower or b > upper or b - a < MIN - .001:
            raise ValueError("請在主片空間內設定至少 0.5 秒，不能覆蓋相鄰片段")
        clip.pop("slide_duration", None)
    elif edge is not None:
        neighbor = index-1 if edge == index else index+1
        if roll and 0 <= neighbor < len(track) and not track[neighbor].get("fill"):
            if not floor < track[edge]["start_sec"] < ceiling:
                raise ValueError("不能滾動主片範圍外的切點")
            when = origin(track, edge)
            result = resize(track, edge, max(floor + MIN, min(ceiling - MIN, target)))
            anchor(result, edge, when)
            for j in (edge-1, edge):
                result[j].pop("slide_duration", None)
            check(result, track[-1]["end_sec"])
            return result, index
        clip.pop("slide_duration", None)
        if edge == index:
            a = min(min(b, ceiling) - MIN, max(lower, target))
            if 0 < round(a - start, 2) < MIN and start >= floor:
                a = start
        else:
            b = max(max(a, floor) + MIN, min(upper, target))
            if 0 < round(end - b, 2) < MIN and end <= ceiling:
                b = end
    else:
        length = clip.pop("slide_duration", None) or min(b, ceiling) - max(a, floor)
        full = length >= upper - lower - .001 and upper == ceiling
        latest = upper - (MIN if full else length)
        if latest < lower - .001:
            raise ValueError("空間不足，請先縮短片段")
        a = min(latest, max(lower, target))
        if 0 < round(a - start, 2) < MIN and start >= floor:
            a = start
        if not full and 0 < round(end - a - length, 2) < MIN and end <= ceiling:
            a = end - length
        b = min(upper, a + length)
        if b < a + length - .001:
            clip["slide_duration"] = round(length, 2)
    a, b = round(a, 2), round(b, 2)
    fill = dict(fill=True, hard_cut=True, path="")
    result = track[:left]
    if a > start:
        result.append(dict(track[left] if left < index else fill, start_sec=start, end_sec=a))
    selected = len(result)
    result.append(dict(clip, start_sec=a, end_sec=b))
    if a != old_start and (edge == index or bounds is not None and abs(b - old_end) < 0.011):
        anchor(result, selected, origin(track, index))
    if b < end:
        result.append(dict(track[right-1] if right > index+1 else fill, start_sec=b, end_sec=end))
    result.extend(track[right:])
    check(result, track[-1]["end_sec"])
    return result, selected


def erase(track, chosen, background):
    unlocked(track, chosen)
    if len(chosen) == len(track):
        return []
    result = []
    for i, s in enumerate(track):
        if i in chosen:
            if result and result[-1].get("fill"):
                result[-1] = dict(result[-1], end_sec=s["end_sec"])
            else:
                result.append(
                    dict(
                        path=background,
                        start_sec=s["start_sec"],
                        end_sec=s["end_sec"],
                        fill=True,
                    )
                )
        else:
            result.append(s)
    return result


def overwrite(track, shot):
    """Preserve the unaffected head and tail when a clip overlaps another."""
    start, end = shot["start_sec"], shot["end_sec"]
    result = []
    for i, src in enumerate(track):
        a, b = src["start_sec"], src["end_sec"]
        if a >= end or b <= start:
            result.append(src)
            continue
        if src.get("locked"):
            raise ValueError("目的範圍含鎖定片段，已取消覆寫")
        if a < start:
            head = dict(src, end_sec=start)
            head.pop("slide_duration", None)
            result.append(head)
        if end < b:
            follow = tail(track, i, end)
            follow.pop("slide_duration", None)
            result.append(follow)
    return sorted(result + [shot], key=lambda s: s["start_sec"])


def reorder(track, chosen, gap, floor=0.0, ceiling=float("inf")):
    """Insert selected sources at a gap, preserving song-time slots and filler."""
    slots = [i for i, s in enumerate(track)
             if not s.get("fill") and s["end_sec"] > floor and s["start_sec"] < ceiling]
    if not chosen or not chosen.issubset(slots):
        raise ValueError("請選取主片範圍內的素材")
    unlocked(track, chosen)
    before = [i for i in slots if i < gap and i not in chosen]
    after = [i for i in slots if i >= gap and i not in chosen]
    order = before + sorted(chosen) + after
    result = list(track)
    selected = set()
    for dst, src in zip(slots, order):
        if src in chosen:
            selected.add(dst)
        if src == dst:
            continue
        if track[dst].get("locked"):
            raise ValueError("排序會移動鎖定片段，請先解除鎖定")
        result[dst] = dict(track[src], start_sec=track[dst]["start_sec"],
                           end_sec=track[dst]["end_sec"])
        result[dst].pop("slide_duration", None)
    return result, selected


def paste(track, clips, target, duration, background, moving=None):
    if not clips:
        raise ValueError("請先複製片段")
    delta = round(target - clips[0]["start_sec"], 2)
    if target < 0 or clips[-1]["end_sec"] + delta > duration + 0.01:
        raise ValueError("放置位置超出歌曲，請往前移")
    if moving:
        track = erase(track, moving, background)
    if not track:
        track = [
            dict(path=background, start_sec=0, end_sec=round(duration, 2), fill=True)
        ]
    groups = {}
    for clip in clips:
        shot = dict(
            clip,
            start_sec=round(clip["start_sec"] + delta, 2),
            end_sec=round(clip["end_sec"] + delta, 2),
        )
        if not moving:
            shot.pop("locked", None)
            if shot.get("group"):
                shot["group"] = groups.setdefault(shot["group"], uuid4().hex)
        track = overwrite(track, shot)
    check(track, duration)
    return track
