"""The live preview reads the right frame quickly, and never slows or changes an export."""

import os
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np

from core import preview_video
from core.preview_video import PreviewClip, ProxyStore
from core.video_reader import open_video
from tests.test_output_integrity import ffmpeg

COUNT = 50


def numbered(path, size="1920x1080", *extra):
    """Frame n is a flat grey of level 20 + 4n, so a frame can be read back from its brightness."""
    ffmpeg("-f", "lavfi", "-i", f"color=black:s={size}:r=30", "-vf",
           "geq=lum='16+(20+4*N)*219/255':cb=128:cr=128,format=yuv420p", "-c:v", "libx264", "-preset", "ultrafast", "-qp", "1",
           "-g", "250", "-bf", "2", "-frames:v", COUNT, *extra, path)
    return str(path)


def index_of(rgb):
    return round((float(rgb.mean()) - 18.5) / 4)  # RGB conversion lands one or two levels low


class PreviewVideoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.big = numbered(Path(cls.temp.name, "big.mp4"))
        cls.small = numbered(Path(cls.temp.name, "small.mp4"), "640x360")

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = ProxyStore(folder.name)
        self.addCleanup(self.store.stop)
        patcher = mock.patch.object(preview_video, "proxies", self.store)
        patcher.start()
        self.addCleanup(patcher.stop)

    def open(self, path, size=(480, None)):
        clip = PreviewClip(path, size)
        self.addCleanup(clip.close)
        return clip

    def wait(self, path):
        deadline = time.time() + 20
        while not self.store.ready(path) and path not in self.store._failed and time.time() < deadline:
            time.sleep(.02)
        return self.store.ready(path)

    def assert_frames(self, clip):
        for n in (0, 1, 2, 40, 39, 20, 21, 49, 5, 48, 0):
            self.assertEqual(index_of(clip.get_frame((n + .3) / 30)), n)
        self.assertEqual(index_of(clip.get_frame(clip.duration + 5)), COUNT - 1)

    def test_exact_frames_in_any_order_before_and_after_the_proxy(self):
        self.store.busy = lambda: True
        clip = self.open(self.big)
        self.assert_frames(clip)
        self.assertFalse(clip.on_proxy)
        self.store.busy = lambda: False
        self.assertTrue(self.wait(self.big))
        self.assert_frames(clip)
        self.assertTrue(clip.on_proxy)
        self.assertEqual(clip.get_frame(0).shape, (270, 480, 3))
        with open_video(self.big, audio=False) as export:
            self.assertEqual(clip.duration, export.duration)

    def test_proxy_is_reused_and_small_videos_get_none(self):
        self.open(self.big)
        self.assertTrue(self.wait(self.big))
        again = ProxyStore(self.store.folder)
        again.request(self.big)
        self.assertTrue(again.ready(self.big))
        self.assertIsNone(again._worker)
        self.assertIsNone(self.open(self.small).on_proxy)
        self.store.request(self.small)
        self.assertIsNone(self.wait(self.small))
        self.assertEqual(len(list(self.store.folder.iterdir())), 1)

    def test_replaced_source_does_not_use_the_old_proxy(self):
        path = numbered(Path(self.store.folder, "..", Path(self.store.folder).name + "_src.mp4"))
        self.addCleanup(lambda: Path(path).unlink(missing_ok=True))
        self.store.request(path)
        first = self.wait(path)
        self.assertTrue(first)
        os.utime(path, (1, 1))
        self.store.request(path)
        self.assertNotEqual(self.store.ready(path), first)
        self.assertNotEqual(self.wait(path), first)

    def test_broken_proxy_falls_back_to_the_original(self):
        clip = self.open(self.big)
        proxy = self.wait(self.big)
        Path(proxy).write_bytes(b"broken")
        self.assertEqual(index_of(clip.get_frame(40.3 / 30)), 40)
        self.assertFalse(Path(proxy).exists())

    def test_failed_and_stopped_builds_leave_nothing_behind(self):
        bad = Path(self.temp.name, "bad.mp4")
        bad.write_bytes(b"x" * 100)
        self.store.request(str(bad))
        self.assertIsNone(self.wait(str(bad)))
        started = threading.Event()
        popen = subprocess.Popen

        def slow(command, **kw):
            command = command[:command.index("-i")] + ["-re"] + command[command.index("-i"):]
            process = popen(command, **kw)
            started.set()
            return process

        with mock.patch("core.preview_video.subprocess.Popen", slow):
            self.store.request(self.big)
            self.assertTrue(started.wait(10))
            begin = time.time()
            self.store.stop()
        self.assertLess(time.time() - begin, 2)
        self.assertEqual(list(self.store.folder.iterdir()), [])

    def test_clean_up_limits_age_and_size(self):
        now = time.time()
        for name, age in (("new.mp4", 0), ("mid.mp4", 100), ("old.mp4", 200), ("month.mp4", 40 * 86400),
                          ("dead.1.part.mp4", 2 * 86400)):
            file = self.store.folder / name
            file.write_bytes(b"x" * 100)
            os.utime(file, (now - age, now - age))
        with mock.patch.object(preview_video, "MAX_CACHE_BYTES", 250):
            self.store.clean()
        self.assertEqual({f.name for f in self.store.folder.iterdir()}, {"new.mp4", "mid.mp4"})

    def test_rotated_phone_clip_is_upright_in_preview_and_export(self):
        path = Path(self.temp.name, "phone.mp4")
        ffmpeg("-display_rotation", "90", "-i", self.big, "-c", "copy", path)
        with open_video(str(path), audio=False) as clip:
            self.assertEqual(clip.get_frame(0).shape, (1920, 1080, 3))
        preview = self.open(str(path), (None, 480))
        self.assertEqual(preview.get_frame(0).shape, (480, 270, 3))
        self.assertTrue(self.wait(str(path)))
        self.assertEqual(preview.get_frame(0).shape, (480, 270, 3))


class ScrubbingTests(unittest.TestCase):
    def test_dragging_never_waits_for_the_decoder_and_ends_on_the_exact_frame(self):
        from studio.preview_mixin import PreviewMixin, _AsyncPreviewVideoReader

        class SlowClip:
            duration = 10.0

            def get_frame(self, t):
                time.sleep(.2)
                return np.full((90, 160, 3), int(t * 10), np.uint8)

            def close(self):
                pass

        ready = threading.Event()
        with mock.patch.object(PreviewMixin, "_open_fast_preview_clip", return_value=SlowClip()):
            reader = _AsyncPreviewVideoReader("x.mp4", 160, 90, on_ready=ready.set)
        self.addCleanup(reader.close)
        reader.get_frame_at_bg_time(0, 160, 90, is_playing=False)
        begin = time.perf_counter()
        for t in (1, 2, 3, 4, 5):
            image, _ = reader.get_frame_at_bg_time(t, 160, 90, is_playing=True)
            self.assertIsNotNone(image)
        self.assertLess(time.perf_counter() - begin, .1)
        self.assertTrue(ready.wait(2))
        exact, _ = reader.get_frame_at_bg_time(7, 160, 90, is_playing=False)
        self.assertEqual(np.asarray(exact)[0, 0, 0], 70)

    def test_studio_repaints_only_while_dragging(self):
        from PyQt6 import sip
        from PyQt6.QtWidgets import QApplication
        from studio_app import DreamerStudioWindow
        self.app = app = QApplication.instance() or QApplication([])
        win = DreamerStudioWindow()
        self.addCleanup(lambda: (win.close(), sip.delete(win)))
        with mock.patch.object(win, "update_live_preview") as repaint:
            win._notify_preview_frame()
            app.processEvents()
            repaint.assert_not_called()
            win._on_timeline_scrub_start(0)
            self.assertTrue(win._preview_reads_async())
            repaint.reset_mock()
            win._notify_preview_frame()
            app.processEvents()
            repaint.assert_called_once()
            win._on_timeline_scrub_release(0)
            self.assertFalse(win._preview_reads_async())


if __name__ == "__main__":
    unittest.main()
