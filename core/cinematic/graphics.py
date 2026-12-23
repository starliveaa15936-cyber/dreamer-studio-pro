"""Draw a 15-second timeline with a private OpenGL context in the worker process."""

import math
from math import cos, sin

import cv2 as cv
import moderngl as gl
import numpy as np
from PIL import Image, ImageOps

from .lettering import ART, bitmap, build


def create_renderer(paths, song_name, width=1920, original=False):
    try:
        ctx = gl.create_standalone_context(require=330)
    except Exception as exc:
        raise RuntimeError(
            f"無法初始化 OpenGL 3.3 GPU 環境，請確認顯示卡驅動程式支援 OpenGL 3.3（{exc}）"
        ) from exc
    print(ctx.info["GL_RENDERER"], flush=True)
    W = width
    H = W * 9 // 16
    SZ = W, H

    def shader(f):
        return (ART / f).read_text(encoding="utf-8-sig")

    def prog(vert, frag):
        return ctx.program(
            vertex_shader=shader(vert + ".vert"), fragment_shader=shader(frag + ".frag")
        )

    def setu(p, **kw):
        for k, v in kw.items():
            if k in p:
                p[k].value = v

    def arr_texture(key, unit):
        a = gilt_data if key == "gilt" else bitmap("smoke.png")
        tex = ctx.texture((a.shape[1], a.shape[0]), 4, a)
        tex.build_mipmaps()
        tex.use(unit)
        return tex

    front = prog("title", "title")
    back = prog("quad", "back")
    gilt_data, mesh, origin = build(song_name)
    center = (mesh[:, :2].min(axis=0) + mesh[:, :2].max(axis=0)) * 0.5
    _gilt = arr_texture("gilt", 1)
    _fog = arr_texture("smoke", 2)
    vbo = ctx.buffer(mesh)
    logo = ctx.vertex_array(front, [(vbo, "3f 2f", "pos", "norm")])
    bg = ctx.vertex_array(back, [])
    setu(front, res=SZ, shots=0, gilt=1)
    setu(back, fog=2)
    slots = (
        [19]
        if len(paths) == 1
        else np.linspace(0, 19, len(paths)).round().astype(int).tolist()
    )
    tw, th = (2688, 1512) if width >= 2560 else (1920, 1080) if width > 960 else (960, 540)
    shots = ctx.texture_array((tw, th, 20), 3)
    for i, path in zip(slots, paths):
        with Image.open(path) as image:
            rgb = ImageOps.exif_transpose(image).convert("RGB")
            a = np.asarray(ImageOps.fit(rgb, (tw, th), method=Image.Resampling.LANCZOS))
        # mild print contrast, protect highlights
        lut = np.arange(256, dtype="f") / 255.0
        lut = np.clip(lut * 1.17 - 0.036 + 0.015 * np.sin(lut * np.pi), 0, 1) ** 0.95
        a = cv.LUT(a, np.uint8(lut * 255))
        shots.write(a, viewport=(0, 0, i, tw, th, 1))
    shots.build_mipmaps()
    shots.repeat_x = False
    shots.repeat_y = False
    shots.use(0)

    def fbo(size, depth=False, dtype="f1"):
        a = ctx.texture(size, 4, dtype=dtype)
        a.repeat_x = a.repeat_y = False
        return ctx.framebuffer([a], ctx.depth_renderbuffer(size) if depth else None)

    raw = fbo(SZ, True)

    def clamp(x):
        return max(0, min(x, 1))

    def camera(t):
        d = max(0, t - 8.36) * 0.734
        k = 1.0 - math.exp(-0.78 * d**2.2)
        z = origin[2] + 3910 * (1 - math.exp(-0.38 * d**2.8)) + max(d - 2.0, 0) * 34.0
        # Keep the angled close-up, then settle before the title hold.
        u = max(0.0, min(1.0, (t - 9.55) / (11.35 - 9.55)))
        remaining = 1.0 - u * u * (3.0 - 2.0 * u)
        pitch = (0.31 * (1.0 - k) + 0.155) * remaining
        yaw = (0.915 * (1.0 - k) - 0.108) * remaining
        roll = (-0.30 * (1.0 - k) - 0.032 + 0.005 * d) * remaining

        def R(u):
            return np.array([[cos(u), -sin(u), 0], [sin(u), cos(u), 0], [0, 0, 1]])

        M = R(roll) @ np.roll(R(yaw), -1, (0, 1)) @ np.roll(R(pitch), 1, (0, 1))
        return (
            (origin[0] * (1 - k) + 1156 * k) * remaining + center[0] * (1 - remaining),
            (origin[1] * (1 - k) + 553 * k) * remaining + center[1] * (1 - remaining),
            z,
        ), M.T.astype("f")

    def title(t):
        raw.use()
        raw.clear(depth=1.0)
        setu(back, t=t)
        bg.render(vertices=3)
        ctx.enable(gl.DEPTH_TEST)
        cam, rotation = camera(t)
        setu(front, cam=cam, t=t)
        front["rot"].write(rotation.tobytes())
        logo.render()
        ctx.disable(gl.DEPTH_TEST)

    frames = np.array(
        [
            0,
            32,
            49,
            69,
            80,
            93,
            105,
            115,
            125,
            134,
            146,
            163,
            171,
            180,
            188,
            202,
            210,
            217,
            224,
            231,
            251,
        ]
    )
    # x,y,scale,roll
    poses = [
        (0.48, 0.46, 1.2, 0.012),
        (0.48, 0.59, 1.43, -0.073),
        (0.64, 0.42, 1.36, 0.05),
        (0.459, 0.54, 1.23, -0.11),
        (0.522, 0.546, 1.29, 0.041),
        (0.469, 0.472, 1.32, -0.056),
        (0.495, 0.36, 1.5, 0.073),
        (0.59, 0.53, 1.29, -0.077),
        (0.46, 0.475, 1.24, 0.073),
        (0.463, 0.506, 1.18, -0.059),
        (0.61, 0.626, 1.49, 0.102),
        (0.506, 0.491, 1.22, -0.09),
        (0.492, 0.415, 1.26, 0.06),
        (0.474, 0.51, 1.3, -0.079),
        (0.526, 0.47, 1.41, 0.033),
        (0.491, 0.605, 1.36, -0.082),
        (0.513, 0.539, 1.29, 0.076),
        (0.66, 0.452, 1.47, -0.036),
        (0.502, 0.46, 1.045, 0.049),
        (0.686, 0.476, 1.69, -0.036),
    ]
    motions = [
        (0, 0, 0, -0.027),
        (0.068, 0.085, -0.18, 0.075),
        (-0.076, 0.024, -0.21, -0.096),
        (-0.064, 0.047, 0.094, 0.096),
        (0, 0.056, 0.25, -0.06),
        (-0.088, 0.101, -0.15, 0.14),
        (0.063, -0.012, 0.24, -0.18),
        (0.123, 0.016, -0.29, 0.11),
        (0.057, -0.016, -0.23, -0.11),
        (-0.046, 0.014, 0.11, 0.128),
        (0.089, 0, 0.27, -0.13),
        (0.068, 0.075, -0.19, 0.15),
        (-0.046, 0.005, -0.05, -0.047),
        (0.08, 0.096, 0.29, 0.14),
        (0.001, 0.09, 0.013, -0.07),
        (0.045, -0.063, -0.17, 0.15),
        (0.042, 0.069, -0.095, -0.133),
        (0.058, -0.012, 0.21, 0.11),
        (0.075, 0.045, -0.12, -0.175),
        (0.0, 0.0, 0.0, 0.048),
    ]
    turns = [7, 6, 5, 5, 5, 4, 4, 4, 3.8, 4.6, 5.5, 4, 4, 4, 4, 4, 3.5, 3.5, 3.8]
    angles = [
        0.24,
        -0.48,
        1.34,
        0.26,
        -0.17,
        0.39,
        -0.47,
        -1.29,
        0.21,
        -0.43,
        0.32,
        -0.45,
        1.26,
        -0.3,
        0.22,
        -0.37,
        0.43,
        -0.41,
        0.25,
    ]
    comic = prog("quad", "comic")
    panel = ctx.vertex_array(comic, [])
    if not original:
        poses = [(0.5, 0.5, 1.23, p[3]) for p in poses]
        poses[19] = (0.5, 0.5, 1.42, -0.036)
    # Keep the final reflection in slot 19 even for short sets.
    edges = [0] + [int(frames[j]) for j in slots[1:]] + [251]
    if 1 < len(slots) < 20:
        # A small image set needs time on its final photo before the pull-back.
        edges = np.linspace(0, 251, len(slots) + 1).round().astype(int).tolist()
        for i, slot in enumerate(slots[:-1]):
            turns[slot] = min(26, max(turns[slot], (edges[i + 1] - edges[i]) * 0.26))
    cuts = [(0, 251)] * 20
    for j, slot in enumerate(slots):
        cuts[slot] = (edges[j], edges[j + 1])
    setu(
        comic, shots=0, fog=2, poses=poses, moves=motions, cuts=cuts, original=original
    )

    def scene(t):
        if t >= 8.36:
            title(t)
            return
        f = t * 30
        j = max(
            0, min(len(slots) - 1, np.searchsorted(edges, f + 0.42, side="right") - 1)
        )
        i = slots[j]
        raw.use()
        u = 0 if i == 19 else clamp(1.0 - (edges[j + 1] - 0.42 - f) / turns[i])
        ang = angles[min(18, i)]
        setu(
            comic,
            idx=i,
            nextId=slots[min(len(slots) - 1, j + 1)],
            turn=u,
            t=t,
            axis=(cos(ang), sin(ang)),
        )
        panel.render(vertices=3)

    drift = prog("drift", "drift")
    dust = ctx.vertex_array(
        drift,
        [
            (
                ctx.buffer(np.random.default_rng(18).random((760, 4)).astype("f")),
                "4f /i",
                "seed",
            )
        ],
    )
    add = prog("quad", "add")
    acc = ctx.vertex_array(add, [])
    bloom = prog("quad", "bloom")
    blur = ctx.vertex_array(bloom, [])
    grade = prog("quad", "print")
    film = ctx.vertex_array(grade, [])
    normal = raw
    msaa = ctx.framebuffer(
        [ctx.renderbuffer(SZ, 4, samples=4)], ctx.depth_renderbuffer(SZ, samples=4)
    )
    accum = fbo(SZ, False, "f2")
    glow = fbo((W // 4, H // 4), False, "f2")
    wide = fbo((W // 16, H // 16), False, "f2")
    finish = fbo(SZ)
    setu(add, source=3)
    setu(bloom, source=3)
    setu(grade, source=3, glow=4, wide=5)
    ctx.blend_func = gl.ONE, gl.ONE

    def flare(t):
        if original and 4.85 < t < 5.45:
            return (0.554, 0.664), 0.84 * math.exp(-(((t - 4.95) * 8) ** 2))
        if t < 10.7:
            return (0, 0), 0.0
        cam, r = camera(t)
        lights = [
            (11.56, 466, 288, 0.87),
            (12.25, 996, 351, 0.63),
            (12.73, 1746, 112, 0.83),
            (12.97, 1928, 259, 0.58),
            (13.14, 2227, 285, 0.57),
        ]
        at, x, y, m = min(lights, key=lambda l: abs(l[0] - t))
        a, b, z = r.T @ np.array([x - cam[0], y - cam[1], 0])
        return (
            0.5 + 1.14 * a / (cam[2] * 1.14 - z),
            0.5 + 2.02666667 * b / (cam[2] * 1.14 - z),
        ), m * math.exp(-(((at - t) * 14) ** 2))

    def draw(t):
        nonlocal raw
        turning = any(
            b - l - 0.7 < t * 30 < b + 0.1
            for l, b in zip([turns[i] for i in slots[:-1]], edges[1:])
        )
        if turning:
            N, shutter = 12, 0.46
        elif 8.56 < t < 10.98:
            N, shutter = 8, 0.45
        elif t < 8.56:
            N, shutter = 4, 0.45
        else:
            N, shutter = 2, 0.44
        accum.use()
        accum.clear()
        for j in range(N):
            u = t + ((j + 0.5) / N - 0.5) * shutter / 30.0
            raw = msaa if u >= 8.36 else normal
            scene(u)
            if raw is msaa:
                ctx.copy_framebuffer(normal, msaa)
            normal.color_attachments[0].use(3)
            accum.use()
            ctx.enable(gl.BLEND)
            setu(add, weight=1.0 / N)
            acc.render(vertices=3)
            ctx.disable(gl.BLEND)
        if (
            original and (0.0 < t < 1.44 or 2.65 < t < 3.0 or 4.17 < t < 5.32)
        ) or t >= 8.41:
            ctx.enable(gl.BLEND)
            setu(drift, t=t)
            dust.render(vertices=3, instances=600 if t > 8.4 else 225)
            ctx.disable(gl.BLEND)
        for target, source, v, s in [(glow, accum, 0.57, 1.55), (wide, glow, 0.0, 5.0)]:
            target.use()
            source.color_attachments[0].use(3)
            setu(bloom, stepSize=(s / W, s / H), threshold=v)
            blur.render(vertices=3)
        finish.use()
        for i, b in enumerate((accum, glow, wide)):
            b.color_attachments[0].use(3 + i)
        where, en = flare(t)
        setu(grade, t=t, star=where, energy=en)
        film.render(vertices=3)
        return finish

    def render(t):
        _gilt.use(1)
        _fog.use(2)
        return draw(t).read(components=3)

    return render, ctx
