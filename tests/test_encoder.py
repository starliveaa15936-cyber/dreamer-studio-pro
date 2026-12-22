import sys
import threading
import unittest
from unittest.mock import Mock, patch

from core.cinematic.encoder import run_encoder


class EncoderTests(unittest.TestCase):
    def test_blocked_write_cancel(self):
        cancel = threading.Event()

        def feed(stream):
            timer = threading.Timer(0.2, cancel.set)
            timer.start()
            stream.write(bytes(4_000_000))

        with self.assertRaises(InterruptedError):
            run_encoder([sys.executable, "-c", "import time; time.sleep(10)"],
                        cancel, "failed", feed, timeout=3)

    def test_merge_timeout(self):
        with self.assertRaises(TimeoutError):
            run_encoder([sys.executable, "-c", "import time; time.sleep(10)"],
                        None, "failed", timeout=0.2)

    def test_full_stderr(self):
        code = "import sys; sys.stderr.write('x'*500000+'end'); sys.stdin.read(); sys.exit(1)"
        with self.assertRaisesRegex(RuntimeError, "end"):
            run_encoder([sys.executable, "-c", code], None, "failed",
                        lambda stream: stream.write(bytes(500000)), timeout=5)

    def test_close_defers_cleanup(self):
        from studio_app import DreamerStudioWindow
        window, event = Mock(), Mock()
        window.cinema_dialog = None
        window._close_pending = False
        window._join_bg_threads.return_value = False
        with patch("studio_app.QTimer") as timer:
            DreamerStudioWindow.closeEvent(window, event)
            event.ignore.assert_called_once()
            timer.singleShot.assert_called_once()
            window.cancel_align_event.set.assert_called_once()
            window._release_preview_gpu_compositor.assert_not_called()
