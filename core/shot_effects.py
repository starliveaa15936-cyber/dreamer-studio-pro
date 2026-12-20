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


def transform(image, shot, t):
    """A crop in normalized canvas space. A pan reserves overscan to avoid black edges."""
    if shot.get("mirror_x"):
        image = ImageOps.mirror(image)
    if shot.get("mirror_y"):
        image = ImageOps.flip(image)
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
    if zoom == 1:
        return image
    w, h = image.size
    cw, ch = w / zoom, h / zoom
    left, top = (w - cw) * x, (h - ch) * y
    return image.resize(
        image.size,
        Image.Resampling.BILINEAR,
        box=(left, top, min(w, left + cw), min(h, top + ch)),
    )


def playback(shot, default_mode):
    return dict(
        loop_mode=shot.get("loop_mode") or default_mode,
        reverse=bool(shot.get("reverse")),
        fade_sec=_num(shot, "loop_fade", 0.6),
        clip_in=float(shot.get("clip_in") or 0),
        clip_out=shot.get("clip_out"),
        speed=float(shot.get("speed") or 1),
    )


def loop_key(value):
    key = str(value or "").lower()
    if "freeze" in key or "定格" in key:
        return "freeze"
    if "ping" in key or "來回" in key:
        return "pingpong"
    if "loop" in key or "硬切" in key:
        return "loop"
    return "crossfade"
