"""Build bevel normals and actual extruded geometry for a title."""

from pathlib import Path

import cv2 as c
import mapbox_earcut as ear
import numpy as np
from PIL import Image, ImageDraw, ImageFont

ASSETS = Path(__file__).resolve().parents[2] / "assets"
ART = ASSETS / "cinematic"


def bitmap(name):
    return c.imdecode(np.fromfile(ART / name, np.uint8), c.IMREAD_UNCHANGED)


TITLE_LIMIT = 120  # Letters, in the openings that shrink the title to fit.


def title_rows(title):
    """The classic opening's font and the lines of the title. Refuses one that cannot be read."""
    font = ImageFont.truetype(str(ASSETS / "fonts" / "LXGWWenKaiTC-Bold.ttf"), 420)
    # Split long titles into balanced rows, including titles containing Latin text.
    count = max(1, int(np.ceil(font.getlength(title) / 3350)))
    if count > 5:
        raise ValueError("歌名過長（經典片頭最多約 39 個中文字），請縮短歌名。")
    rows = [
        title[round(k * len(title) / count) : round((k + 1) * len(title) / count)]
        for k in range(count)
    ]
    return font, [row.strip() for row in rows if row.strip()]


def lettering(title):
    if title == "榜首":
        return bitmap("original.png")
    font, rows = title_rows(title)
    mask = Image.new("L", (4800, 2200))
    ink = []
    for row in rows:
        x, y, r, b = font.getbbox(row, stroke_width=6)
        img = Image.new("L", (r - x, b - y))
        ImageDraw.Draw(img).text((-x, -y), row, 255, font=font, stroke_width=6)
        if img.getbbox():
            ink.append(img.crop(img.getbbox()))
    if not ink:
        raise ValueError("找不到適合歌名的字形")
    scale = min(
        4440 / max(i.width for i in ink),
        1950 / (sum(i.height for i in ink) + 60 * (len(ink) - 1)),
    )
    y = 1100 - int((sum(i.height for i in ink) + 60 * (len(ink) - 1)) * scale / 2)
    for img in ink:
        img = img.resize(
            (max(1, round(img.width * scale)), max(1, round(img.height * scale))),
            Image.Resampling.LANCZOS,
        )
        mask.paste(img, ((4800 - img.width) // 2, y))
        y += img.height + round(60 * scale)
    return (np.asarray(mask) > 124).astype("uint8") * 255


def build(title):
    A = lettering(title)
    S = 2
    h, w = A.shape
    rng = np.random.default_rng(77)

    def noise(x, y=None):
        return c.resize(
            rng.normal(size=(round(h / (y or x)), round(w / x))).astype("f"),
            (w, h),
            interpolation=c.INTER_CUBIC,
        )

    origin = (306, 393, 36) if title == "榜首" else None
    # metal bevel normals, gilding texture
    d = c.distanceTransform(A, c.DIST_L2, 5)
    if not origin:
        _, radius, _, (cx, cy) = c.minMaxLoc(d)
        origin = (cx / S, cy / S, min(36.0, radius * 0.30))
    r = c.GaussianBlur(d, (9, 9), 1.5)
    v = np.minimum(1, r / 16)
    z = (
        (1 - (1 - v) ** 2) * 10
        + np.minimum(r, 70) * 0.055
        + noise(80) * 1.05
        + noise(18) * 0.32
        + noise(6) * 0.14
    )
    z += np.exp(-(((r - 18) / 2.3) ** 2)) * 0.95
    gx = c.Sobel(z, 5, 1, 0) * 0.125
    gy = c.Sobel(z, 5, 0, 1) * 0.125
    g = (
        noise(250) * 0.42
        + noise(95) * 0.34
        + noise(21) * 0.2
        + noise(6) * 0.16
        + noise(2) * 0.18
        + noise(80, 1) * 0.25
        + noise(1) * 0.18
    )
    g -= np.maximum(0, noise(10) * 0.7 + noise(3) * 0.6 + noise(1) * 0.4 - 1.15) * 1.45
    for k in range(9800):
        x, y = rng.uniform([0, 0], [w, h])
        ax, ay = rng.normal([27, -6], [25, 7])
        c.line(
            g,
            (int(x), int(y)),
            (int(x + ax), int(y + ay)),
            float(rng.uniform(-1.7, 1.6)),
            1,
        )

    def pack(x):
        return np.clip(x, 0, 255).astype("uint8")

    gilt = np.stack(
        [pack(128 + gx * 87), pack(128 + gy * 87), pack(d * 9), pack(134 + g * 49)],
        axis=2,
    )
    conts, tree = c.findContours(A, c.RETR_CCOMP, c.CHAIN_APPROX_SIMPLE)
    tree = tree[0]
    lines = [c.approxPolyDP(co, 1.6, True)[:, 0, :].astype("f") / S for co in conts]
    tri = []
    sides = []
    for i, line in enumerate(lines):
        if tree[i, 3] != -1 or len(line) < 3 or c.contourArea(line) < 7:
            continue
        rings = [line]
        k = tree[i, 2]
        while k != -1:
            if len(lines[k]) >= 3:
                rings.append(lines[k])
            k = tree[k, 0]
        pts = np.concatenate(rings)
        index = ear.triangulate_float32(
            pts, np.cumsum([len(l) for l in rings]).astype("uint32")
        )
        P = pts[index]
        tri.append(np.column_stack((P, np.zeros((len(P), 3)))))
        for L in rings:
            R = np.roll(L, -1, 0)
            D = R - L
            n = np.column_stack((D[:, 1], -D[:, 0])) / np.maximum(
                0.01, np.linalg.norm(D, axis=1, keepdims=True)
            )

            def point(l, z, normals=n):
                return np.column_stack((l, np.full(len(l), z), normals))

            a, b, e, f = point(L, 0), point(R, 0), point(L, -1), point(R, -1)
            sides.append(np.stack([a, b, e, e, f, b], axis=1).reshape(-1, 5))
    mesh = np.concatenate(tri + sides).astype("f")
    return gilt, mesh, origin
