"""Selecting: one thing at a time, its settings on the right, and a plain click never changes the project."""

import os
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QWidget

LEFT = Qt.MouseButton.LeftButton


class Selection(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        env = mock.patch.dict(os.environ, DREAMER_CONFIG_DIR=folder.name)
        env.start()
        cls.addClassCleanup(env.stop)
        import studio_app
        cls.pictures = []
        for i, tone in enumerate(((200, 90, 60), (60, 90, 200))):
            cls.pictures.append(os.path.join(folder.name, f"{i}.png"))
            Image.new("RGB", (320, 180), tone).save(cls.pictures[-1])
        cls.w = w = studio_app.DreamerStudioWindow(prompt_session=False)
        w.save_last_config = w.save_session_state = lambda *a, **k: None
        w.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        w.resize(1366, 768)
        w.show()
        cls.app.processEvents()
        cls.addClassCleanup(w.deleteLater)

    def setUp(self):
        w = self.w
        w.set_preview_mode("main")
        w.audio_duration = w.timeline._duration = 60.0
        w.txt_lyrics.setPlainText("[00:01.00] 第一句\n[00:20.00] 第二句")
        w._on_debounced_lyrics_change()
        w.apply_shots([dict(path=self.pictures[0], start_sec=0), dict(path=self.pictures[1], start_sec=10)], "x")
        w.preview_time = 2.0
        w.select("video", reopen=True)
        w.reset_all_positions()
        w.update_live_preview()
        self.app.processEvents()
        w.undo_stack.clear()

    def tearDown(self):
        w = self.w
        w.apply_items("overlay_items", [], "x")
        w.apply_items("sfx_items", [], "x")
        w.apply_shots([], "x")

    # ---- the picture ------------------------------------------------------------------
    def spot(self, part):
        """Where a part of the picture is on the canvas widget."""
        w = self.w
        box = getattr(w, f"last_{part}_bbox")
        self.assertIsNotNone(box, part)
        rect, (cw, ch) = w.canvas.get_image_rect(), w.canvas._canvas_wh
        point = QPoint(rect.x() + round((box[0] + box[2]) / 2 * rect.width() / cw),
                       rect.y() + round((box[1] + box[3]) / 2 * rect.height() / ch))
        return point

    def corner(self):
        return self.w.canvas.get_image_rect().topLeft() + QPoint(6, 6)

    def project(self):
        w = self.w
        return w.undo_stack._fingerprint({k: v for k, v in w._capture_undo_state().items() if k != "selection"})

    def test_a_click_selects_what_is_under_it_without_an_undo_step(self):
        w = self.w
        before = self.project()
        w.canvas.grab()  # Painting settles where the picture is.
        for part, kind in (("intro_card", "title"), ("sub", "lyrics"), ("cd", "cd"), ("pb", "progress")):
            with self.subTest(kind):
                QTest.mouseClick(w.canvas, LEFT, pos=self.spot(part))
                self.assertEqual(w.selection, kind)
                self.assertIs(w.tab_stack.currentWidget(), w._pages[kind])
                self.assertEqual(w.canvas._hover_rect_canvas, getattr(w, f"last_{part}_bbox"))
        rect = w.canvas.get_image_rect()
        x1, _, _, _ = w.last_wave_bbox
        beside = QPoint(rect.x() + round((x1 + 8) * rect.width() / w.canvas._canvas_wh[0]), self.spot("wave").y())
        QTest.mouseClick(w.canvas, LEFT, pos=beside)
        self.assertEqual(w.selection, "wave")
        self.assertFalse(w.undo_stack.can_undo)
        self.assertEqual(self.project(), before)

    def test_a_shaky_click_moves_nothing(self):
        w = self.w
        w.canvas.grab()
        before, at = self.project(), self.spot("cd")
        QTest.mousePress(w.canvas, LEFT, pos=at)
        QTest.mouseMove(w.canvas, at + QPoint(2, 1))
        QTest.mouseRelease(w.canvas, LEFT, pos=at + QPoint(2, 1))
        self.assertEqual(w.selection, "cd")
        self.assertEqual(self.project(), before)
        self.assertFalse(w.undo_stack.can_undo)

    def test_a_drag_moves_with_the_pointer_and_is_one_undo_step(self):
        w = self.w
        w.sw_snap.setChecked(False)
        self.addCleanup(w.sw_snap.setChecked, True)
        w.canvas.grab()
        at, scale = self.spot("cd"), w.canvas._canvas_wh[0] / w.canvas.get_image_rect().width()
        QTest.mousePress(w.canvas, LEFT, pos=at)
        for step in (3, 10, 40):
            QTest.mouseMove(w.canvas, at - QPoint(step, 0))
        self.assertEqual(w.selection, "video")  # The panel waits, so the picture does not shift meanwhile.
        QTest.mouseRelease(w.canvas, LEFT, pos=at - QPoint(40, 0))
        self.assertAlmostEqual(w.cd_offset_x_val, -40 * scale, delta=scale * 2)
        self.assertEqual(w.selection, "cd")
        self.assertEqual(len(w.undo_stack._undo), 1)
        w.perform_undo()
        self.assertEqual(w.cd_offset_x_val, 0)

    def test_beside_every_part_the_clip_at_the_playhead_is_selected(self):
        w = self.w
        w.canvas.grab()
        for second, clip in ((2.0, 0), (12.0, 1)):
            w.preview_time = second
            w.update_live_preview()
            QTest.mouseClick(w.canvas, LEFT, pos=self.corner())
            self.assertEqual((w.selection, w.video_lane.selected), ("clip", {clip}))
        self.assertFalse(w.undo_stack.can_undo)
        QTest.mouseClick(w.canvas, LEFT, pos=QPoint(2, 2))  # Beside the picture.
        self.assertEqual((w.selection, w.video_lane.selected), ("video", set()))
        w.apply_shots([], "x")
        QTest.mouseClick(w.canvas, LEFT, pos=self.corner())
        self.assertEqual(w.selection, "video")
        with mock.patch.object(w, "_opener_shown", True):  # The cinematic opener covers the picture.
            QTest.mouseClick(w.canvas, LEFT, pos=self.corner())
        self.assertEqual(w.selection, "prelude")

    def test_a_click_leaves_a_hidden_panel_hidden(self):
        w = self.w
        w._fold_settings()
        self.app.processEvents()
        w.canvas.grab()
        QTest.mouseClick(w.canvas, LEFT, pos=self.spot("cd"))
        self.assertEqual(w.selection, "cd")
        self.assertFalse(w.inspector_pane.isVisible())
        w.element_rows["聲浪"].button.click()
        self.assertTrue(w.inspector_pane.isVisible())

    # ---- one selection ----------------------------------------------------------------
    def test_only_one_thing_is_selected_and_escape_lets_go(self):
        w = self.w
        w.overlay_lane.add(self.pictures[0], 1)
        self.assertEqual(w.selection, "overlay")
        w.video_lane.selected = {0}
        w.video_lane.refresh()
        self.assertEqual((w.selection, w.overlay_lane.selected), ("clip", None))
        w.select("lyrics")
        self.assertEqual(w.video_lane.selected, set())
        QTest.keyClick(w, Qt.Key.Key_Escape)
        self.assertEqual(w.selection, "video")
        w.video_lane.selected = {1}
        w.video_lane.refresh()
        QTest.keyClick(w.video_lane, Qt.Key.Key_Escape)
        self.assertEqual(w.selection, "video")

    def test_deleting_the_selected_thing_returns_to_the_whole_video(self):
        w = self.w
        w.overlay_lane.add(self.pictures[0], 1)
        w.overlay_lane.delete()
        self.assertEqual(w.selection, "video")

    def test_undo_selects_the_clip_it_changed(self):
        w = self.w
        w.video_lane.selected = {1}
        w.video_lane.refresh()
        w.video_lane.inspector.sliders["exposure"].setValue(30)
        w.select("lyrics")
        w.perform_undo()
        self.assertEqual((w.selection, w.video_lane.selected), ("clip", {1}))
        self.assertEqual(w.video_lane.inspector.sliders["exposure"].value(), 0)

    def test_the_timeline_selects_too(self):
        w = self.w
        tl = w.timeline
        wave_y = tl._ruler_h + 4 + tl._wave_h // 2
        x = round(tl._sec_to_x(40))
        QTest.mousePress(tl, LEFT, pos=QPoint(x, wave_y))
        QTest.mouseMove(tl, QPoint(x + 60, wave_y))
        QTest.mouseRelease(tl, LEFT, pos=QPoint(x + 60, wave_y))
        self.assertEqual(w.selection, "video")  # Moving the playhead selects nothing.
        with mock.patch("os.path.isfile", return_value=True):
            QTest.mouseClick(tl, LEFT, pos=QPoint(x, wave_y))
        self.assertEqual(w.selection, "music")
        with mock.patch.object(w, "start_preview_playback"):
            tl.lyricClipClicked.emit(20.0, 2)
        self.assertEqual(w.selection, "lyrics")

    def test_without_a_song_the_music_track_leads_to_the_file(self):
        w = self.w
        w.audio_duration = w.timeline._duration = 0.0
        w._pages["music"].unfold(False)
        QTest.mouseClick(w.timeline, LEFT, pos=QPoint(300, w.timeline._ruler_h + 20))
        self.assertEqual(w.selection, "music")
        self.assertTrue(w.ent_audio.isVisible())

    # ---- the panels -------------------------------------------------------------------
    def test_every_setting_can_be_revealed(self):
        """No setting may be behind a panel that nothing opens."""
        w = self.w
        names = [n for n in vars(w) if n.startswith(("sw_", "cb_", "sl_", "btn_", "ent_", "sp_")) and isinstance(getattr(w, n), QWidget)
                 and w.tab_stack.isAncestorOf(getattr(w, n))]
        self.assertGreater(len(names), 90)
        sometimes = {"btn_pick_ambient", "btn_clear_extra_shorts"}  # Only shown when they can do something.
        for name in names:
            widget = getattr(w, name)
            if name in sometimes:
                continue
            w.reveal(widget)
            self.assertTrue(widget.isVisible(), name)

    def test_nothing_is_done_for_a_closed_panel(self):
        from PyQt6 import sip
        from studio.workspace import later
        done, gone, there = [], QWidget(), QWidget()
        later(gone, lambda: done.append("gone"))
        later(there, lambda: done.append("there"))
        sip.delete(gone)
        self.app.processEvents()
        self.assertEqual(done, ["there"])

    def test_only_the_common_settings_are_in_sight(self):
        from PyQt6.QtWidgets import QAbstractSlider, QAbstractSpinBox, QComboBox, QLineEdit
        from studio.settings_panels import SHORT_PAGES
        from studio.workspace import SelectionPanel
        w = self.w
        kinds = {own: kind for kind, own in SHORT_PAGES.items()}
        for name, page in w._pages.items():
            if not isinstance(page, SelectionPanel):
                continue
            w.set_preview_mode("short" if name in kinds else "main")
            w.select(kinds.get(name, name))
            self.assertIs(w.tab_stack.currentWidget(), page)
            page.unfold(False)
            self.app.processEvents()
            controls = [c for c in page.findChildren(QWidget) if c.isVisible() and c is not page.more_button
                        and isinstance(c, (QAbstractSlider, QAbstractSpinBox, QComboBox, QLineEdit))
                        and c.objectName() != "qt_spinbox_lineedit" and page.widget().isAncestorOf(c)]
            if name != "progress":  # A single switch.
                self.assertIn(len(controls), range(1, 5), name)

    def test_the_short_shows_its_own_values(self):
        w = self.w
        width = w.inspector_pane.width()
        for kind, control in (("video", w.ent_short_start), ("lyrics", w.cb_short_fsize), ("wave", w.cb_short_wave_style),
                              ("title", w.sl_short_intro_y)):
            with self.subTest(kind):
                w.set_preview_mode("main")
                w.select(kind)
                self.assertFalse(control.isVisible())
                w.set_preview_mode("short")
                self.assertEqual(w.selection, kind)
                self.assertTrue(control.isVisible())
                self.assertFalse(w.shared_note.isVisible())
                self.assertEqual(w.inspector_pane.width(), width)
        w.select("cd")
        self.assertTrue(w.shared_note.isVisible())  # Changing the disc changes the wide video too.
        w._pages["cd"].unfold()
        self.assertTrue(w.cb_cd_size.isVisible())
        self.assertFalse(w.cb_cd_x.isVisible())  # Moves the disc in the wide video only.
        w._pages["cd"].unfold(False)
        w.select("cta")
        w.set_preview_mode("main")
        self.assertEqual(w.selection, "video")
        self.assertIs(w.tab_stack.currentWidget(), w._pages["video"])

    def test_the_settings_of_the_short_leave_the_wide_video_alone(self):
        w = self.w
        w.set_preview_mode("short")
        wide = lambda: {k: v for k, v in w._collect_render_style_cfg().items() if "short" not in k}
        before, undone = wide(), w._capture_undo_state()
        self.addCleanup(w._restore_undo_state, undone)
        for cb in (w.cb_short_fsize, w.cb_short_backdrop, w.cb_short_wave_style, w.cb_short_remotion_template):
            cb.setCurrentIndex((cb.currentIndex() + 1) % cb.count())
        for slider in (w.sl_short_wave_y, w.sl_short_intro_y, w.sl_short_remotion_blur):
            slider.setValue(slider.value() + 9)
        for switch in (w.sw_short_cd, w.sw_short_wave, w.sw_short_pb, w.sw_short_cta, w.sw_short_remotion):
            switch.toggle()
            self.addCleanup(switch.toggle)
        self.assertEqual(wide(), before)
        self.assertNotEqual(w._capture_undo_state(), undone)

    def test_a_setting_opens_in_the_picture_it_belongs_to(self):
        w = self.w
        for control, start, end in ((w.cb_short_fsize, "main", "short"), (w.cb_short_cta_style, "main", "short"),
                                    (w.cb_font_size, "short", "main"), (w.cb_prelude_style, "short", "main"),
                                    (w.cb_cd_x, "short", "main"), (w.cb_cd_size, "short", "short"), (w.cb_cd_size, "main", "main")):
            w.set_preview_mode(start)
            w.reveal(control)
            self.assertEqual(w.preview_mode, end)
            self.assertTrue(control.isVisible())

    def test_the_lyrics_of_the_short_have_a_row_but_no_switch(self):
        w = self.w
        w._show_left("元素")
        row = w.element_rows["歌詞"]
        self.assertTrue(w.sw_subtitles.isVisible())
        w.set_preview_mode("short")
        self.assertTrue(row.isVisible())
        self.assertFalse(w.sw_subtitles.isVisible())  # They are always shown there.
        row.button.click()
        self.assertTrue(w.cb_short_fsize.isVisible())

    def test_several_shorts_are_told_apart(self):
        w = self.w
        w.set_preview_mode("short")
        self.assertFalse(w.lbl_short_first.isVisible())
        w._add_new_extra_short_timeline()
        self.addCleanup(w._clear_multi_shorts)
        self.assertTrue(w.lbl_short_first.isVisible())
        w.reveal(w.btn_clear_extra_shorts)
        self.assertTrue(w._extra_short_rows[0]["ent_start"].isVisible())
        w._clear_multi_shorts()
        self.assertFalse(w.lbl_short_first.isVisible() or w.btn_clear_extra_shorts.isVisible())

    def test_the_progress_bar_switch_follows_the_element_list(self):
        w = self.w
        twins = w._progress_twins
        w.select("progress")
        for mode, switch in (("main", w.sw_pb), ("short", w.sw_short_pb)):
            w.set_preview_mode(mode)
            self.assertEqual([t.isVisible() for t in twins.values()], [mode == "main", mode == "short"])
            twins[mode].click()
            self.assertFalse(switch.isChecked())
            switch.setChecked(True)
            self.assertTrue(twins[mode].isChecked())

    def test_older_names_of_pages_still_work(self):
        w = self.w
        for old, new in (("studio", "music"), ("visual", "video"), ("layout", "video"), ("clip", "clip"), ("shorts", "short_video")):
            w.set_preview_mode("main")
            w._switch_tab(old, 3)
            self.assertIs(w.tab_stack.currentWidget(), w._pages[new], old)

    def test_a_health_check_opens_the_setting_it_is_about(self):
        from core.preflight import run_export_preflight
        w = self.w
        report = run_export_preflight(audio_path="", visual_path="", subtitles_with_ln=[], unmatched_lines=set(), audio_duration=60,
                                      style_cfg=dict(custom_font="Z:/no.ttf", ending_sfx_path="Z:/no.wav"),
                                      cd_cover_path="Z:/no.png")
        jumps = {i.jump_payload for i in report.issues if i.jump_action == "setting"}
        self.assertLessEqual({"ent_audio", "ent_visual", "ent_cd_cover", "ent_font", "ent_ending_sfx"}, jumps)
        for name in jumps:
            w._execute_preflight_jump("setting", name)
            self.assertTrue(getattr(w, name).isVisible(), name)


if __name__ == "__main__":
    unittest.main()
