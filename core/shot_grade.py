"""Per-shot colour: sliders and a .cube LUT, baked into one 3D table.

The shader, Pillow and the baked Remotion clips all sample the same table, so the
preview and every export engine agree by construction.
"""

import os
from functools import lru_cache

import numpy as np
from PIL import Image, ImageFilter

from core.logging_utils import get_logger

logger = get_logger("shot_grade")

SLIDERS = {
    "exposure": "曝光",
    "contrast": "對比",
    "saturation": "飽和度",
    "temperature": "色溫（冷 ↔ 暖）",
    "tint": "色調（綠 ↔ 洋紅）",
}
KEYS = (*SLIDERS, "lut", "lut_strength")
LUMA = np.array([0.2126, 0.7152, 0.0722], np.float32)
GRID, MAX_GRID, MAX_CUBE = 33, 65, 129


def grade_key(shot):
    """What the look depends on, or None when the shot is unchanged."""
    amounts = tuple(max(-100.0, min(100.0, float(shot.get(k) or 0))) for k in SLIDERS)
    path = str(shot.get("lut") or "")
    strength = shot.get("lut_strength")
    strength = 100.0 if strength is None else max(0.0, min(100.0, float(strength)))
    stamp = None
    if path and strength:
        try:
            stamp = (path, os.stat(path).st_mtime_ns, strength)
        except OSError:
            pass  # Preflight reports a missing file; the sliders still apply.
    return (amounts, stamp) if stamp or any(amounts) else None


@lru_cache(maxsize=16)
def load_cube(path, modified=0):
    """Read a 1D or 3D .cube file. Returns (values indexed [b][g][r] or [i], low, high)."""
    size, flat, rows, low, high = 0, False, [], [0.0] * 3, [1.0] * 3
    try:
        with open(path, encoding="utf-8-sig", errors="replace") as file:
            for line in file:
                words = line.split("#", 1)[0].split()
                if not words:
                    continue
                head = words[0].upper()
                if head in ("LUT_3D_SIZE", "LUT_1D_SIZE"):
                    size, flat = int(words[1]), head == "LUT_1D_SIZE"
                elif head in ("LUT_3D_INPUT_RANGE", "LUT_1D_INPUT_RANGE"):
                    low, high = [float(words[1])] * 3, [float(words[2])] * 3
                elif head == "DOMAIN_MIN":
                    low = [float(v) for v in words[1:4]]
                elif head == "DOMAIN_MAX":
                    high = [float(v) for v in words[1:4]]
                elif head[0] in "-+.0123456789":
                    rows.append([float(v) for v in words[:3]])
        data = np.array(rows, np.float32)
        limit = 65536 if flat else MAX_CUBE
        if not 2 <= size <= limit or data.shape != (size if flat else size ** 3, 3):
            raise ValueError("資料筆數與宣告的尺寸不符")
        low, high = np.array(low, np.float32), np.array(high, np.float32)
        if low.shape != (3,) or high.shape != (3,) or not np.isfinite(data).all() or not (high > low).all():
            raise ValueError("數值範圍無效")
    except (ValueError, IndexError) as exc:
        raise ValueError(f"無法使用 LUT「{os.path.basename(path)}」：{exc}") from None
    return data if flat else data.reshape(size, size, size, 3), low, high


def _sample_cube(cube, rgb):
    data, low, high = cube
    n = data.shape[0]
    at = np.clip((rgb - low) / (high - low), 0, 1) * (n - 1)
    if data.ndim == 2:
        steps = np.arange(n)
        return np.stack([np.interp(at[..., c], steps, data[:, c]) for c in range(3)], -1).astype(np.float32)
    base = np.minimum(at.astype(np.int32), n - 2)
    part = at - base
    out = np.zeros_like(rgb)
    for corner in range(8):
        step = np.array([corner & 1, corner >> 1 & 1, corner >> 2], np.int32)
        r, g, b = np.moveaxis(base + step, -1, 0)
        out += data[b, g, r] * np.prod(np.where(step, part, 1 - part), axis=-1, keepdims=True)
    return out


def _evaluate(rgb, key):
    (exposure, contrast, saturation, temperature, tint), lut = key
    warm, magenta = temperature / 100, tint / 100
    gains = np.array([1 + .28 * warm + .10 * magenta, 1 + .02 * warm - .16 * magenta,
                      1 - .32 * warm + .10 * magenta], np.float32)
    gains /= float(gains @ LUMA)  # Changing the white balance keeps the brightness.
    rgb = rgb * gains * 2 ** (exposure / 100)
    rgb = (rgb - .435) * (1 + contrast / 100 * (1 if contrast > 0 else .8)) + .435
    grey = (rgb @ LUMA)[..., None]
    rgb = np.clip(grey + (rgb - grey) * (1 + saturation / 100), 0, 1).astype(np.float32)
    if lut:
        path, modified, strength = lut
        try:
            mapped = np.clip(_sample_cube(load_cube(path, modified), rgb), 0, 1)
        except (ValueError, OSError):
            logger.warning("LUT 無法讀取，此鏡只套用調色滑桿：%s", path, exc_info=True)
        else:
            rgb = rgb + (mapped - rgb) * (strength / 100)
    return rgb


@lru_cache(maxsize=64)
def table(key):
    """The whole look as float32 [b][g][r][rgb], red changing fastest."""
    n = GRID
    if key[1]:
        try:
            n = max(GRID, min(MAX_GRID, load_cube(*key[1][:2])[0].shape[0]))
        except (ValueError, OSError):
            pass
    axis = np.linspace(0, 1, n, dtype=np.float32)
    b, g, r = np.meshgrid(axis, axis, axis, indexing="ij")
    return _evaluate(np.stack([r, g, b], -1), key)


@lru_cache(maxsize=32)
def _filter(key):
    data = table(key)
    return ImageFilter.Color3DLUT(data.shape[0], data.reshape(-1).tolist())


def apply(image, shot):
    """The look on a Pillow image. Transparency is kept."""
    key = grade_key(shot)
    if key is None:
        return image
    if image.mode not in ("RGB", "RGBA"):
        image = image.convert("RGB")
    return image.filter(_filter(key))


def _measure(rgb):
    """Average colour, spread of brightness, and colourfulness."""
    grey = rgb @ LUMA
    chroma = np.abs(rgb - grey[:, None]).mean()
    return np.array([*rgb.mean(axis=0), grey.std() * 1.2, chroma * 1.6], np.float64)


def pixels(images):
    """A small, evenly weighted sample of one shot."""
    return np.concatenate([np.asarray(im.convert("RGB").resize((48, 27), Image.BOX), np.float32).reshape(-1, 3)
                           for im in images]) / 255


def match(sample, shot, reference, reference_shot, limit=70):
    """Slider values that bring a shot's overall colour to the reference shot. A LUT stays in place."""
    ref_key = grade_key(reference_shot)
    goal = _measure(_evaluate(reference, ref_key) if ref_key else reference)
    lut = (grade_key(shot) or (None, None))[1]

    def error(x):
        # A slight pull towards zero prevents extreme values on flat or black pictures.
        return np.concatenate([_measure(_evaluate(sample, (tuple(x), lut))) - goal, x * 2e-4])

    x = np.zeros(5)
    best, damping = error(x), 1e-3
    for _ in range(25):
        slope = np.stack([(error(x + step) - best) / 2.0 for step in np.eye(5) * 2.0], 1)
        move = np.linalg.solve(slope.T @ slope + damping * np.diag((slope ** 2).sum(0) + 1e-9), -slope.T @ best)
        trial = np.clip(x + move, -limit, limit)
        result = error(trial)
        if result @ result < best @ best:
            done = np.abs(trial - x).max() < .2
            x, best, damping = trial, result, max(1e-6, damping / 4)
            if done:
                break
        else:
            damping *= 8
            if damping > 1e4:
                break
    return {name: int(round(v)) for name, v in zip(SLIDERS, x)}
