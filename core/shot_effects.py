"""Per-shot playback and camera transforms shared by preview and renderers."""

from math import cos, pi
from PIL import Image, ImageOps

LOOPS = {
    "": "跟隨專案",
    "loop": "一般循環",
    "pingpong": "來回循環",
    "crossfade": "淡化循環",
    "freeze": "定格延伸",
}
CAMERAS = {
    "": "跟隨專案",
    "still": "固定",
    "in": "推近",
    "out": "拉遠",
    "left": "向左移",
    "right": "向右移",
    "up": "向上移",
    "down": "向下移",
    "breathe": "呼吸縮放",
}


def _num(shot, key, default):
    val = shot.get(key)
    return float(default if val is None else val)


def has_camera(shot):
    return bool(
        shot.get("camera")
        or shot.get("mirror_x")
        or shot.get("mirror_y")
        or _num(shot, "zoom", 1) != 1
    )


def camera_view(shot, t):
    """The visible (left, top, size) of the mirrored canvas, in 0..1. The GPU and CPU share it."""
    if shot.get("camera_phase") is not None:
        # A speed change moved the source position; the camera keeps its own clock.
        t += float(shot["camera_phase"]) - _num(shot, "phase", 0)
    camera = shot.get("camera")
    zoom = max(1.0, _num(shot, "zoom", 1))
    duration = max(0.1, _num(shot, "camera_seconds", 5))
    u = max(0, t) / duration
    v = 0.5 - 0.5 * cos(pi * min(1.0, u))
    x = y = 0.5
    amount = _num(shot, "travel", 0.15)
    if camera in ("in", "out", "breathe"):
        factor = (
            v
            if camera == "in"
            else 1 - v if camera == "out" else 0.5 - 0.5 * cos(2 * pi * u)
        )
        zoom *= 1 + amount * factor
    if camera in ("left", "right", "up", "down"):
        zoom *= 1 + amount
        if camera in ("left", "right"):
            x = v if camera == "right" else 1 - v
        else:
            y = v if camera == "down" else 1 - v
    size = 1 / zoom
    return (1 - size) * x, (1 - size) * y, size


def gpu_view(shot, t):
    """The same camera for the shader, or None when the shot has none."""
    if not has_camera(shot):
        return None
    return (*camera_view(shot, t), bool(shot.get("mirror_x")), bool(shot.get("mirror_y")))


def transform(image, shot, t):
    """A crop in normalized canvas space. A pan reserves overscan to avoid black edges."""
    if shot.get("mirror_x"):
        image = ImageOps.mirror(image)
    if shot.get("mirror_y"):
        image = ImageOps.flip(image)
    left, top, size = camera_view(shot, t)
    if size == 1:
        return image
    w, h = image.size
    left, top, cw, ch = left * w, top * h, size * w, size * h
    return image.resize(
        image.size,
        Image.Resampling.BILINEAR,
        box=(left, top, min(w, left + cw), min(h, top + ch)),
    )


def playback(shot, default_mode, duration=None, schedule=None, index=None, *, local_end=None):
    opts = dict(
        loop_mode=shot.get("loop_mode") or default_mode,
        reverse=bool(shot.get("reverse")),
        fade_sec=_num(shot, "loop_fade", 0.6),
        clip_in=float(shot.get("clip_in") or 0),
        clip_out=shot.get("clip_out"),
        speed=float(shot.get("speed") or 1),
    )
    # A loop crossfade reads the beginning again before the source ends.
    # Suppress it when the shot never actually reaches a second pass.
    if opts["loop_mode"] == "crossfade" and duration:
        if schedule and index is not None:
            for i, (start, end, idx) in enumerate(schedule):
                if idx == index:
                    local_end = end - start + float(shot.get("phase") or 0)
                    if i and not shot.get("hard_cut"):
                        a, b, _ = schedule[i - 1]
                        local_end += min(.95, .35 * max(.5, b - a))
                    break
        limit = min(duration, opts["clip_out"] or duration)
        if local_end is not None and local_end * opts["speed"] <= limit - opts["clip_in"] + .005:
            opts["loop_mode"] = "freeze"
    return opts


def loop_key(value):
    key = str(value or "").lower()
    if "freeze" in key or "定格" in key:
        return "freeze"
    if "ping" in key or "來回" in key:
        return "pingpong"
    if "loop" in key or "硬切" in key:
        return "loop"
    return "crossfade"
