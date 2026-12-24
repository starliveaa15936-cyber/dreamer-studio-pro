"""Shows the opener in the live preview: built small in the background, exact in timing."""

import hashlib
import os
import tempfile
import threading
from pathlib import Path

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from core.cinematic.prelude import (dissolves, frames_before_lyrics, images_for, prepare, return_fade_frames,
                                    style_options)
from core.config import normalize_aspect_key, parse_fps_value
from core.logging_utils import get_logger
from mv_renderer import get_canvas_size

logger = get_logger("prelude_preview")
KEEP = 12


class PreludePreview(QObject):
    built = pyqtSignal(str, str)  # key, error

    def __init__(self, studio, folder=None):
        super().__init__(studio)
        self.studio = studio
        self.folder = Path(folder or Path(tempfile.gettempdir(), "dreamer_prelude_previews"))
        self.key = self._waiting = ""
        self.reader = None
        self.dissolves, self._tail = False, None
        self.start = self.fps = self.count = self.fade = 0
        self.cancel = threading.Event()
        self.built.connect(self._on_built)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.timer.start(700)

    def _spec(self):
        """Everything the export would use, reduced to one key."""
        w = self.studio
        subs, _ = w._get_cached_subtitles()
        start, end = w._get_main_trim_range()
        cfg = w._prelude_settings()
        cfg["fps"] = parse_fps_value(w.cb_fps.currentText(), 30)
        cfg["aspect_ratio"] = normalize_aspect_key(w.cb_aspect.currentText())
        cfg["width"], cfg["height"] = (side // 4 * 2 for side in get_canvas_size(cfg["aspect_ratio"]))
        cfg["storyboard_items"] = [dict(s) for s in w.storyboard_items]
        cfg["storyboard_paths"] = list(w.storyboard_paths)
        end = end or w.audio_duration or None
        count = frames_before_lyrics(subs, cfg["prelude_gap"], cfg["fps"], start, end)
        if not count:
            return None
        audio, visual = w.ent_audio.text().strip(), w.ent_visual.text().strip()
        title = w.ent_song_title.text().strip()

        def stamp(path):
            info = os.stat(path)
            return str(path), info.st_size, info.st_mtime_ns

        parts = [3, cfg["prelude_style"], count, cfg["fps"], cfg["width"], cfg["height"], title or Path(audio).stem,
                 [stamp(p) for p in images_for(cfg, audio, visual)]]
        options = style_options(cfg, audio, start)
        parts += [sorted(options.get("marks", {}).items()), options.get("credit")]
        parts += [options[key] for key in ("colour", "weather") if key in options]
        if "audio" in options and os.path.isfile(audio):
            parts += [stamp(audio), start]
        key = hashlib.sha1(repr(parts).encode()).hexdigest()[:20]
        return key, count, start, cfg, (audio, visual, title, list(subs), start, end)

    def _reset(self):
        self.cancel.set()
        self.key = ""
        if self.reader is not None:
            self.reader.close()
            self.reader = None
            self.studio.update_live_preview()

    def _say(self, text):
        self.studio.prelude_state.setText(text)
        self.studio.prelude_state.setVisible(bool(text))

    def poll(self):
        w = self.studio
        if not w.sw_prelude.isChecked():
            if self.key:
                self._reset()
            self._waiting = ""
            self._say("")
            return
        if w.is_rendering or w.is_aligning:
            if self.reader is None and self.key:
                self._reset()  # The export needs the GPU; build again afterwards.
            return
        try:
            spec = self._spec()
        except (ValueError, OSError) as exc:
            self._reset()
            self._say(f"即時預覽：{exc}")
            return
        if spec is None:
            self._reset()
            self._say("")
            return
        key, count, start, cfg, args = spec
        if key == self.key:
            self.start = start  # The quiet opener does not depend on the trim point.
            return
        if self.key:
            self._reset()  # Never show an opener that no longer matches the settings.
        if key != self._waiting:
            self._waiting = key  # Wait until the user stops typing or dragging.
            return
        self.key, self.count, self.start, self.fps = key, count, start, cfg["fps"]
        self.fade = return_fade_frames(cfg, self.fps)
        self.dissolves, self._tail = dissolves(cfg), None
        if self._file(key).is_file():
            self._on_built(key, "")
            return
        self._say("即時預覽：前奏製作中…")
        self.cancel = cancel = threading.Event()
        w._start_bg_thread(self._build, (key, cfg, args, cancel), "dreamer-prelude-preview")

    def _file(self, key):
        return self.folder / f"{key}.mp4"

    def _build(self, key, cfg, args, cancel):
        error = ""
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix="build-", dir=self.folder) as scratch:
                path, _ = prepare(cfg, *args, scratch, lambda *_: None, cancel, width=960, gop=12)
                if cancel.is_set():
                    return
                try:
                    os.replace(path, self._file(key))
                except PermissionError:
                    if not self._file(key).is_file():
                        raise  # Otherwise another window already made and opened the same one.
            for old in sorted(self.folder.glob("*.mp4"), key=os.path.getmtime)[:-KEEP]:
                try:
                    old.unlink(missing_ok=True)
                except PermissionError:
                    pass  # Open in another window.
        except InterruptedError:
            return
        except Exception as exc:  # noqa: BLE001 - shown beside the switch
            if cancel.is_set():
                return
            logger.warning("前奏預覽製作失敗", exc_info=True)
            error = str(exc) or type(exc).__name__
        try:
            self.built.emit(key, error)
        except RuntimeError:
            pass  # The window has closed.

    def _on_built(self, key, error):
        if key != self.key or self.reader is not None:
            return  # Outdated, or already open.
        if not error:
            from studio.preview_mixin import _AsyncPreviewVideoReader
            path = self._file(key)
            os.utime(path)
            self.reader = _AsyncPreviewVideoReader(str(path), 960, 540, on_ready=self.studio._notify_preview_frame)
            if self.reader._clip is None:
                self.reader.close()
                self.reader = None
                path.unlink(missing_ok=True)
                error = "預覽檔無法讀取"
        self._say(f"即時預覽：前奏無法製作（{error}）" if error else "即時預覽：前奏已就緒，可播放或拖曳查看。")
        self.studio.update_live_preview()

    def frame(self, t, width, height, wait):
        """(opener picture or None, brightness of the MV) at song time t."""
        if self.reader is None or not self.studio.sw_prelude.isChecked():
            return None, 1.0
        j = round((t - self.start) * self.fps)
        if j < 0:
            return None, 1.0
        if j >= self.count:
            return None, min(1.0, (j - self.count + 1) / (self.fade + self.dissolves)) if self.fade else 1.0
        if self.studio.audio_player.is_playing:
            # The reader hands over the picture asked for one tick earlier, so ask for the next one now.
            j = min(self.count - 1, j + round(.045 * self.fps))
        image, _ = self.reader.get_frame_at_bg_time((j + .2) / self.fps, width, height, is_playing=not wait)
        return image, 1.0

    def tail(self, fade, width, height):
        """The opener's last picture while the MV grows out of it, otherwise None."""
        if not self.dissolves or fade >= 1 or self.reader is None:
            return None
        if self._tail is None or self._tail.size != (width, height):
            self._tail, _ = self.reader.get_frame_at_bg_time((self.count - .8) / self.fps, width, height,
                                                             is_playing=False)
        return self._tail

    def stop(self):
        self.timer.stop()
        self.cancel.set()
        if self.reader is not None:
            self.reader.close()
            self.reader = None
