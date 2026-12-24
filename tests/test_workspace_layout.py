"""The main window's layout: every tool stays reachable, and the export window starts the right work."""

import os
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QMenu


class Layout(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        env = mock.patch.dict(os.environ, DREAMER_CONFIG_DIR=folder.name)
        env.start()
        cls.addClassCleanup(env.stop)
        import studio_app
        cls.w = w = studio_app.DreamerStudioWindow(prompt_session=False)
        w.save_last_config = w.save_session_state = lambda *a, **k: None
        w.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        w.resize(1366, 768)
        w.show()
        cls.app.processEvents()
        cls.addClassCleanup(w.deleteLater)

    def setUp(self):
        w = self.w
        w.export_dialog.hide()
        w.sw_export_main.setChecked(True)
        w.sw_dual_short.setChecked(False)
        w.sw_ktv_instrumental.setChecked(False)
        w.set_preview_mode("main")
        w.select("video", reopen=True)
        w._show_left("素材")

    # ---- panels -----------------------------------------------------------------------
    def test_left_pages(self):
        w = self.w
        for name, button in w._left_btns.items():
            button.click()
            self.assertIs(w.left_stack.currentWidget(), w._left_pages[name])
            self.assertEqual([n for n, b in w._left_btns.items() if b.isChecked()], [name])

    def test_lyrics_page_never_overlaps(self):
        w = self.w
        w.resize(1120, 700)
        self.addCleanup(w.resize, 1366, 768)
        w._show_left("歌詞")
        parts = [w.unmatched_bar, w.supplemented_bar]
        for bar in parts:
            bar.show()
            self.addCleanup(bar.hide)
        w.align_advanced.setChecked(True)
        self.addCleanup(w.align_advanced.setChecked, False)
        self.app.processEvents()
        parts += [w.txt_lyrics, w.btn_ai_align, w.cb_align_model, w.cb_align_lang, w.lbl_align_device]
        page = w._left_pages["歌詞"]
        boxes = [p.rect().translated(p.mapTo(page, QPoint(0, 0))) for p in parts]
        for above, below in zip(boxes, boxes[1:]):
            self.assertLess(above.bottom(), below.top() + 1)
        self.assertEqual(w.lyric_tools.visibleRegion().boundingRect(), w.lyric_tools.rect())

    def test_every_setting_can_be_reached(self):
        """Nothing that is saved may sit in a widget that no page shows."""
        w = self.w
        homes = [w.inspector_pane, *w._left_pages.values(), w.export_dialog, w.stage_pane]
        names = [n for n in vars(w) if n.startswith(("sw_", "cb_", "sl_", "btn_", "ent_")) and hasattr(getattr(w, n), "isVisibleTo")]
        self.assertGreater(len(names), 100)
        bar = w.btn_undo.parentWidget()
        lost = [n for n in names if not any(h.isAncestorOf(getattr(w, n)) for h in [*homes, bar])]
        self.assertEqual(lost, [])

    def test_main_menu_holds_the_project_tools(self):
        labels = {a.text() for m in self.w.findChildren(QMenu) for a in m.actions()}
        for wanted in ("多歌曲專案庫…", "全新工作區（保留風格）", "打包專案與素材搬家 (.zip)…", "匯入專案搬家包 (.zip)…",
                       "按資料夾重新連結遺失素材…", "批次佇列…", "長合輯…", "YouTube 上架文案與大字縮圖…",
                       "無聲前奏（資料夾監看）…", "儲存目前風格設定…", "載入風格設定…", "檢查版本更新",
                       "AI 補漏詞", "雙語翻譯…", "橫式封面 (1280×720)…", "另選圖片做橫式與直式…"):
            self.assertIn(wanted, labels)

    def test_an_element_switches_itself_and_opens_its_settings(self):
        w = self.w
        w._show_left("元素")
        row = w.element_rows["黑膠唱片"]
        self.assertTrue(w.sw_cd.isVisibleTo(w) and not w.sw_short_cd.isVisibleTo(w))
        row.button.click()
        self.assertIs(w.tab_stack.currentWidget(), w._pages["cd"])
        w.set_preview_mode("short")
        self.assertTrue(w.sw_short_cd.isVisibleTo(w) and not w.sw_cd.isVisibleTo(w))
        self.assertTrue(w.sw_short_cta.isVisibleTo(w))

    def test_the_logo_settings_open_from_its_element(self):
        self.w.element_rows["頻道 Logo"].button.click()
        self.assertTrue(self.w.ent_watermark.isVisibleTo(self.w))

    def test_settings_can_be_hidden_and_brought_back(self):
        w = self.w
        w._fold_settings()
        self.assertTrue(w.btn_show_settings.isVisible() and not w.inspector_pane.isVisible())
        w.btn_show_settings.click()
        self.assertTrue(w.inspector_pane.isVisible() and not w.btn_show_settings.isVisible())

    def test_a_health_check_jump_reaches_the_lyrics_and_the_gpu_switch(self):
        w = self.w
        w.txt_lyrics.setPlainText("一\n二")
        self.addCleanup(w.txt_lyrics.clear)
        w._execute_preflight_jump("lyric_line", 2)
        self.assertTrue(w.txt_lyrics.isVisible())
        w._execute_preflight_jump("tab", "render")
        self.assertTrue(w.sw_gpu.isVisible())

    # ---- timeline ---------------------------------------------------------------------
    def test_empty_tracks_take_no_room_until_media_is_dragged(self):
        w = self.w
        lanes = (w.overlay_lane, w.sound_lane)
        self.assertEqual([lane.isVisible() for lane in lanes], [False, False])
        for path, shown in (("a.png", [True, False]), ("a.MP3", [False, True]), ("", [False, False])):
            for lane in lanes:
                lane.offer(path)
            self.assertEqual([lane.isVisible() for lane in lanes], shown, path)

    def test_a_special_drag_mode_is_shown_and_can_be_left(self):
        lane = self.w.video_lane
        self.assertFalse(lane.mode.isVisible())
        lane.mode.setCurrentIndex(2)
        self.assertTrue(lane.mode.isVisible())
        lane.mode.setCurrentIndex(0)
        self.assertFalse(lane.mode.isVisible())

    def song(self):
        w = self.w
        old, w.audio_duration = w.audio_duration, 60.0
        w.timeline._duration = 60.0

        def restore():
            w._restore_trim(("00:00.0", "", False))
            w.timeline.set_zoom(1)
            w.audio_duration = old
            w.timeline._duration = 0.0
        self.addCleanup(restore)
        return w.timeline

    def test_zoom_slider_follows_the_timeline(self):
        timeline, slider = self.song(), self.w.video_lane.zoom
        timeline.set_zoom(4)
        self.assertEqual(slider.value(), 40)
        slider.setValue(25)
        self.assertAlmostEqual(timeline._zoom, 2.5)

    def drag(self, start, stop):
        timeline = self.w.timeline
        at = lambda t: QPoint(round(timeline._sec_to_x(t)), 8)
        QTest.mousePress(timeline, Qt.MouseButton.LeftButton, pos=at(start))
        QTest.mouseMove(timeline, at(stop))
        QTest.mouseRelease(timeline, Qt.MouseButton.LeftButton, pos=at(stop))

    def test_the_song_range_is_dragged_on_the_ruler(self):
        self.song()
        w = self.w
        self.drag(0, 10)
        self.drag(60, 40)
        start, end = w._get_main_trim_range()
        self.assertAlmostEqual(start, 10, delta=.1)
        self.assertAlmostEqual(end, 40, delta=.1)
        w.trim_lock.setChecked(True)
        self.drag(10, 20)
        w._set_main_trim("start", 20)
        self.assertAlmostEqual(w._get_main_trim_range()[0], 10, delta=.1)

    def test_a_click_on_a_range_marker_only_moves_the_playhead(self):
        timeline = self.song()
        seen = []
        timeline.scrubReleased.connect(seen.append)
        self.addCleanup(timeline.scrubReleased.disconnect, seen.append)
        self.drag(0, 0)
        self.assertEqual(len(seen), 1)
        self.assertEqual(self.w._get_main_trim_range()[0], 0)

    # ---- export -----------------------------------------------------------------------
    def started(self):
        w = self.w
        with mock.patch.object(w, "start_processing_thread") as main, mock.patch.object(w, "start_short_only_thread") as short:
            w.btn_convert.click()
        return main.call_count, short.call_count

    def test_export_choices_start_the_matching_work(self):
        w = self.w
        w.btn_go_export.click()
        self.assertTrue(w.export_dialog.isVisible())
        self.assertEqual(self.started(), (1, 0))
        w.sw_dual_short.setChecked(True)
        self.assertEqual(w.btn_convert.text(), "開始匯出 2 支影片")
        self.assertEqual(self.started(), (1, 0))  # Both are rendered in one run.
        w.sw_export_main.setChecked(False)
        self.assertEqual(self.started(), (0, 1))
        w.sw_dual_short.setChecked(False)
        self.assertFalse(w.btn_convert.isEnabled())
        self.assertEqual(self.started(), (0, 0))

    def test_the_backing_track_needs_the_wide_video(self):
        w = self.w
        w.sw_export_main.setChecked(False)
        w.sw_ktv_instrumental.setChecked(True)
        self.assertTrue(w.sw_export_main.isChecked())
        w.sw_export_main.setChecked(False)
        self.assertFalse(w.sw_ktv_instrumental.isChecked())

    def test_progress_moves_to_the_export_window_and_back(self):
        w = self.w
        self.assertFalse(w.btn_cancel.isVisible())
        w.is_rendering = True
        try:
            w._set_busy(True)
            self.assertTrue(w.stage_pane.isAncestorOf(w.btn_cancel) and w.btn_cancel.isVisible())
            w.open_export()
            self.assertTrue(w.export_dialog.isAncestorOf(w.btn_cancel) and w.btn_cancel.isVisible())
            self.assertFalse(w.btn_convert.isEnabled())
            w.export_dialog.close()
            self.assertTrue(w.stage_pane.isAncestorOf(w.btn_cancel) and w.btn_cancel.isVisible())
        finally:
            w.is_rendering = False
            w._set_busy(False)
        self.assertFalse(w.btn_cancel.isVisible())
        self.assertTrue(w.btn_convert.isEnabled())


if __name__ == "__main__":
    unittest.main()
