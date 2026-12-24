"""The compilation window: songs in, one long video out, and the project that is open stays as it was."""

import os
import subprocess
import tempfile
import time
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import imageio_ffmpeg
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QInputDialog, QMessageBox


class CompilationWindow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(folder.cleanup)
        cls.root = folder.name
        env = mock.patch.dict(os.environ, DREAMER_CONFIG_DIR=cls.root)
        env.start()
        cls.addClassCleanup(env.stop)
        cls.videos = []
        for name, tone in (("甲", 300), ("乙", 500)):
            cls.videos.append(os.path.join(cls.root, f"{name}.mp4"))
            subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-f", "lavfi", "-i", "color=c=teal:s=320x180:r=30:d=1",
                            "-f", "lavfi", "-i", f"sine=f={tone}:r=44100:d=1", "-pix_fmt", "yuv420p", "-shortest",
                            cls.videos[-1]], check=True, capture_output=True)
        import studio_app
        cls.w = w = studio_app.DreamerStudioWindow(prompt_session=False)
        w.save_last_config = w.save_session_state = lambda *a, **k: None
        w.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        w.resize(1366, 768)
        w.show()
        w.ent_output_dir.setText(cls.root)
        cls.addClassCleanup(w.deleteLater)

    def setUp(self):
        self.w._switch_tab("compilation")  # What older callers use.
        self.d = self.w.compilation_dialog
        self.w._comp_clear_all()

    def tearDown(self):
        self.d.hide()

    def test_songs_can_be_added_moved_and_renamed(self):
        w = self.w
        self.assertFalse(w.btn_render_compilation.isEnabled())
        w.lst_comp_tracks.filesDropped.emit(self.videos + [os.path.join(self.root, "missing.mp4")])
        self.assertEqual([c["title"] for c in w.compilation_clips], ["甲", "乙"])
        self.assertTrue(w.btn_render_compilation.isEnabled())
        w.lst_comp_tracks.setCurrentRow(1)
        w._comp_move_selected(-1)
        with mock.patch.object(QInputDialog, "getText", return_value=("新歌名", True)):
            w.lst_comp_tracks.itemDoubleClicked.emit(w.lst_comp_tracks.item(0))
        self.assertIn("新歌名", w.txt_comp_chapters.toPlainText())
        self.d.hide()
        w.open_compilation()
        self.assertIs(w.compilation_dialog, self.d)
        self.assertEqual([c["title"] for c in w.compilation_clips], ["新歌名", "甲"])

    def test_the_progress_line_is_in_the_window_that_is_open(self):
        w = self.w
        self.assertTrue(self.d.isAncestorOf(w.activity) and w.activity.isVisible())
        w.open_export()
        self.assertFalse(self.d.isVisible())
        self.assertTrue(w.export_dialog.isAncestorOf(w.activity))
        w.open_compilation()
        self.assertFalse(w.export_dialog.isVisible())
        self.assertTrue(self.d.isAncestorOf(w.activity) and w.activity.isVisible())
        self.d.hide()
        self.assertTrue(w.stage_pane.isAncestorOf(w.activity) and not w.activity.isHidden())

    def test_nothing_starts_twice(self):
        w = self.w
        w._comp_add_video_paths(self.videos)
        w.is_rendering = True
        try:
            w._set_busy(True)
            self.assertFalse(w.btn_render_compilation.isEnabled())
            self.assertTrue(w.btn_cancel.isVisible())
            w._comp_shuffle_tracks()
            self.assertFalse(w.btn_render_compilation.isEnabled())
        finally:
            w.is_rendering = False
            w._set_busy(False)
        self.assertTrue(w.btn_render_compilation.isEnabled())

    def test_it_makes_the_video_and_leaves_the_files_of_the_open_song_alone(self):
        w = self.w
        w.ent_song_title.setText("我的歌")
        w.txt_lyrics.setPlainText("[00:00.10] 第一句")
        mine = [os.path.join(self.root, n) for n in ("我的歌.srt", "我的歌_thumb.jpg")]
        for path in mine:
            with open(path, "w", encoding="utf-8") as f:
                f.write("自己改過的")
        w.session_rendered = False
        w.ent_comp_title.setText("夏日合輯")
        w._comp_add_video_paths(self.videos)
        with mock.patch.object(QMessageBox, "information") as told, mock.patch.object(QMessageBox, "critical") as failed:
            w.btn_render_compilation.click()
            end = time.monotonic() + 60
            while (w.is_rendering or not (told.called or failed.called)) and time.monotonic() < end:
                QTest.qWait(50)
        self.assertFalse(failed.called, failed.call_args)
        self.assertTrue(told.called)
        output = os.path.join(self.root, "夏日合輯_Compilation.mp4")
        from core.compilation import probe_compilation_clip
        self.assertAlmostEqual(probe_compilation_clip(output)["duration"], 2, delta=.2)
        for path in mine:
            with open(path, encoding="utf-8") as f:
                self.assertEqual(f.read(), "自己改過的")
        self.assertFalse(w.session_rendered)

    def test_it_fits_a_small_screen(self):
        from ui_tools import ToolCanvas
        w, canvas = self.w, self.d.findChild(ToolCanvas)
        self.d.resize(960, 660)
        w._comp_add_video_paths(self.videos)
        w._set_busy(False)
        QTest.qWait(50)
        self.assertFalse(canvas.verticalScrollBar().isVisible() or canvas.horizontalScrollBar().isVisible())
        self.assertGreaterEqual(w.lst_comp_tracks.height(), 180)


if __name__ == "__main__":
    unittest.main()
