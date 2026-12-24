"""Rain, snow or sparks in front of any opening. They follow real time, not the clock of the beat."""

from .lettering import ART

WEATHER = {"none": "無", "rain": "雨", "snow": "雪", "sparks": "火花"}
FIRE = 1.0, .42, .1


def strength(seconds, length):
    """Comes up and is gone before the MV takes over."""
    rise, fall = min(.9, .2 * length), min(1.2, .25 * length)
    return _smooth(seconds / max(1e-6, rise)) * _smooth((length - seconds) / max(1e-6, fall))


def bars(style, t):
    """Height of the black film bars, which the weather must not cover."""
    if style == "op1":
        return .1 * (1 - _smooth((t - 24.6) / 2.5))
    if style == "op2":
        from .anime import impact_at
        return (.052 + .018 * impact_at(t)) * (1 - _smooth((t - 24.6) / 2.5))
    return 0.0


def layer(ctx, kind, size, length, colour=None):
    """paint(seconds, bar) draws over the picture that is being rendered."""
    prog = ctx.program(vertex_shader=(ART / "quad.vert").read_text(encoding="utf-8-sig"),
                       fragment_shader=(ART / "weather.frag").read_text(encoding="utf-8-sig"))
    prog["kind"].value = list(WEATHER).index(kind)
    prog["pixel"].value = 1 / size[1]
    prog["ember"].value = colour or FIRE
    quad = ctx.vertex_array(prog, [])

    def paint(seconds, bar=0.0):
        amount = strength(seconds, length)
        if amount <= 0:
            return
        prog["time"].value = seconds
        prog["amount"].value = amount
        prog["bar"].value = bar
        ctx.blend_func = ctx.ONE, ctx.ONE_MINUS_SRC_ALPHA
        ctx.enable(ctx.BLEND)
        quad.render(vertices=3)
        ctx.disable(ctx.BLEND)
        ctx.blend_func = ctx.ONE, ctx.ONE  # As the classic opening adds up its light.

    return paint


def _smooth(x):
    x = max(0, min(1, x))
    return x * x * (3 - 2 * x)
