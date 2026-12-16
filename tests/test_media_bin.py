import os
import tempfile
import unittest
from PIL import Image


def dispose(window):
    from PyQt6 import sip

    window.media_bin.pool.waitForDone()
    window.close()
    sip.delete(window)


class MediaTests(unittest.TestCase):
    def test_repeat_and_restore(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication
        from studio_app import DreamerStudioWindow

        global _app
        _app = QApplication.instance() or QApplication([])
        win = DreamerStudioWindow(prompt_session=False)
        win.save_session_state = win.save_last_config = lambda: None
        self.addCleanup(dispose, win)
        with tempfile.TemporaryDirectory() as folder:
            paths = [os.path.join(folder, f"{i}.png") for i in range(3)]
            for i, path in enumerate(paths):
                Image.new("RGB", (64, 36), (i * 80, 20, 80)).save(path)
            win.load_session_state({"media_paths": paths + paths})
            win.ent_visual.clear()
            win.audio_duration = 60
            self.assertEqual(win.media_bin.paths, paths)
            win.media_bin.meta[paths[2]] = {"star": True, "folder": "Unused"}
            for i in range(10):
                win.place_media(paths[i % 2], 5 * i)
            self.assertEqual(len(win.storyboard_items), 10)
            win.perform_undo()
            self.assertEqual(len(win.storyboard_items), 9)
            win.perform_redo()
            snap = win._build_session_snapshot_dict()
            win.media_bin.reset([])
            win.load_session_state(snap)
            self.assertEqual(win.media_bin.paths, paths)
            self.assertEqual(win.storyboard_paths, paths[:2] * 5)
            self.assertEqual(
                [s for s, _, _ in win.storyboard_schedule], list(range(0, 50, 5))
            )
            win.video_lane.grab()
            from core.projects import (
                export_project_bundle_zip,
                import_project_bundle_zip,
            )

            bundle = os.path.join(folder, "portable.zip")
            res = export_project_bundle_zip({"session": snap}, bundle)
            self.assertEqual(res["asset_count"], 3)
            session = import_project_bundle_zip(bundle, os.path.join(folder, "unpack"))[
                "session"
            ]
            win.load_session_state(session)
            self.assertEqual(len(win.media_bin.paths), 3)
            self.assertTrue(win.media_bin.meta[win.media_bin.paths[2]]["star"])
            self.assertTrue(all(os.path.isfile(p) for p in win.media_bin.paths))
            self.assertEqual(win.storyboard_paths, win.media_bin.paths[:2] * 5)

    def test_shelf_and_legacy_migration(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication
        from studio_app import DreamerStudioWindow
        from studio.media_bin import thumbnail

        global _app
        _app = QApplication.instance() or QApplication([])
        w = DreamerStudioWindow(prompt_session=False)
        w.save_session_state = w.save_last_config = lambda: None
        self.addCleanup(dispose, w)
        with tempfile.TemporaryDirectory() as folder:
            import wave
            from moviepy import ColorClip

            path = os.path.join(folder, "test.jpg")
            Image.new("RGB", (48, 32), "blue").save(path)
            audio = os.path.join(folder, "tone.wav")
            with wave.open(audio, "wb") as wav:
                wav.setparams((1, 2, 8000, 0, "NONE", ""))
                wav.writeframes(bytes(16000))
            video = os.path.join(folder, "test.mp4")
            ColorClip(size=(96, 64), color=(150, 40, 20), duration=1).write_videofile(
                video, fps=10, logger=None
            )
            for f in [video, path]:
                self.assertFalse(thumbnail(f, 0).isNull())
            shelf = w.media_bin
            shelf.reset([])
            shelf.import_paths([folder, path])
            self.assertEqual(len(shelf.paths), 3)
            shelf.meta[path] = {"star": True, "folder": "夜景"}
            shelf.refresh()
            shelf.categories.setCurrentText("收藏")
            self.assertEqual(
                sum(not shelf.listing.item(i).isHidden() for i in range(3)), 1
            )
            missing = os.path.join(folder, "missing.jpg")
            w.load_session_state({"storyboard_paths": [missing, video]})
            self.assertIn(missing, shelf.paths)
            shelf.relink(missing, path)
            self.assertEqual(w.storyboard_paths, [path, video])
            for width in [1600, 1366, 1120]:
                w.resize(width, 740)
                w.show()
                _app.processEvents()
                self.assertEqual(w.width(), width)
                for i, key in enumerate(w._tab_btns):
                    w._tab_btns[key].click()
                    self.assertEqual(w.tab_stack.currentIndex(), i)
                    self.assertTrue(w.inspector_pane.isVisible())
            shelf.pool.waitForDone()

    def test_beta_large_library_search_and_thumbnails(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6 import sip
        from PyQt6.QtWidgets import QApplication, QLineEdit
        from studio.media_bin import MediaBin
        from types import SimpleNamespace
        from unittest.mock import patch

        global _app
        _app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder:
            shelf = MediaBin(
                SimpleNamespace(storyboard_paths=[], ent_audio=QLineEdit())
            )
            try:
                paths = [os.path.join(folder, f"image-{n}.png") for n in range(100)]
                for path in paths:
                    Image.new("RGB", (8, 8), "blue").save(path)
                shelf.resize(280, 500)
                shelf.add(paths)
                shelf.show()
                _app.processEvents()
                shelf.pool.waitForDone()
                _app.processEvents()
                self.assertTrue(0 < len(shelf.requested) < 30)
                self.assertFalse(shelf.listing.item(0).icon().isNull())
                shelf.meta[paths[-1]] = {"folder": "夜景"}
                shelf.refresh()
                shelf.search.setText(" 夜景 ")
                self.assertFalse(shelf.listing.item(99).isHidden())
                self.assertIn("1/100", shelf.title.text())
                shelf.search.clear()
                with patch(
                    "studio.media_bin.os.path.isfile", side_effect=AssertionError
                ):
                    shelf.studio.storyboard_paths = [paths[0]] * 3
                    shelf.add(shelf.studio.storyboard_paths)
                self.assertIn("×3", shelf.listing.item(0).text())
                shelf.categories.setCurrentText("群組 · 夜景")
                shelf.meta.clear()
                shelf.refresh()
                self.assertEqual(shelf.categories.currentIndex(), 0)
                self.assertEqual(shelf.categories.count(), 6)
                os.remove(paths[-1])
                shelf.refresh()
                shelf.categories.setCurrentText("遺失")
                self.assertFalse(shelf.listing.item(99).isHidden())
                shelf.reset([])
                self.assertFalse(shelf.by_path)
            finally:
                shelf.pool.waitForDone()
                shelf.close()
                sip.delete(shelf)
