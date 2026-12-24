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
            win.audio_duration = 50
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

    def test_files_and_folders_dropped_anywhere_on_the_panel(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtCore import QMimeData, QPointF, Qt, QUrl
        from PyQt6.QtGui import QDragEnterEvent, QDropEvent
        from PyQt6.QtWidgets import QApplication, QPushButton
        from studio_app import DreamerStudioWindow

        global _app
        _app = QApplication.instance() or QApplication([])
        w = DreamerStudioWindow(prompt_session=False)
        w.save_session_state = w.save_last_config = lambda: None
        self.addCleanup(dispose, w)
        shelf = w.media_bin
        copy, left, none = Qt.DropAction.CopyAction, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier

        def drop(widget, *paths):
            # Qt gives a drag to the nearest widget that accepts drops.
            while not widget.acceptDrops():
                widget = widget.parentWidget()
            self.assertIs(widget, shelf)
            mime = QMimeData()
            mime.setUrls([QUrl.fromLocalFile(p) for p in paths])
            enter = QDragEnterEvent(QPointF(5, 5).toPoint(), copy, mime, left, none)
            enter.ignore()
            _app.sendEvent(widget, enter)
            self.assertTrue(enter.isAccepted())
            self.assertTrue(shelf.listing.property("dropHover"))
            _app.sendEvent(widget, QDropEvent(QPointF(5, 5), copy, mime, left, none))
            self.assertFalse(shelf.listing.property("dropHover"))

        with tempfile.TemporaryDirectory() as folder:
            inner = os.path.join(folder, "songs", "inner")
            os.makedirs(inner)
            for name in ("a.png", "b.png"):
                Image.new("RGB", (64, 36)).save(os.path.join(inner, name))
            single, note = os.path.join(folder, "one.jpg"), os.path.join(folder, "note.pdf")
            Image.new("RGB", (64, 36)).save(single)
            open(note, "w").close()
            for spot in (shelf.findChildren(QPushButton)[0], shelf.search, shelf.categories,
                         shelf.listing.viewport(), shelf.help):
                shelf.reset([])
                drop(spot, single, os.path.join(folder, "songs"))
                self.assertEqual([os.path.basename(p) for p in shelf.paths], ["one.jpg", "a.png", "b.png"])
                self.assertEqual(shelf.search.text(), "")
                self.assertIn("3", w.lbl_status.text())
            drop(shelf.listing.viewport(), single)
            self.assertEqual(len(shelf.paths), 3)
            self.assertIn("已經在素材庫", w.lbl_status.text())
            drop(shelf.listing.viewport(), note)
            self.assertEqual(len(shelf.paths), 3)
            self.assertIn("沒有可以匯入", w.lbl_status.text())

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
                for key in w._pages:
                    w._switch_tab(key)
                    _app.processEvents()
                    self.assertIs(w.tab_stack.currentWidget(), w._pages[key])
                    self.assertTrue(w.inspector_pane.isVisible())
                    self.assertEqual(w.width(), width)
                w.set_preview_mode("main")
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
                SimpleNamespace(storyboard_paths=[], overlay_items=[], sfx_items=[], ent_audio=QLineEdit())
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
                self.assertIn("1 / 100", shelf.help.text())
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

    def test_windows_slash_mismatch_relink(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6 import sip
        from PyQt6.QtWidgets import QApplication, QLineEdit
        from studio.media_bin import MediaBin
        from types import SimpleNamespace

        global _app
        _app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder:
            old_dir = os.path.join(folder, "old")
            new_dir = os.path.join(folder, "new")
            os.makedirs(old_dir)
            os.makedirs(new_dir)
            old_img = os.path.join(old_dir, "cover.png")
            new_img = os.path.join(new_dir, "cover.png")
            Image.new("RGB", (8, 8), "red").save(new_img)

            ent_visual = QLineEdit(old_img.replace("\\", "/"))
            ent_audio = QLineEdit("")
            studio = SimpleNamespace(overlay_items=[], sfx_items=[], _show_items=lambda *keys: None,
                is_rendering=False,
                is_aligning=False,
                ent_audio=ent_audio,
                ent_visual=ent_visual,
                storyboard_items=[{"path": old_img.replace("\\", "/")}],
                storyboard_paths=[old_img.replace("\\", "/")],
                cached_bg_treated_key="stale",
                cached_cd_key="stale",
                _watermark_preview_cache_key="stale",
                session_rendered=True,
                stop_preview_playback=lambda: None,
                _close_preview_video=lambda: None,
                load_audio_cache=lambda p: None,
                load_visual_cache=lambda p: None,
                load_short_visual_cache=lambda p: None,
                _get_normalized_extra_shorts=lambda: [],
                _refresh_multi_shorts_label=lambda **kw: None,
                _reload_storyboard_cache=lambda: None,
                _refresh_storyboard_schedule=lambda: None,
                update_live_preview=lambda: None,
                save_session_state=lambda: None,
                _set_status=lambda *a: None,
            )
            shelf = MediaBin(studio)
            try:
                shelf.paths = [os.path.abspath(old_img)]
                missing = shelf.missing_paths()
                # Must deduplicate slash variants into a single missing entry
                self.assertEqual(len(missing), 1)
                matches = shelf.match_paths(missing, new_dir)
                self.assertEqual(len(matches), 1)
                shelf.replace_paths(matches)
                self.assertEqual(os.path.normpath(ent_visual.text()), os.path.normpath(new_img))
                self.assertEqual(
                    os.path.normpath(studio.storyboard_items[0]["path"]),
                    os.path.normpath(new_img),
                )
                self.assertIsNone(studio.cached_bg_treated_key)
                self.assertEqual(shelf.missing_paths(), [])
            finally:
                shelf.pool.waitForDone()
                shelf.close()
                sip.delete(shelf)
