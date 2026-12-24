"""GPU renderer for the two animated opening sequences."""

import math
import os
from bisect import bisect_right
from functools import lru_cache
from pathlib import Path

import cv2
import moderngl
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps

from .lettering import ART, ASSETS
from .op_shots import ASIDE, OP1, OP2, aimed, title_side
from .subject import CENTRE, crop_box, in_crop, subject_of

IMPACTS = (0.39, 3.56, 3.77, 3.98, 6.93, 10.49, 11.115, 11.95, 13.425, 13.62,
           14.25, 15.085, 15.925, 16.765, 17.605, 18.03, 18.45, 20.125, 21.8, 23.48)
SLASHES = (5.59, 6.81, 11.87, 13.35, 17.51, 20.06, 21.73)
# Where the original stills have their subject, for the shots whose effects depend on it.
ORIGINAL = {23: (.661, .355), 8: (.662, .199), 1: (.438, .352), 2: (.335, .37), 5: (.62, .22), 6: (.646, .253)}
THREADS = ((1.56, 1.62), (4.51, 1.49), (7.78, 1.37), (15.2, 2.41), (18.45, 1.5), (23.58, 2.35))


def timeline(count, fps):
    """Keep the full title readable even when a short intro omits early shots."""
    seconds = count / fps
    start = 22.0 if seconds < 3 else 17.605 if seconds < 6 else 10.49 if seconds < 12 else 0
    if count == 1:
        return [22.0]
    if seconds < 3:
        return np.interp(np.linspace(0, 1, count), [0, .75, 1], [22, 24.25, 27.14])
    return np.linspace(start, 27.14, count)


def _font(style, size=833):
    family = "NotoSerifTC" if style == "op1" else "NotoSansTC"
    path = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / (family + "-VF.ttf")
    try:
        font = ImageFont.truetype(str(path), size)
        font.set_variation_by_axes([900])
        return font
    except (OSError, ValueError, AttributeError):
        return ImageFont.truetype(str(ASSETS / "fonts" / "LXGWWenKaiTC-Bold.ttf"), size)


def _title_rows(name, font):
    """Balance by rendered width and prefer boundaries between Latin words."""
    count = min(3, max(1, math.ceil(font.getlength(name) / 6100)))
    parts = []
    while count > 1 and len(name) > 1:
        target = font.getlength(name) / count
        def cost(i):
            pair = name[i - 1:i + 1]
            penalty = target if pair.isascii() and pair.isalnum() else 0
            return abs(font.getlength(name[:i]) - target) + penalty

        split = min(range(1, len(name)), key=cost)
        parts.append(name[:split].strip())
        name = name[split:].strip()
        count -= 1
    return parts + [name]


def _title_masks(name, style):
    font = _font(style)
    name = " ".join(name.split()) or "♪"
    if len(name) > 120:
        raise ValueError("前奏歌名過長，請縮短歌名。")
    # The insert cards show three characters. The final title always shows the full name.
    letters = name.replace(" ", "")
    cards = Image.new("L", (3072, 1024))
    draw = ImageDraw.Draw(cards)
    for j in range(3):
        ch = letters[round(j * (len(letters) - 1) / 2)]
        x, y, r, b = font.getbbox(ch)
        draw.text((1536 + 873 * (j - 1) - (r + x) / 2, 512 - (b + y) / 2), ch, 255, font=font)
    if len(name) == 3 and len(letters) == 3:
        mask = cards
    else:
        mask = Image.new("L", cards.size)
        draw = ImageDraw.Draw(mask)
        parts = _title_rows(name, font)
        rows = len(parts)
        scale = min(1, 2640 / max(1, max(map(font.getlength, parts))), 0.96 / rows)
        sized = _font(style, max(1, int(font.size * scale)))
        for i, line in enumerate(parts):
            x, y, r, b = sized.getbbox(line)
            center = 512 + (i - (rows - 1) / 2) * 940 / rows
            draw.text((1536 - (r + x) / 2, center - (b + y) / 2), line, 255, font=sized)
    if style == "op2":
        return np.asarray(mask), np.asarray(cards)
    # Signed distance and surface normals drive the metal bevel and moving highlight.
    binary = np.uint8(np.asarray(mask) > 128)
    dist = cv2.distanceTransform(binary, cv2.DIST_L2, 5) - cv2.distanceTransform(1 - binary, cv2.DIST_L2, 5)
    ny, nx = np.gradient(cv2.GaussianBlur(dist, (0, 0), 1.3))
    field = np.dstack([0.5 + dist / 80, 0.5 + nx / 2, 0.5 + ny / 2])
    return np.uint8(np.clip(field * 255, 0, 255)), None


def create_renderer(paths, name, style, width=1920, marks=None, original=False):
    """marks: subjects the user pointed out. original: the stills the camera was first drawn for."""
    ctx = moderngl.create_standalone_context(require=330)
    try:
        return _setup(ctx, paths, name, style, width, marks, original), ctx
    except Exception:
        ctx.release()
        raise


def _setup(ctx, paths, name, style, width, marks, original):
    def shader(file):
        return (ART / file).read_text(encoding="utf-8-sig")

    prog = ctx.program(vertex_shader=shader("quad.vert"),
                       fragment_shader=shader("op_common.glsl") + "\n" + shader(style + ".frag"))
    target = ctx.simple_framebuffer((width, width * 9 // 16), components=3)
    target.use()
    quad = ctx.vertex_array(prog, [])
    shots = OP1 if style == "op1" else OP2
    # Map storyboard positions onto the template, including both ends even for a single still.
    slots = [paths[round(i * (len(paths) - 1) / 22)] for i in range(23)]
    subjects = {path: CENTRE if original else subject_of(path, marks) for path in set(slots)}

    def frame_of(path, centred=False):
        """The 16:9 part of the picture in use, and where its subject is in there."""
        with Image.open(path) as image:
            w, h = image.size
            if image.getexif().get(274, 1) >= 5:
                w, h = h, w
        subject = subjects[path]
        box = crop_box(w, h, CENTRE if centred else subject)
        if centred:
            left, top, right, bottom = box
            return box, (min(1, max(0, (subject.x * w - left) / (right - left))),
                         min(1, max(0, (subject.y * h - top) / (bottom - top))))
        return box, in_crop(w, h, subject)

    boxes, spots = zip(*map(frame_of, slots))
    # The song's own first picture follows, framed from its middle.
    home_box, home = frame_of(slots[0], centred=True)
    side = 0
    if original:
        spots = [CENTRE._replace(x=x, y=y) for x, y in (ORIGINAL.get(i, (.52, .45)) for i in range(1, 24))]
        home = ORIGINAL[1]
    else:
        side = title_side(spots[shots[-1].slot - 1])
        shots = [aimed(shot, spots[shot.slot - 1], side) for shot in shots]
    starts = [s.start for s in shots]

    def put(key, value):
        if key in prog:
            prog[key].value = value

    put("home", tuple(home))
    put("drop", ASIDE * side)
    for unit, key in enumerate(("art", "depthmap", "logo", "noiseTex", "second", "alt1", "alt2", "cues")):
        if key in prog:
            prog[key].value = unit

    def texture(data, repeat=False):
        tex = ctx.texture((data.shape[1], data.shape[0]), data.shape[2] if data.ndim == 3 else 1,
                          data.tobytes(), alignment=1)
        tex.repeat_x = tex.repeat_y = repeat
        if not repeat:
            tex.build_mipmaps()
        return tex

    @lru_cache(maxsize=6)
    def picture(path, box):
        with Image.open(path) as image:
            rgb = ImageOps.exif_transpose(image).convert("RGB")
            size = (960, 540) if width <= 960 else (2688, 1512) if rgb.width >= 2400 else (1920, 1080)
            return texture(np.asarray(rgb.resize(size, Image.Resampling.LANCZOS, box=box)))

    logo, cues = _title_masks(name, style)
    fixed = {2: texture(logo), 3: texture(np.random.default_rng(73).integers(
        0, 256, (512, 512), dtype=np.uint8), repeat=True), 4: picture(slots[0], home_box)}
    if cues is not None:
        fixed[7] = texture(cues)
    # A feathered focal plane keeps the subject still as the camera tracks the background.
    focal = {}
    y, x = np.ogrid[:270, :480]
    for shot in shots:
        if shot.parallax:
            cx, cy = shot.initial[:2] if original else (480 * spots[shot.slot - 1].x, 270 * spots[shot.slot - 1].y)
            radius = ((x - cx) / 146) ** 2 + ((y - cy) / 163) ** 2
            focal[shot] = texture(np.uint8(np.clip(1.45 - radius, 0, 1) * 255))
    flat = texture(np.zeros((2, 2), dtype=np.uint8))

    def render(t):
        j = bisect_right(starts, t) - 1
        shot = shots[j]
        end = starts[j + 1] if j + 1 < len(starts) else 30
        u = (t - shot.start) / (end - shot.start)
        eased = 1 - (1 - u) ** 4
        p = 0.58 * u + 0.42 * u ** 4 if shot.accelerate else 0.55 * u + 0.45 * eased
        if shot.start == 13.425 and style == "op1":
            p = 0.12 * u + 0.88 * eased
        elif shot.start == 3.98:
            p = eased
        elif shot.start == 6.93:
            p = 0.36 * u + 0.64 * eased
        cx, cy, zoom, roll = (a + (b - a) * p for a, b in zip(shot.initial, shot.final))
        impact = max((math.exp(-16 * (t - beat)) for beat in IMPACTS if t >= beat), default=0)
        slash = next(((t - s) / 0.28 for s in SLASHES if s < t < s + 0.28), 0)
        thread = next((math.sin(math.pi * (t - s) / d) for s, d in THREADS if s < t < s + d), 0)
        if style == "op2":
            thread = 0.86 if 10.45 < t < 15.1 or t < 2.93 else 0
            if shot.mode in (3, 4):
                left, right = (8, 5) if shot.mode == 4 else (2, 6)
                for key, slot, unit in (("left0", left, 5), ("right0", right, 6)):
                    picture(slots[slot - 1], boxes[slot - 1]).use(unit)
                    x, y, size, _ = spots[slot - 1]
                    shown = 0 if original else min(.85, max(.35, 2 * size))
                    put(key, (min(1 - .25 * shown, max(.25 * shown, x)),
                              min(1 - shown / 2, max(shown / 2, y)), shown))
        else:
            prog["idx"].value = shot.slot
        picture(slots[shot.slot - 1], boxes[shot.slot - 1]).use(0)
        if not original:
            # The single letters stand beside the subject, on the emptier side.
            x = (spots[shot.slot - 1].x - shot.final[0] / 480) / shot.final[2]
            put("card", -.46 if x > .05 else .46)
        put("aim", tuple(spots[shot.slot - 1][:2]))
        focal.get(shot, flat).use(1)
        for unit, tex in fixed.items():
            tex.use(unit)
        light = _smooth(t / 0.41)
        if 12.38 < t < 12.795:
            light = 1 - 0.92 * _smooth((t - 12.38) / 0.39)
        if 13.29 < t < 13.42:
            light = 0.02
        prog["cam"].value = cx / 480, cy / 270, zoom, roll
        prog["fx"].value = t, u, impact, light
        prog["anim"].value = (shot.parallax * (2 * p - 1), shot.particles, shot.cool,
                              0.095 * impact + 0.14 * shot.accelerate * u ** 4)
        prog["more"].value = thread, slash, 0, _smooth((t - 18.45) / 0.42)
        prog["mode"].value = shot.mode
        quad.render(vertices=3)
        return target.read(components=3, alignment=1)

    return render


def _smooth(x):
    x = max(0, min(1, x))
    return x * x * (3 - 2 * x)
