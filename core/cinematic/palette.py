"""The colour an opening takes from its pictures, in place of the red it was designed with."""

import colorsys
from functools import lru_cache

import cv2
import numpy as np
from PIL import Image, ImageOps

COLOURS = {"style": "風格原色", "picture": "取自圖片"}
BINS = 72  # Five degrees each.


@lru_cache(maxsize=256)
def _read(path, _stamp):
    """How much of every hue a picture has, and how strong that hue is."""
    with Image.open(path) as image:
        image.draft("RGB", (320, 320))
        image = ImageOps.exif_transpose(image).convert("RGB")
        image.thumbnail((128, 128))
    h, s, v = cv2.split(cv2.cvtColor(np.asarray(image, np.float32) / 255, cv2.COLOR_RGB2HSV))
    weight = s * v * (s > .22) * (v > .12)
    # Faces and wood are in most pictures and say little about their mood.
    weight[(h > 8) & (h < 45) & (s < .68) & (v > .35)] *= .25
    where = np.int32(h / 360 * BINS) % BINS
    amount = np.bincount(where.ravel(), weight.ravel(), BINS) / h.size
    strength = np.bincount(where.ravel(), (weight * s).ravel(), BINS) / h.size
    return amount, strength


def accent(paths):
    """The leading colour as RGB from 0 to 1, or None when the pictures are close to black and white."""
    # The song's own first picture counts twice.
    reads = [_read(str(p), p.stat().st_mtime_ns) for p in [paths[0], *paths]]
    amount, strength = (np.mean([read[i] for read in reads], axis=0) for i in (0, 1))
    near = np.exp(-.5 * (((np.arange(BINS) + BINS // 2) % BINS - BINS // 2) / 2.4) ** 2)
    spread = np.array([amount @ np.roll(near, i) for i in range(BINS)])
    top = int(spread.argmax())
    if spread[top] < .012:
        return None
    share = amount * np.roll(near, top)
    offsets = (np.arange(BINS) - top + BINS // 2) % BINS - BINS // 2
    hue = ((top + .5 + share @ offsets / share.sum()) * 360 / BINS) % 360
    return usable(hue, float(strength @ np.roll(near, top) / share.sum()))


def usable(hue, strength):
    """A clear colour that carries light lettering and still shows on black."""
    if 42 < hue < 70:
        hue = 42  # A darkened yellow turns olive; gold does not.
    colour = np.array(colorsys.hsv_to_rgb(hue / 360, min(.96, .5 + .6 * strength), 1.0))
    light = colour @ (.2126, .7152, .0722)
    if light > .46:
        colour = colour * .46 / light
    elif light < .2:
        colour = colour + (1 - colour) * (.2 - light) / (1 - light)
    return tuple(float(c) for c in colour)


def tint(colour):
    """Turns the designed red into this colour and leaves every grey as it is (columns of a mat3)."""
    colour = np.asarray(colour)
    return tuple(float(x) for x in np.concatenate([colour, .6 * (1 - colour), .4 * (1 - colour)]))


def key(colour):
    """Direction in which a pixel has this colour, for the shots that pick out one colour."""
    away = np.asarray(colour) - np.mean(colour)
    return tuple(float(x) for x in away / np.linalg.norm(away))


def pale(colour):
    """Light lettering that clearly leans towards the colour."""
    colour = np.asarray(colour)
    return tuple(float(x) for x in .985 - .42 * (1 - colour / colour.max()))


def apply(colour, *programs):
    """Set the colour in every shader that uses it. Without one they keep the designed colours."""
    if colour is None:
        return
    values = {"tint": tint(colour), "key": key(colour), "letter": pale(colour), "relief": .6}
    for program in programs:
        for name, value in values.items():
            if name in program:
                program[name].value = value
