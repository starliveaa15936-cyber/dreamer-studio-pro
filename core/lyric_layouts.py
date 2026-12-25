"""Lyric layouts that place every character themselves: vertical columns, poster-size rows and a typewriter.

mv_renderer.draw_subtitle_on_overlay calls draw() for them, so the preview, the video and the menu pictures all agree.
"""

import re

from PIL import Image

LAYOUTS = ("vertical_poem", "big_type", "typewriter")
_BREAK = re.compile(r"[\s，。、；：！？,.;:!?…—～~「」『』《》〈〉“”\"()（）\[\]]+")
_CLAUSE = re.compile(r"\s*[，。、；：！？,.;:!?…—～~「」『』《》〈〉“”\"()（）\[\]]+\s*")
_WORD = re.compile(r"[A-Za-z0-9'’&+\-]+|\S")


def _units(text):
    """[(index in text, unit)]: single characters, and whole words for Latin text."""
    return [(m.start(), m.group()) for m in _WORD.finditer(text)]


def _latin(text):
    """Mostly written in words rather than in single characters."""
    letters = [c for c in text if c.isalnum()]
    return sum(c.isascii() for c in letters) * 2 > len(letters)


def _phrases(text):
    """The units between punctuation, or spaces in Chinese. The marks themselves are not drawn."""
    out, last = [], 0
    for gap in [*(_CLAUSE if _latin(text) else _BREAK).finditer(text), None]:
        end = gap.start() if gap else len(text)
        units = [(last + i, u) for i, u in _units(text[last:end])]
        if units:
            out.append(units)
        last = gap.end() if gap else end
    return out


def _split(units, most):
    """Cut a long phrase into nearly equal parts, so that no single character is left over."""
    parts = max(1, -(-len(units) // max(1, most)))
    size, extra, out, at = *divmod(len(units), parts), [], 0
    for n in range(parts):
        step = size + (n < extra)
        out.append(units[at:at + step])
        at += step
    return out


class _Pen:
    """Draws units centred on a point, remembering their pictures."""

    def __init__(self, overlay, cache, glow_rgb, glow):
        self.overlay, self.cache, self.glow_rgb, self.glow, self.box = overlay, cache, glow_rgb, glow, None

    def patch(self, text, font, rgb, turned=False):
        import mv_renderer as r

        key = ("layout", text, font.size, getattr(font, "path", ""), rgb, self.glow_rgb, self.glow, turned)
        made = self.cache.get(key) if self.cache else None
        if made is None:
            image, _, _, rects = r._render_styled_text_patch([text], font, rgb, self.glow_rgb, self.glow, stroke_width=2)
            size = (rects[0][2] - rects[0][0], rects[0][3] - rects[0][1])
            if turned:
                image, size = image.transpose(Image.Transpose.ROTATE_270), size[::-1]
            made = (image, *size)
            if self.cache:
                self.cache.put(key, made)
        return made

    def put(self, made, cx, cy, alpha):
        import mv_renderer as r

        image, w, h = made
        if alpha > .01:
            r._safe_alpha_paste(self.overlay, r._apply_alpha_scale(image, alpha), round(cx - image.width / 2), round(cy - image.height / 2))
        self.reach(cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)

    def reach(self, x1, y1, x2, y2):
        old = self.box or (x1, y1, x2, y2)
        self.box = (min(old[0], x1), min(old[1], y1), max(old[2], x2), max(old[3], y2))


def _shown(progress, index):
    """0 before a character is sung, 1 shortly after."""
    return max(0.0, min(1.0, (progress - index + .35) / .9))


def _keep(low, high, wanted, size):
    """Move a block of this size back into the picture."""
    return max(low, min(max(low, high - size), wanted))


def _vertical(pen, W, H, text, sub, font, progress, fade, dx, dy, colours):
    size = font.size * 1.3
    tall = H * (.5 if H > W else .64)
    phrases, step = _phrases(text), size * 1.16
    # A long line gets smaller characters rather than columns across the whole picture.
    for _ in range(12):
        columns = [part for phrase in phrases for part in _split(phrase, int(tall // step))]
        if len(columns) * size * 1.55 <= W * .42:
            break
        size, step = size * .9, size * .9 * 1.16
    big, wide = font.font_variant(size=round(size)), size * 1.55
    right = _keep(W * .05, W * .95, W * (.87 if W > H else .88) - len(columns) * wide + dx, len(columns) * wide) + len(columns) * wide
    reach = max(n * size * .55 + len(column) * step for n, column in enumerate(columns))
    top = _keep(H * .06, H * .94, H * (.15 if W > H else .14) + dy, reach)
    for n, column in enumerate(columns):
        x, y = right - wide * (n + .5), top + n * size * .55
        for index, unit in column:
            latin = len(unit) > 1
            made = pen.patch(unit, big, colours[0], turned=latin)
            high = made[2] + size * .3 if latin else step
            seen = _shown(progress, index)
            pen.put(made, x, y + high / 2 - (1 - seen) * size * .22, seen * fade)
            y += high
    if sub:
        small = font.font_variant(size=max(8, round(size * .42)))
        made = pen.patch(sub, small, colours[1], turned=True)
        if made[2] < H * .86:
            pen.put(made, right - wide * len(columns) - size * .35, max(H * .07 + made[2] / 2, top + made[2] / 2), fade * .85)
    return True


def _rows(text, most):
    """Rows of a poster. Short phrases share a row, long ones are divided."""
    rows = []
    for phrase in _phrases(text):
        length = sum(len(u) for _, u in phrase)
        if rows and sum(len(u) for _, u in rows[-1]) + length <= 4:
            rows[-1] += phrase
        else:
            words = any(len(u) > 1 for _, u in phrase)
            rows += _split(phrase, (3 if most > 5 else 2) if words else most)
    return rows


def _big(pen, W, H, text, sub, font, progress, fade, dx, dy, colours):
    block, tall = W * (.82 if H > W else .7), H * (.46 if H > W else .62)
    rows, fonts, heights = _rows(text, 5 if H > W else 7), [], []
    gap = lambda f: f.size * .22

    def width(row, f):
        latin = any(len(u) > 1 for _, u in row)
        return sum(f.getlength(u) for _, u in row) + (gap(f) * (len(row) - 1) if latin else 0)

    for row in rows:
        probe = font.font_variant(size=100)
        size = max(font.size * 1.2, min(font.size * 4.4, 100 * block / max(1, width(row, probe))))
        fonts.append(size)
    total = sum(s * 1.12 for s in fonts)
    if total > tall:
        fonts = [s * tall / total for s in fonts]
    fonts = [font.font_variant(size=max(10, round(s))) for s in fonts]
    heights = [f.size * 1.12 for f in fonts]
    left = _keep(W * .04, W * .96, (W - block) / 2 + dx, block)
    y = _keep(H * .05, H * .93, H * (.44 if H > W else .48) - sum(heights) / 2 + dy, sum(heights) + (font.size * 1.3 if sub else 0))
    for n, (row, f, high) in enumerate(zip(rows, fonts, heights)):
        latin = any(len(u) > 1 for _, u in row)
        x = left
        for index, unit in row:
            advance = f.getlength(unit)
            seen = _shown(progress, index)
            made = pen.patch(unit, f, colours[2] if n % 2 else colours[0])
            pen.put(made, x + advance / 2, _baseline(f, unit, y, high) + (1 - seen) ** 2 * f.size * .35, seen * fade)
            x += advance + (gap(f) if latin else 0)
        y += high
    if sub:
        made = pen.patch(sub, _fitting(font.font_variant(size=max(8, round(font.size * .62))), sub, block), colours[1])
        pen.put(made, left + made[1] / 2, y + made[2], fade * .9)
    return True


def _fitting(font, text, most):
    wide = font.getlength(text)
    return font if wide <= most else font.font_variant(size=max(8, int(font.size * most / wide)))


def _typewriter(pen, W, H, text, sub, font, progress, fade, dx, dy, colours, t):
    from PIL import ImageDraw

    import mv_renderer as r

    most, draw = W * (.8 if H > W else .62), ImageDraw.Draw(pen.overlay)
    rows = r.wrap_text_lines(draw, text, font, int(most))
    high = font.size * 1.45
    left = _keep(W * .04, W * .96, W * (.1 if H > W else .08) + dx, most)
    y = _keep(H * .06, H * .92, H * (.6 if H > W else .74) + dy, high * len(rows) + (font.size if sub else 0))
    typed, at, cursor = int(progress), 0, None
    for row in rows:
        at = text.find(row[:1], at) if row else at
        x = left
        for i, ch in enumerate(row):
            advance = font.getlength(ch)
            if at + i < typed:
                if not ch.isspace():
                    pen.put(pen.patch(ch, font, colours[0]), x + advance / 2, _baseline(font, ch, y, high), fade)
                cursor = (x + advance, y)
            x += advance
        pen.reach(left, y, max(x, left + font.size), y + high)
        cursor = cursor or (left, y)
        at += len(row)
        y += high
    done = typed >= len(text)
    if cursor and not (done and int(t * 2) % 2):  # Blinks once everything is typed.
        x, top = cursor
        bar = Image.new("RGBA", (max(2, round(font.size * .09)), round(font.size * 1.05)), (*colours[2], round(255 * fade)))
        r._safe_alpha_paste(pen.overlay, bar, round(x + font.size * .1), round(top + (high - bar.height) / 2))
    if sub:
        made = pen.patch(sub, _fitting(font.font_variant(size=max(8, round(font.size * .6))), sub, most), colours[1])
        pen.put(made, left + made[1] / 2, y + made[2] * .7, fade * .85)
    return True


def _baseline(font, ch, top, high):
    """The middle of this character's own ink, so that commas and short letters stay on the line."""
    ascent, descent = font.getmetrics()
    _, y1, _, y2 = font.getbbox(ch)
    return top + (high - ascent - descent) / 2 + (y1 + y2) / 2


def draw(kind, overlay, W, H, t, text, sub, font, progress, fade, dx, dy, cache, glow_rgb, glow, accent, sub_rgb):
    """Draw one lyric line. Returns (x1, y1, x2, y2), or None when this layout does not suit the line."""
    if not _phrases(text) or not hasattr(font, "font_variant") or kind == "vertical_poem" and _latin(text):
        return None
    pen = _Pen(overlay, cache, glow_rgb, glow)
    colours = ((255, 255, 255), sub_rgb, accent)
    if kind == "typewriter":
        _typewriter(pen, W, H, text, sub, font, progress, fade, dx, dy, colours, t)
    else:
        {"vertical_poem": _vertical, "big_type": _big}[kind](pen, W, H, text, sub, font, progress, fade, dx, dy, colours)
    return tuple(round(v) for v in pen.box)
