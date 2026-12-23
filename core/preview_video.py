"""Fast frame access for the live preview. Exports never use this module or its proxies."""

import atexit
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time

import numpy as np
from PIL import Image

from core import hdr
from core.bt709 import TAG_BT709
from core.logging_utils import get_logger

logger = get_logger("preview_video")

SHORT_SIDE = 720
MAX_SECONDS = 30 * 60
MAX_CACHE_BYTES = 5 * 2 ** 30
MIN_FREE_BYTES = 5 * 2 ** 30
MAX_AGE_SECONDS = 30 * 24 * 3600


def _needs_proxy(video, seconds):
    return min(video.width, video.height) > SHORT_SIDE and seconds <= MAX_SECONDS


class _Source:
    """One open file. Keeps decoding forwards and seeks only when that is shorter."""

    def __init__(self, path, size, forward_limit, alpha=False):
        self.path, self.size, self.forward_limit = str(path), size, forward_limit
        self.alpha, self.stamp = alpha, None
        self._open()

    def _open(self):
        import av

        self.errors = av.error.FFmpegError
        self.container = av.open(self.path)
        try:
            self.stream = self.container.streams.video[0]
            self.stream.thread_type = "AUTO"
            # FFmpeg's own VP8/VP9 decoders drop transparency; libvpx keeps it.
            codec = self.stream.codec_context.name
            self.vpx = None
            if self.alpha and codec in ("vp8", "vp9") and self.stream.metadata.get("alpha_mode") == "1":
                self.vpx = "libvpx" if codec == "vp8" else "libvpx-vp9"
            clear = self.vpx or any(part.is_alpha for part in self.stream.codec_context.format.components)
            self.pixels = "rgba" if self.alpha and clear else "rgb24"
            self.hdr = hdr.stream_curve(self.stream.codec_context)
            self.offset = (self.container.start_time or 0) / 1_000_000
            self.duration = (self.container.duration or 0) / 1_000_000
            self._start_decoding()
            if self.frame is None:
                raise ValueError("no decodable video frame")
            self.first = self._time(self.frame)
        except Exception:
            self.container.close()
            raise

    def _start_decoding(self):
        self.frame = self.following = None
        self.frames = self._decode_vpx() if self.vpx else self.container.decode(self.stream)
        self._advance()
        self._advance()

    def _decode_vpx(self):
        import av

        decoder = av.CodecContext.create(self.vpx, "r")
        for packet in self.container.demux(self.stream):
            yield from decoder.decode(packet)

    def _time(self, frame):
        if frame.time is None:
            raise ValueError("video has no timestamps")
        return frame.time - self.offset

    def _advance(self):
        self.frame = self.following or self.frame
        try:
            self.following = next(self.frames, None)
        except self.errors:
            self.following = None  # a damaged tail: hold the last good frame

    def _seek(self, t):
        # Some files index keyframes slightly late. Step back until the frame is not after `t`.
        for back in (0, 1, 5):
            position = max(self.first, t - back) + self.offset
            try:
                self.container.seek(int(position / self.stream.time_base), stream=self.stream)
            except self.errors:
                break
            self._start_decoding()
            if self.frame is not None and self._time(self.frame) <= t:
                return
        self.container.close()  # no usable index: decode from the beginning
        self._open()

    def read(self, t):
        t = max(self.first, float(t) + 0.001)
        now = self._time(self.frame)
        if t < now or (t > now + self.forward_limit and self.following is not None):
            self._seek(t)
        while self.following is not None and self._time(self.following) <= t:
            self._advance()
        self.stamp = self.frame.pts
        return self._to_rgb(self.frame)

    def _to_rgb(self, frame):
        turn = int(getattr(frame, "rotation", 0) or 0) % 360
        w, h = (frame.height, frame.width) if turn in (90, 270) else (frame.width, frame.height)
        out_w, out_h = self.size
        if out_w:
            out_h = max(2, round(h * out_w / w))
        else:
            out_w = max(2, round(w * out_h / h))
        if turn in (90, 270):
            out_w, out_h = out_h, out_w
        rgb = frame.reformat(width=out_w, height=out_h, format=self.pixels, interpolation="FAST_BILINEAR").to_ndarray()
        look = hdr.table(self.hdr) if self.hdr and self.pixels == "rgb24" else None
        if look is not None:
            rgb = np.asarray(Image.fromarray(np.ascontiguousarray(rgb)).filter(look))
        return np.ascontiguousarray(np.rot90(rgb, turn // 90)) if turn else rgb

    def close(self):
        self.frame = self.following = self.frames = None
        self.container.close()


class PreviewClip:
    """Same small interface as a MoviePy clip: duration, get_frame(t), close()."""

    def __init__(self, path, size, alpha=False):
        self.path, self.size = path, size
        self.source = _Source(path, size, forward_limit=4.0, alpha=alpha)
        # Loops are timed against the original, whose sound may outlast its picture.
        self.duration = round(self.source.duration, 2) or 1.0
        self.on_proxy = False
        if self.source.pixels == "rgb24" and _needs_proxy(self.source.stream, self.duration):  # proxies have no alpha
            proxies.request(path)
        else:
            self.on_proxy = None  # already light enough

    def _switch_to_proxy(self):
        ready = proxies.ready(self.path)
        if not ready:
            return
        try:
            source = _Source(ready, self.size, forward_limit=0.5)
        except Exception:
            logger.warning("預覽代理檔無法讀取，繼續使用原片：%s", ready, exc_info=True)
            proxies.discard(self.path)
            self.on_proxy = None
            return
        self.source.close()
        self.source, self.on_proxy = source, True

    def get_frame(self, t):
        if self.on_proxy is False:
            self._switch_to_proxy()
        return self.source.read(t)

    def close(self):
        self.source.close()


class ProxyStore:
    """Builds small, densely keyed copies one at a time, at low priority."""

    def __init__(self, folder=None):
        self.folder = Path(folder or Path(tempfile.gettempdir(), "dreamer_preview_proxies"))
        self.busy = lambda: False  # the studio holds new work while it renders
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._queue, self._ready, self._failed = [], {}, set()
        self._worker = self._process = None
        self._stopped = False

    def _target(self, path):
        info = os.stat(path)
        key = f"2|{os.path.normcase(os.path.abspath(path))}|{info.st_size}|{info.st_mtime_ns}"
        return self.folder / (hashlib.sha1(key.encode("utf-8", "replace")).hexdigest()[:20] + ".mp4")

    def ready(self, path):
        with self._lock:
            return self._ready.get(path)

    def discard(self, path):
        with self._lock:
            target = self._ready.pop(path, None)
            self._failed.add(path)
        if target:
            Path(target).unlink(missing_ok=True)

    def request(self, path):
        try:
            target = self._target(path)
            exists = target.is_file()
            if exists:
                os.utime(target)  # keeps recently used copies out of the clean-up
        except OSError:
            return
        with self._lock:
            if exists and path not in self._failed:
                self._ready[path] = str(target)
                return
            self._ready.pop(path, None)  # the source file was replaced
            if self._stopped or path in self._failed or path in self._queue:
                return
            self._queue.append(path)
            if self._worker is None:
                self._worker = threading.Thread(target=self._run, name="dreamer-preview-proxy", daemon=True)
                self._worker.start()
        self._wake.set()

    def _run(self):
        self.clean()
        while not self._stopped:
            with self._lock:
                path = self._queue[0] if self._queue else None
            if path is None or self.busy():
                self._wake.wait(1.0 if path else None)
                self._wake.clear()
                continue
            target = None
            try:
                target = self._build(path)
            except Exception:
                if not self._stopped:
                    logger.warning("預覽代理檔建立失敗，繼續使用原片預覽：%s", path, exc_info=True)
            with self._lock:
                self._queue.remove(path)
                if target:
                    self._ready[path] = str(target)
                else:
                    self._failed.add(path)

    def _build(self, path):
        import av
        from lyrics_aligner import get_ffmpeg_exe

        with av.open(path) as source:
            if not _needs_proxy(source.streams.video[0], (source.duration or 0) / 1_000_000):
                return None
            curve = hdr.stream_curve(source.streams.video[0].codec_context)
        repair = hdr.working_filter(path, curve) if curve else ""
        target = self._target(path)
        if target.is_file():
            return target
        self.folder.mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(self.folder).free < MIN_FREE_BYTES:
            logger.info("磁碟空間不足，略過預覽代理檔：%s", path)
            return None
        part = target.with_name(f"{target.stem}.{os.getpid()}.part.mp4")
        threads = str(max(1, (os.cpu_count() or 2) // 2))
        command = [
            get_ffmpeg_exe(), "-v", "error", "-nostdin", "-y", "-threads", threads, "-i", path, "-map", "0:v:0", "-an",
            "-vf", f"scale='if(gt(iw,ih),-2,{SHORT_SIDE})':'if(gt(iw,ih),{SHORT_SIDE},-2)':flags=fast_bilinear,"
            + (f"{repair},{TAG_BT709}" if repair else "format=yuv420p"),
            "-fps_mode", "passthrough", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "22", "-g", "10",
            "-threads", threads, str(part)]
        try:
            with self._lock:
                if self._stopped:
                    return None
                self._process = subprocess.Popen(
                    command, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                    creationflags=0x08000000 | 0x00004000 if os.name == "nt" else 0)  # no window, below normal priority
            error = self._process.communicate()[1]
            if self._process.returncode:
                raise RuntimeError(error.decode("utf-8", "replace")[-500:])
            os.replace(part, target)
            return target
        finally:
            self._process = None
            part.unlink(missing_ok=True)

    def clean(self):
        """Drop abandoned parts, copies unused for a month, then the oldest above the size limit."""
        try:
            files = sorted(((f, f.stat()) for f in self.folder.glob("*.mp4")), key=lambda x: -x[1].st_mtime)
        except OSError:
            return
        total = 0
        for file, info in files:
            total += info.st_size
            age = time.time() - info.st_mtime
            limit = 24 * 3600 if file.name.endswith(".part.mp4") else MAX_AGE_SECONDS
            if age > limit or total > MAX_CACHE_BYTES:
                try:
                    file.unlink()
                except OSError:
                    pass  # another studio window is using it

    def stop(self):
        with self._lock:
            self._stopped = True
            process = self._process
        self._wake.set()
        if process is not None:
            try:
                process.kill()
            except OSError:
                pass
        if self._worker is not None:
            self._worker.join(3)


proxies = ProxyStore()
atexit.register(lambda: proxies.stop())
