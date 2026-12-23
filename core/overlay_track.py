"""Pictures and clips laid over the picture track, positioned in song time.

Every engine draws through OverlayTrack: the exports, the live preview and the files
handed to Remotion. A layer sits above the pictures and below all text.
"""

import math
import os
from concurrent.futures import ThreadPoolExecutor

import numpy as np
from PIL import Image, ImageChops, ImageOps

from core.logging_utils import get_logger

logger = get_logger("overlay_track")

VIDEOS = (".mp4", ".mov", ".avi", ".mkv", ".webm")
BLENDS = {"normal": "一般（保留素材透明度）", "black": "去除黑底（光效、粒子）"}
MIN_SECONDS = 0.1


def is_video(path):
    return str(path).lower().endswith(VIDEOS)


def number(item, key, default=0.0):
    value = item.get(key)
    return default if value is None else float(value)


def usable(item):
    return (isinstance(item, dict) and os.path.isfile(str(item.get("path") or ""))
            and number(item, "end_sec") - number(item, "start_sec") > 0 and number(item, "scale", 100) > 0)


def strength(item, t):
    """Opacity 0..1 at song time t, fades included."""
    start, end = number(item, "start_sec"), number(item, "end_sec")
    if not start <= t < end:
        return 0.0
    level = max(0.0, min(1.0, number(item, "opacity", 100) / 100))
    fade_in, fade_out = number(item, "fade_in"), number(item, "fade_out")
    if fade_in > 0:
        level *= min(1.0, (t - start) / fade_in)
    if fade_out > 0:
        level *= min(1.0, (end - t) / fade_out)
    return level


def source_time(item, t, duration):
    """Clips shorter than their slot repeat from the chosen start point."""
    first = max(0.0, min(number(item, "clip_in"), max(0.0, duration - 0.1)))
    return first + (t - number(item, "start_sec")) % max(0.1, duration - first)


def box(item, size, W, H):
    """left, top, width, height in canvas pixels. Position is the centre, in percent from the middle."""
    w = max(1, round(W * number(item, "scale", 100) / 100))
    h = max(1, round(size[1] * w / max(1, size[0])))
    return (round(W * (0.5 + number(item, "x") / 100) - w / 2),
            round(H * (0.5 + number(item, "y") / 100) - h / 2), w, h)


def without_black(image):
    """Turn a bright effect on black into light with transparency."""
    data = np.asarray(image.convert("RGBA"))
    light = data[..., :3].max(-1)
    gain = 255 / np.maximum(light, 1).astype(np.float32)
    out = np.empty_like(data)
    out[..., :3] = np.minimum(data[..., :3] * gain[..., None] + 0.5, 255)
    out[..., 3] = (light.astype(np.uint16) * data[..., 3] + 127) // 255
    return Image.fromarray(out)


class OverlayTrack:
    def __init__(self, items, W, H, video=None):
        """video(index, item, t) -> (image, key) replaces the exact reader, for the live preview."""
        self.W, self.H = W, H
        self.items = [item for item in items or () if usable(item)]
        self.video = video or self._exact_frame
        self._pictures, self._sources, self._failed = {}, {}, set()

    def _exact_frame(self, index, item, t):
        from core.preview_video import _Source

        path = item["path"]
        source = self._sources.pop(index, None)
        if source is None:
            busy = sum(strength(other, t) > 0 for other in self.items)
            while len(self._sources) >= max(3, busy):
                self._sources.pop(next(iter(self._sources))).close()
            width = max(2, round(self.W * number(item, "scale", 100) / 100))
            source = _Source(path, (width, None), forward_limit=4.0, alpha=True)
            if source.hdr and source.pixels == "rgb24":
                from core.render_engine import prepare_sdr_video

                plain, _ = prepare_sdr_video(path, allow_convert=False)  # The render made it beforehand.
                if plain != path:
                    source.close()
                    source = _Source(plain, (width, None), forward_limit=4.0)
        self._sources[index] = source  # Most recently used last.
        image = Image.fromarray(source.read(source_time(item, t, source.duration)))
        return image, source.stamp

    def picture(self, index, item, t):
        """(finished RGBA image, key that is equal for equal pictures), or None."""
        path = item["path"]
        if path in self._failed:
            return None
        try:
            if is_video(path):
                image, stamp = self.video(index, item, t)
                if image is None:
                    return None
            else:
                stamp = os.stat(path).st_mtime_ns
                image = None
            # One entry per item for clips, so memory stays level; stills are shared.
            slot = index if is_video(path) else path
            key = (path, stamp, item.get("blend"), number(item, "scale", 100))
            held = self._pictures.get((slot, key[2:]))
            if held and held[0] == key:
                return held[1], key
            if image is None:
                with Image.open(path) as opened:
                    image = ImageOps.exif_transpose(opened).convert("RGBA")
            _, _, w, h = box(item, image.size, self.W, self.H)
            if image.mode != "RGBA":
                image = image.convert("RGBA")
            if image.size != (w, h):
                image = image.resize((w, h), Image.LANCZOS if not is_video(path) else Image.BILINEAR)
            if item.get("blend") == "black":
                image = without_black(image)
            while len(self._pictures) >= 12:
                self._pictures.pop(next(iter(self._pictures)))
            self._pictures[(slot, key[2:])] = key, image
            return image, key
        except Exception:  # noqa: BLE001 - one unreadable file must not stop a render
            logger.warning("覆蓋素材無法讀取，已略過：%s", path, exc_info=True)
            self._failed.add(path)
            return None

    def layer(self, t, keep=None):
        """Everything visible at song time t on one transparent canvas, or None.

        keep: an L mask; the layer shows only where it is white (inside the cinema bars).
        """
        canvas = None
        for index, item in enumerate(self.items):
            level = strength(item, t)
            found = self.picture(index, item, t) if level > 0.002 else None
            if found is None:
                continue
            image = found[0]
            left, top, w, h = box(item, image.size, self.W, self.H)
            x0, y0, x1, y1 = max(0, left), max(0, top), min(self.W, left + w), min(self.H, top + h)
            if x1 <= x0 or y1 <= y0:
                continue
            if (x0, y0, x1, y1) != (left, top, left + w, top + h):
                image = image.crop((x0 - left, y0 - top, x1 - left, y1 - top))
            if level < 0.999:
                image = image.copy()
                image.putalpha(image.getchannel("A").point([round(v * level) for v in range(256)]))
            if canvas is None:
                canvas = Image.new("RGBA", (self.W, self.H), (0, 0, 0, 0))
            canvas.alpha_composite(image, (x0, y0))
        if canvas is not None and keep is not None:
            canvas.putalpha(ImageChops.multiply(canvas.getchannel("A"), keep))
        return canvas

    def close(self):
        for source in self._sources.values():
            source.close()
        self._sources.clear()
        self._pictures.clear()


def stage(items, W, H, fps, start, frames, folder, prefix, cancelled=lambda: False):
    """Write the finished pictures for Remotion. Repeated source frames are stored once."""
    track, result = OverlayTrack(items, W, H), []
    os.makedirs(folder, exist_ok=True)
    pending, count = [], 0

    def save(image, name):
        image.save(os.path.join(folder, name), quality=92, alpha_quality=100, method=1)

    try:
        with ThreadPoolExecutor(max(2, min(6, (os.cpu_count() or 4) // 2))) as pool:
            for index, item in enumerate(track.items):
                first = max(0, math.ceil((number(item, "start_sec") - start) * fps - 1e-6))
                names, order, levels, place = {}, [], [], None
                for frame in range(first, frames):
                    if cancelled():
                        raise InterruptedError("使用者已取消 Remotion 渲染。")
                    t = start + frame / fps
                    if t >= number(item, "end_sec"):
                        break
                    found = track.picture(index, item, t)
                    if found is None:
                        break
                    image, key = found
                    if key not in names:
                        name = f"{count:06d}.webp"
                        count += 1
                        pending.append(pool.submit(save, image, name))
                        if len(pending) >= 24:
                            pending.pop(0).result()
                        names[key] = len(names), f"{prefix}/{name}"
                    place = box(item, image.size, W, H)
                    order.append(names[key][0])
                    levels.append(round(strength(item, t), 4))
                if order:
                    result.append(dict(from_=first, files=[n for _, n in names.values()], order=order, levels=levels,
                                       left=place[0], top=place[1], width=place[2], height=place[3]))
            for job in pending:
                job.result()
    finally:
        track.close()
    for clip in result:
        clip["from"] = clip.pop("from_")
        if len(set(clip["levels"])) == 1:
            clip["levels"] = clip["levels"][:1]
    return result
