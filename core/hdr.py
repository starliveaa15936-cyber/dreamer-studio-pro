"""HDR phone clips to ordinary BT.709 colour. Exports, Remotion and the preview share these filters."""

import functools
import os
import subprocess

from core.logging_utils import get_logger

logger = get_logger("hdr")

# BT.2408: ordinary white sits at 203 nits. Everything up to half of it (skin, sky, clothes)
# keeps its brightness and only highlights, up to 1000 nits, are rolled off.
_LINEAR = "t=linear:npl=203:p=bt709"
_ROLL_OFF = "format=gbrpf32le,tonemap=mobius:param=0.5:desat=0:peak=4.93,zscale=t=bt709:m=bt709:r=tv,format=yuv420p"
CURVES = {"smpte2084": "smpte2084", "arib-std-b67": "arib-std-b67"}


def curve(description):
    """The HDR transfer named in FFmpeg's stream description, 'bt2020' for wide SDR, or ''."""
    text = str(description).lower()
    for name in CURVES:
        if name in text:
            return name
    return "bt2020" if "bt2020" in text else ""


def filters(name):
    """FFmpeg filter chains to try in order."""
    if name in CURVES:
        return [f"zscale={_LINEAR},{_ROLL_OFF}",
                f"zscale=tin={CURVES[name]}:pin=2020:min=2020_ncl:rin=tv:{_LINEAR},{_ROLL_OFF}"]
    if name:
        plain = "p=bt709:t=bt709:m=bt709:r=tv,format=yuv420p"
        return [f"zscale={plain}", f"zscale=tin=2020_10:pin=2020:min=2020_ncl:rin=tv:{plain}"]
    return []


def working_filter(path, name, size="scale=320:-2"):
    """The first chain that this FFmpeg can apply to this file, or ''."""
    from lyrics_aligner import get_ffmpeg_exe

    for chain in filters(name):
        try:
            done = subprocess.run(
                [get_ffmpeg_exe(), "-v", "error", "-nostdin", "-i", path, "-map", "0:v:0", "-frames:v", "1",
                 "-vf", f"{size},{chain}", "-f", "null", "-"],
                capture_output=True, timeout=60, creationflags=0x08000000 if os.name == "nt" else 0)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if done.returncode == 0 and not done.stderr:
            return chain
    logger.warning("無法轉換 HDR 色彩，沿用原始顏色：%s", path)
    return ""


@functools.lru_cache(maxsize=32)
def _repair(path, stamp):
    from core.render_engine import probe_media_info

    name = probe_media_info(path).get("hdr_curve")
    return working_filter(path, name) if name else ""


def repair(path):
    """'chain,' to put into an FFmpeg filter list for this file, or '' for an ordinary one."""
    try:
        chain = _repair(path, os.stat(path).st_mtime_ns)
    except OSError:
        return ""
    return chain + "," if chain else ""


def stream_curve(context):
    """Like curve(), for an open PyAV video stream."""
    try:
        return {16: "smpte2084", 18: "arib-std-b67"}.get(int(context.color_trc or 0)) or (
            "bt2020" if int(context.color_primaries or 0) == 9 else "")
    except (AttributeError, TypeError, ValueError):
        return ""


@functools.lru_cache(maxsize=None)
def table(name):
    """The same conversion as a lookup table for decoded RGB pictures, or None."""
    import numpy as np
    from PIL import ImageFilter

    from lyrics_aligner import get_ffmpeg_exe

    n = 65
    steps = np.linspace(0, 65535, n).round().astype("<u2")
    b, g, r = np.meshgrid(steps, steps, steps, indexing="ij")
    grid = np.stack([r, g, b], -1).reshape(n, n * n, 3)  # Red changes fastest, as PIL expects.
    source = f"pin=2020:min=gbr:rin=pc:tin={CURVES.get(name, '2020_10')}"
    if name in CURVES:
        chain = (f"zscale={source}:{_LINEAR}:m=gbr:r=pc," + _ROLL_OFF.replace("m=bt709:r=tv", "m=gbr:r=pc")
                 .replace("yuv420p", "rgb48le"))
    else:
        chain = f"zscale={source}:p=bt709:t=bt709:m=gbr:r=pc,format=rgb48le"
    try:
        done = subprocess.run(
            [get_ffmpeg_exe(), "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb48le", "-s", f"{n * n}x{n}", "-i", "-",
             "-vf", "format=gbrp16le," + chain, "-f", "rawvideo", "-pix_fmt", "rgb48le", "-"],
            input=grid.tobytes(), capture_output=True, timeout=60, creationflags=0x08000000 if os.name == "nt" else 0)
        found = np.frombuffer(done.stdout, "<u2")
        if found.size != grid.size:
            raise ValueError(done.stderr.decode("utf-8", "replace")[-300:])
    except (OSError, ValueError, subprocess.TimeoutExpired):
        logger.warning("無法建立 HDR 預覽色彩表，沿用原始顏色", exc_info=True)
        return None
    return ImageFilter.Color3DLUT(n, (found / 65535.0).astype(np.float32))
