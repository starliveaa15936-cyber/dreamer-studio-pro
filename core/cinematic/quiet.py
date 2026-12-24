"""A calm opening for slow songs: a few long camera moves that dissolve into each other.

The song's own first picture comes last. The name appears beside its subject and is gone
before the end, so the MV can take over without a black frame.
"""

from bisect import bisect_right
from functools import lru_cache

import cv2
import moderngl
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps

from . import palette
from .anime import _font, _title_rows
from .lettering import ART
from .subject import framed, subject_of

CREDIT_LIMIT = 60


def plan(seconds, pictures):
    """Start of every shot, and which picture it shows. The last one carries the name."""
    if seconds < 6:
        return [0.0], [0]
    title = min(8.5, max(5.0, .5 * seconds))
    others = list(range(1, pictures)) or [0]
    count = min(max(1, round((seconds - title) / 3.6)), 6, 2 * len(others))
    if pictures == 2:  # Take turns, so that no picture dissolves into itself.
        others = [0, 1] if count % 2 == 0 else [1, 0]
    if count <= len(others):
        picks = [others[round(i * (len(others) - 1) / max(1, count - 1))] for i in range(count)]
    else:
        picks = [others[i % len(others)] for i in range(count)]
    step = (seconds - title) / count
    return [i * step for i in range(count)] + [seconds - title], picks + [0]


def moves(number, subject):
    """Where a shot starts and ends: x, y and the visible part of the still."""
    aside = .13 if subject.x > .5 else -.13  # Looks into the emptier side of the picture.
    if not subject.trust:
        views = [(.47, .5, .92), (.53, .5, .86)]
    elif number % 2 == 0:
        views = [(.5, .5, .97), (subject.x - aside * .6, subject.y + .08, .84)]
    else:
        near = min(.78, max(.44, 2.7 * subject.size)) if subject.trust >= .75 else .74
        views = [(subject.x - (aside + .05) * near, subject.y + .1 * near, near),
                 (subject.x - (aside - .05) * near, subject.y + .1 * near, near * .94)]
    return [_inside(*view) for view in views]


def _inside(x, y, zoom):
    half = zoom / 2
    return min(1 - half, max(half, x)), min(1 - half, max(half, y)), zoom


def place(subject):
    """The box for the name, as left, top, right, bottom fractions of the frame."""
    if not subject.trust:
        return .12, .3, .88, .7
    body = .62 * subject.size
    left, right = subject.x - body, 1 - subject.x - body
    if max(left, right) >= .38:
        return (.06, .28, left - .02, .76) if left > right else (subject.x + body + .02, .28, .94, .76)
    if subject.y < .56:
        return .1, min(.74, max(.64, subject.y + .55 * subject.size + .06)), .9, .95
    return .1, .05, .9, max(.26, min(.36, subject.y - .75 * subject.size - .04))


def _spread(text, font):
    """Positions of single letters. Chinese gets air between the characters, Latin only a little."""
    x, spots = 0.0, []
    for i, ch in enumerate(text):
        spots.append(x)
        x += font.getlength(text[i:i + 2]) - font.getlength(text[i + 1:i + 2]) if ch.isascii() else font.getlength(ch)
        x += font.size * (.05 if ch.isascii() else .3)
    return spots, max(0.0, x - font.size * (.05 if text[-1:].isascii() else .3))


def _thin(family, size):
    font = _font("op1" if family == "serif" else "op2", max(4, int(size)))
    try:
        font.set_variation_by_axes([300])
    except (OSError, ValueError, AttributeError):
        pass  # The bundled font has one weight.
    return font


def lettering(name, credit, box, width, height):
    """Ink, two sizes of shadow, and the moment at which each spot appears (0 to 1)."""
    name = " ".join(name.split()) or "♪"
    if len(name) > 120:
        raise ValueError("前奏歌名過長，請縮短歌名。")
    credit = credit.replace("\n", " ").strip()[:CREDIT_LIMIT]  # Wide spaces are kept as gaps.
    left, top, right, bottom = box[0] * width, box[1] * height, box[2] * width, box[3] * height
    room, best = (bottom - top) * (.62 if len(credit) > 24 else .74 if credit else 1), None
    for count in (1, 2, 3):
        rows = [row for row in _title_rows(name, _thin("serif", 100), count) if row]
        widest = max(_spread(row, _thin("serif", 100))[1] for row in rows)
        size = min(.105 * height, 100 * (right - left) / widest, room / len(rows) / 1.4)
        if best is None or size > 1.25 * best[0]:  # Fewer rows, unless they make the name much smaller.
            best = size, rows
    size, rows = best
    font = _thin("serif", size)
    lines = [(row, *_spread(row, font)) for row in rows]
    block = max(w for *_, w in lines)
    small = _thin("sans", max(.026 * height, .3 * font.size))
    for count in (1, 2, 3):  # A long list of names takes more rows before it gets too small to read.
        notes = [note.strip() for note in _title_rows(credit, small, count) if note.strip()]
        reach = max((_spread(note, small)[1] for note in notes), default=0)
        if reach <= 1.15 * (right - left):
            break
    if reach > right - left:
        small = _thin("sans", small.size * (right - left) / reach)
        reach = max(_spread(note, small)[1] for note in notes)
    tall = len(rows) * 1.4 * font.size + (1 + 1.6 * len(notes)) * small.size * bool(notes)
    x0 = left + (right - left - max(block, reach)) / 2
    y0 = top + (bottom - top - tall) / 2
    ink = Image.new("L", (width, height))
    draw = ImageDraw.Draw(ink)
    order = np.zeros((height, width), np.float32)
    total, done = sum(len(row) for row in rows), 0
    columns = np.arange(width)
    for i, (row, spots, wide) in enumerate(lines):
        y = y0 + (i + .5) * 1.4 * font.size
        for ch, x in zip(row, spots):
            draw.text((x0 + x, y), ch, 255, font=font, anchor="lm")
        begin = 0 if i == 0 else int(y - .7 * font.size)
        order[max(0, begin):] = np.interp(columns, [x0, x0 + wide], [done / total, (done + len(row)) / total]) * .8
        done += len(row)
    if credit:
        y = y0 + len(rows) * 1.4 * font.size + .5 * small.size
        thick = max(1, round(height / 720))
        draw.rectangle((x0, y, x0 + block, y + thick - 1), fill=150)
        for i, note in enumerate(notes):
            for ch, x in zip(note, _spread(note, small)[0]):
                draw.text((x0 + x, y + (1.5 + 1.6 * i) * small.size), ch, 225, font=small, anchor="lm")
        order[int(y - .2 * small.size):] = 1
    ink = np.asarray(ink)
    glow = [cv2.GaussianBlur(np.float32(ink), (0, 0), s * height) for s in (.006, .07)]
    shade = [np.uint8(np.clip(g * k, 0, 255)) for g, k in zip(glow, (1.3, 255 / max(1.0, float(glow[1].max()))))]
    # The shadow follows a softened order, so it never shows the edge between two rows.
    return np.dstack([ink, *shade]), np.uint8(np.dstack([order, cv2.GaussianBlur(order, (0, 0), .05 * height)]) * 255)


def create_renderer(paths, name, credit, seconds, width=1920, marks=None, colour=None):
    ctx = moderngl.create_standalone_context(require=330)
    try:
        return _setup(ctx, paths, name, credit, seconds, width, marks, colour), ctx
    except Exception:
        ctx.release()
        raise


def _setup(ctx, paths, name, credit, seconds, width, marks, colour):
    height = width * 9 // 16
    prog = ctx.program(vertex_shader=(ART / "quad.vert").read_text(encoding="utf-8-sig"),
                       fragment_shader=(ART / "quiet.frag").read_text(encoding="utf-8-sig"))
    palette.apply(colour, prog)
    target = ctx.simple_framebuffer((width, height), components=3)
    target.use()
    quad = ctx.vertex_array(prog, [])
    for unit, key in enumerate(("from", "to", "ink", "order")):
        prog[key].value = unit
    starts, picks = plan(seconds, len(paths))
    last = len(starts) - 1
    shots = []
    for i, pick in enumerate(picks):
        subject = subject_of(paths[pick], marks)
        # The final shot opens up to exactly the framing with which the MV begins.
        box, seen = framed(paths[pick], subject, centred=i == last)
        views = [_inside(seen.x, seen.y, .9), (.5, .5, 1.0)] if i == last else moves(i, seen)
        shots.append((paths[pick], box, views))
        if i == last:
            ink, order = lettering(name, credit, place(seen), width, height)

    def texture(data):
        tex = ctx.texture((data.shape[1], data.shape[0]), data.shape[2] if data.ndim == 3 else 1,
                          data.tobytes(), alignment=1)
        tex.repeat_x = tex.repeat_y = False
        tex.build_mipmaps()
        return tex

    @lru_cache(maxsize=3)
    def picture(path, box):
        with Image.open(path) as image:
            rgb = ImageOps.exif_transpose(image).convert("RGB")
            size = (960, 540) if width <= 960 else (2688, 1512) if rgb.width >= 2400 else (1920, 1080)
            return texture(np.asarray(rgb.resize(size, Image.Resampling.LANCZOS, box=box)))

    texture(ink).use(2)
    texture(order).use(3)
    ends = starts[1:] + [seconds]
    cross = min([1.8] + [.4 * (b - a) for a, b in zip(starts, ends)])
    long = seconds - starts[-1]
    begin = starts[-1] + min(1.1, .16 * long)
    span = min(.15 * len(name) + .5, .22 * long)

    def pose(i, t):
        path, box, (a, b) = shots[i]
        begins = starts[i] - (cross / 2 if i else 0)
        finish = ends[i] + (cross / 2 if i < last else 0)
        p = min(1, max(0, (t - begins) / max(1e-6, finish - begins)))
        if i == last:
            p = 1 - (1 - p) ** 2  # Comes to rest before the MV takes over.
        return picture(path, box), tuple(m + (n - m) * p for m, n in zip(a, b))

    def render(t, over=None):
        t = min(max(0.0, t), seconds)
        i = max(0, bisect_right(starts, t) - 1)
        first, second, mixed = i, i, 0.0
        if i and t < starts[i] + cross / 2:
            first, mixed = i - 1, .5 + (t - starts[i]) / cross
        elif i < last and t > ends[i] - cross / 2:
            second, mixed = i + 1, .5 + (t - ends[i]) / cross
        for unit, key, shot in ((0, "camA", first), (1, "camB", second)):
            still, camera = pose(shot, t)
            still.use(unit)
            prog[key].value = camera
        prog["blend"].value = _smooth(mixed)
        prog["lit"].value = _smooth((t + .02) / min(1.2, .2 * seconds + .01))
        # Short openings keep the same order of events in less time.
        prog["clock"].value = (t - begin) / min(1.0, long / 4)
        prog["span"].value = span / min(1.0, long / 4)
        prog["leave"].value = 1 - _smooth((t - (seconds - min(1.0, .18 * long))) / (min(1.0, .18 * long) * .9))
        quad.render(vertices=3)
        if over:
            over()
        return target.read(components=3, alignment=1)

    return render


def _smooth(x):
    x = max(0, min(1, x))
    return x * x * (3 - 2 * x)
