"""Find where the subject of a still is, so the opening's camera can aim at it.

A small face detector runs first. Drawings, animals and objects it does not know are
found by colour and detail: what differs from the edges of the picture, preferring
skin tones. The user can always mark the subject by hand instead.
"""

import hashlib
import logging
import os
import threading
from functools import lru_cache
from typing import NamedTuple

import cv2
import numpy as np
from PIL import Image, ImageOps

from .lettering import ART

logger = logging.getLogger(__name__)
FACE_SIDE = 640
SIDE = 192
ASPECT = 16 / 9


class Subject(NamedTuple):
    x: float  # centre, as a fraction of the picture
    y: float
    size: float  # height of the face or object, as a fraction of the picture's height
    trust: float  # 0: nothing stands out. 1: marked by hand.


CENTRE = Subject(.5, .45, .3, 0)


def picture_id(path):
    """Follows the picture when it is moved or packed, but not when it is replaced."""
    info = os.stat(path)
    return _picture_id(str(path), info.st_size, info.st_mtime_ns)


@lru_cache(maxsize=512)
def _picture_id(path, size, _stamp):
    with open(path, "rb") as f:
        head = f.read(1 << 16)
        f.seek(max(0, size - (1 << 16)))
        return hashlib.sha1(head + f.read() + str(size).encode()).hexdigest()[:16]


def marks_from(data):
    """Hand-made marks read from a project file, dropping anything malformed."""
    marks = {}
    for key, point in (data.items() if isinstance(data, dict) else ()):
        try:
            x, y = map(float, point)
        except (TypeError, ValueError):
            continue
        if 0 <= x <= 1 and 0 <= y <= 1:
            marks[str(key)] = [round(x, 4), round(y, 4)]
    return marks


def subject_of(path, marks=None):
    found = detect(path)
    mark = (marks or {}).get(picture_id(path)) if marks else None
    if mark:
        # The click says where. How big it is still comes from the picture when both agree.
        near = abs(mark[0] - found.x) < found.size and abs(mark[1] - found.y) < found.size
        return Subject(mark[0], mark[1], found.size if near and found.trust else .22, 1)
    return found


def detect(path):
    info = os.stat(path)
    return _detect(str(path), info.st_size, info.st_mtime_ns)


@lru_cache(maxsize=256)
def _detect(path, _size, _stamp):
    with Image.open(path) as image:
        image.draft("RGB", (FACE_SIDE, FACE_SIDE))
        image = ImageOps.exif_transpose(image).convert("RGB")
        image.thumbnail((FACE_SIDE, FACE_SIDE), Image.Resampling.BOX)
        found = _known_face(np.asarray(image))
        if found:
            return found
        image.thumbnail((SIDE, SIDE), Image.Resampling.BOX)
        return locate(np.asarray(image))


_detector = threading.local()  # The preview and an export may look at pictures at the same time.


def _known_face(rgb):
    """The main face according to YuNet, or None. Colour alone still works when it cannot run."""
    if min(rgb.shape[:2]) < 32:
        return None
    try:
        if not hasattr(_detector, "net"):
            # From memory: OpenCV cannot open a path with Chinese characters on Windows.
            model = np.frombuffer((ART / "face_yunet.onnx").read_bytes(), np.uint8)
            _detector.net = cv2.FaceDetectorYN.create("onnx", model, np.empty(0, np.uint8), (320, 320), .72, .3, 50)
        # The network halves the picture five times, so its sides have to divide evenly.
        h, w = rgb.shape[:2]
        canvas = np.zeros(((h + 31) // 32 * 32, (w + 31) // 32 * 32, 3), np.uint8)
        canvas[:h, :w] = rgb[:, :, ::-1]
        _detector.net.setInputSize(canvas.shape[1::-1])
        _, faces = _detector.net.detect(canvas)
    except (cv2.error, OSError):
        logger.warning("人臉偵測無法使用，改用顏色判斷主角", exc_info=True)
        return None
    best, score = None, 0
    for x, y, fw, fh, *_, sure in faces if faces is not None else ():
        cx, cy = (x + fw / 2) / w, (y + fh / 2) / h
        value = float(sure) * (fw * fh) ** .5 * np.exp(-((cx - .5) / .9) ** 2)
        if value > score and 0 < cx < 1 and 0 < cy < 1:
            best, score = Subject(float(cx), float(cy), float(min(.8, fh / h)), .95), value
    return best


def _unit(a):
    top = np.percentile(a, 99)
    return np.clip(a / top, 0, 1) if top > 1e-6 else np.zeros_like(a)


def locate(rgb):
    """The most striking spot of a small RGB picture."""
    h, w = rgb.shape[:2]
    if min(h, w) < 16:
        return CENTRE
    lab = cv2.cvtColor(np.float32(rgb) / 255, cv2.COLOR_RGB2LAB)
    if lab.reshape(-1, 3).std(axis=0).max() < 2:
        return CENTRE
    # A person often touches the bottom edge, so only the other three describe the background.
    band = max(2, min(h, w) // 24)
    edge = np.concatenate([lab[:band].reshape(-1, 3), lab[:, :band].reshape(-1, 3),
                           lab[:, -band:].reshape(-1, 3)])
    cv2.setRNGSeed(5)
    _, label, centres = cv2.kmeans(edge, min(6, len(edge)), None,
                                   (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 20, .5),
                                   2, cv2.KMEANS_PP_CENTERS)
    share = np.bincount(label.ravel(), minlength=len(centres)) / len(label)
    away = np.linalg.norm(lab[:, :, None] - centres[None, None], axis=3) + 25 * np.exp(-share * 25)
    contrast = _unit(np.maximum(0, away.min(axis=2) - 6))
    blur = [cv2.GaussianBlur(lab, (0, 0), s * min(h, w)) for s in (.02, .12)]
    local = _unit(np.linalg.norm(blur[0] - blur[1], axis=2))
    grey = lab[:, :, 0]
    detail = _unit(cv2.GaussianBlur(cv2.magnitude(cv2.Sobel(grey, cv2.CV_32F, 1, 0),
                                                  cv2.Sobel(grey, cv2.CV_32F, 0, 1)), (0, 0), .03 * min(h, w)))
    base = .45 * contrast + .3 * local + .25 * detail

    # Skin in photographs and drawings: warm and moderately coloured, from very light to very dark.
    L, a, b = cv2.split(lab)
    hue = np.degrees(np.arctan2(b, a))
    chroma = np.hypot(a, b)
    skin = np.float32((L > 22) & (hue > 15) & (hue < 82) & (chroma > 8) & (chroma < 48))
    skin *= np.clip(contrast * 2.2, 0, 1)  # A warm sky is not a face.
    y, x = np.mgrid[:h, :w].astype(np.float32)
    prior = np.exp(-((x / w - .5) / .55) ** 2 - ((y / h - .42) / .48) ** 2)

    face = _face(skin, base, prior)
    if face:
        return face
    heat = cv2.GaussianBlur(base, (0, 0), .06 * min(h, w)) * prior
    peak = float(heat.max())
    stands_out = peak / max(1e-6, float(np.median(heat)))
    if peak < .12 or stands_out < 1.9:
        return CENTRE
    mask = np.uint8(heat > .72 * peak)
    py, px = np.unravel_index(int(heat.argmax()), heat.shape)
    _, labels = cv2.connectedComponents(mask)
    mine = labels == labels[py, px]
    weight = heat * mine
    cx, cy = (weight * x).sum() / weight.sum(), (weight * y).sum() / weight.sum()
    size = np.clip(np.sqrt(mine.sum()) / h, .12, .6)
    return Subject(float((cx + .5) / w), float((cy + .5) / h), float(size), float(min(.6, .12 * stands_out)))


def _face(skin, base, prior):
    """A compact patch of skin that contains some detail, such as eyes. None when there is none."""
    h, w = skin.shape
    k = max(3, round(min(h, w) * .03)) | 1
    shape = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
    mask = cv2.morphologyEx(cv2.morphologyEx(np.uint8(skin > .45), cv2.MORPH_CLOSE, shape), cv2.MORPH_OPEN,
                            cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3)))
    count, labels, stats, middle = cv2.connectedComponentsWithStats(mask)
    best, score = None, 0
    for i in range(1, count):
        left, top, bw, bh, area = stats[i]
        if area < .0012 * h * w or area > .3 * h * w:
            continue
        ratio, fill = bw / bh, area / (bw * bh)
        if not .35 < ratio < 2.2 or fill < .42:
            continue
        if bw > .9 * w or (left == 0 and left + bw == w):
            continue
        here = labels == i
        value = (area / (h * w)) ** .35 * fill * float(base[here].mean()) * float(prior[here].mean())
        value *= np.exp(-(np.log(ratio / .85) / .8) ** 2)
        if value > score:
            cx, cy = middle[i]
            score = value
            best = Subject(float((cx + .5) / w), float((cy + .5) / h), float(np.clip(bh / h, .06, .7)), .8)
    return best if score > .035 else None


def crop_box(width, height, subject):
    """The 16:9 part of a picture to use, keeping the subject in it. Pixels: left, top, right, bottom."""
    if width * 9 > height * 16:
        w, h = height * ASPECT, height
        x = min(max(subject.x * width - w / 2, 0), width - w) if subject.trust else (width - w) / 2
        return x, 0, x + w, h
    w, h = width, width / ASPECT
    y = min(max(subject.y * height - .42 * h, 0), height - h) if subject.trust else (height - h) / 2
    return 0, y, w, y + h


def in_crop(width, height, subject):
    """The same subject, measured on the 16:9 crop."""
    left, top, right, bottom = crop_box(width, height, subject)
    return subject._replace(
        x=min(1, max(0, (subject.x * width - left) / (right - left))),
        y=min(1, max(0, (subject.y * height - top) / (bottom - top))),
        size=min(.8, subject.size * height / (bottom - top)))


def framed(path, subject, centred=False):
    """The 16:9 part of a picture to use, and the subject measured on it. centred: as the MV frames it."""
    with Image.open(path) as image:
        w, h = image.size
        if image.getexif().get(274, 1) >= 5:
            w, h = h, w
    if not centred:
        return crop_box(w, h, subject), in_crop(w, h, subject)
    left, top, right, bottom = box = crop_box(w, h, CENTRE)
    return box, subject._replace(x=min(1, max(0, (subject.x * w - left) / (right - left))),
                                 y=min(1, max(0, (subject.y * h - top) / (bottom - top))),
                                 size=min(.8, subject.size * h / (bottom - top)))
