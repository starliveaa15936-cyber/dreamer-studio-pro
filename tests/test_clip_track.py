import os
import tempfile
import unittest
import wave
from pathlib import Path

from core import clip_track as edits
from core.beat_analyzer import sample_storyboard_blend_ex


class EditTests(unittest.TestCase):
    def test_prelude_to_image_does_not_restart_video_at_seam(self):
        from core.shot_effects import playback
        from core.render_engine import compute_video_loop_sample
        from studio.media_bin import insert_cut

        shots = [dict(path="intro.mp4", start_sec=0, end_sec=24.9),
                 dict(path="", fill=True, start_sec=24.9, end_sec=34.9)]
        shots, _ = insert_cut(shots, "01.jpeg", 24.9, 34.9, 0, 34.9)
        schedule = [(s["start_sec"], s["end_sec"], i) for i, s in enumerate(shots)]
        self.assertEqual(sample_storyboard_blend_ex(schedule, 24.6, shots=shots)[2], 1)
        opts = playback(shots[0], "crossfade", 24.9, schedule, 0)
        self.assertEqual(compute_video_loop_sample(24.6, 24.9, **opts), (24.6, None, 0))
        opts = playback(shots[0], "crossfade", 24.9, [(0, 40, 0)], 0)
        self.assertIsNotNone(compute_video_loop_sample(24.6, 24.9, **opts)[1])

    def setUp(self):
        self.track = [
            dict(path=p, start_sec=5 * i, end_sec=5 * i + 5)
            for i, p in enumerate("ABCD")
        ]

    def test_reorder_keeps_gaps_locked_clips_and_source_controls(self):
        track = self.track
        track[1]["fill"] = True
        track[3].update(clip_in=1, speed=2, reverse=True)
        moved, selected = edits.reorder(track, {3}, 0)
        self.assertEqual([s["path"] for s in moved], list("DBAC"))
        self.assertEqual(selected, {0})
        self.assertEqual(moved[1], track[1])
        self.assertEqual(moved[0]["clip_in"], 1)
        self.assertTrue(moved[0]["reverse"])
        self.assertEqual([s["start_sec"] for s in moved], [0, 5, 10, 15])
        track[2]["locked"] = True
        with self.assertRaises(ValueError):
            edits.reorder(track, {3}, 0)

    def test_overwrite_move_copy_lock_group(self):
        t = self.track
        clipped = edits.paste(t, [t[1]], 12, 20, "X", {1})
        self.assertEqual([s["path"] for s in clipped], list("AXCBD"))
        self.assertEqual([s["start_sec"] for s in clipped], [0, 5, 10, 12, 17])
        grouped = edits.group(t, {0, 1})
        copied = edits.paste(grouped, grouped[:2], 10, 20, "X")
        self.assertEqual(copied[2]["group"], copied[3]["group"])
        self.assertNotEqual(copied[0]["group"], copied[2]["group"])
        self.assertFalse(edits.group(copied, {0, 1}, True)[0]["group"])
        t[1]["locked"] = True
        for fn in [
            lambda: edits.erase(t, {1}, "X"),
            lambda: edits.paste(t, [t[0]], 3, 20, "X"),
            lambda: edits.resize(t, 2, 9),
            lambda: edits.split(t, 6),
        ]:
            with self.assertRaises(ValueError):
                fn()

    def test_shared_handle_and_locked_neighbor(self):
        track = self.track
        rolled, selected = edits.adjust_clip(track, 1, 2, 13, roll=True)
        self.assertEqual(selected, 1)
        self.assertEqual([s["start_sec"] for s in rolled], [0, 5, 13, 15])
        self.assertEqual(rolled[1]["end_sec"], 13)
        rolled, _ = edits.adjust_clip(rolled, 1, 1, 3, roll=True)
        self.assertEqual((rolled[1]["start_sec"], rolled[1]["end_sec"]), (3, 13))
        track[2]["locked"] = True
        with self.assertRaises(ValueError):
            edits.adjust_clip(track, 1, 2, 14, roll=True)
        self.assertEqual(track[1]["end_sec"], 10)

    def test_default_trim_preserves_neighbor_and_slide_restores_tail(self):
        track = [dict(path="A", start_sec=0, end_sec=10),
                 dict(path="B", start_sec=10, end_sec=20, locked=True)]
        shorter, i = edits.adjust_clip(track, 0, 1, 8)
        self.assertTrue(shorter[1]["fill"])
        self.assertEqual(shorter[2], track[1])
        self.assertEqual(edits.adjust_clip(shorter, i, 1, 11)[0], track)
        track = [dict(path="blank", fill=True, start_sec=0, end_sec=17),
                 dict(path="video", start_sec=17, end_sec=48)]
        shifted, i = edits.adjust_clip(track, 1, None, 21, 17)
        self.assertEqual(shifted[i]["start_sec"], 21)
        restored, _ = edits.adjust_clip(shifted, i, None, 17, 17)
        self.assertEqual(restored, track)
        shorter, i = edits.adjust_clip(shifted, i, i+1, 34, 17)
        restored, i = edits.adjust_clip(shorter, i, None, 17, 17)
        self.assertEqual(restored[i]["end_sec"], 30)

    def test_trim_and_split_preserve_source(self):
        t = edits.resize(self.track, 1, 7)
        self.assertEqual((t[0]["end_sec"], t[1]["start_sec"]), (7, 7))
        t = edits.resize(t, 0, 1, "X")
        t = edits.resize(t, len(t), 19, "X")
        self.assertEqual([s["path"] for s in t], list("XABCDX"))
        split = edits.split(t, 8)
        schedule = [(s["start_sec"], s["end_sec"], i) for i, s in enumerate(split)]
        a, b, _, _, _ = sample_storyboard_blend_ex(schedule, 8.1, shots=split)
        self.assertEqual(a, 3)
        self.assertAlmostEqual(b, 6.05)
        self.assertEqual(len(edits.serialize(split)), 7)
        self.assertNotIn("end_sec", edits.serialize(split)[0])


class WindowTests(unittest.TestCase):
    def setUp(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication
        from studio_app import DreamerStudioWindow

        global _qt
        _qt = QApplication.instance() or QApplication([])
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.w = w = DreamerStudioWindow(prompt_session=False)
        w.save_session_state = w.save_last_config = lambda: None
        w.start_new_workspace(confirm=False, persist=False)
        w.resize(1500, 900)
        w.show()
        _qt.processEvents()
        self.lane = w.video_lane
        self.folder = Path(self.tmp.name)

    def tearDown(self):
        from PyQt6 import sip

        self.w.media_bin.pool.waitForDone()
        self.w.close()
        sip.delete(self.w)

    def test_prelude_style_round_trip_and_legacy_default(self):
        w = self.w
        self.assertEqual(w.cb_prelude_style.count(), 4)
        for key in ("op1", "op2", "quiet"):
            w.cb_prelude_style.setCurrentIndex(w.cb_prelude_style.findData(key))
            w.sw_prelude.setChecked(True)
            saved = w._prelude_settings()
            self.assertEqual(saved["prelude_style"], key)
            w._restore_prelude({})
            self.assertEqual(w.cb_prelude_style.currentData(), "classic")
            w._restore_prelude(saved)
            self.assertEqual(w.cb_prelude_style.currentData(), key)
            self.assertTrue(w.sw_prelude.isChecked())

    def test_standalone_prelude_uses_editor_without_lyrics_file(self):
        from unittest.mock import patch
        from PIL import Image

        w = self.w
        w.audio_duration = 232
        w.ent_song_title.setText("Demo")
        w.ent_prelude.setText(str(self.folder))
        w.sp_prelude_gap.setValue(2)
        w.cb_fps.setCurrentIndex(1)
        w.txt_lyrics.setPlainText("00:26.92-00:30.00, First line")
        Image.new("RGB", (64, 36), "blue").save(self.folder / "01.jpeg")
        dest = self.folder / "test.mp4"

        def render(images, title, tmp, count, fps, report, cancel, **options):
            tmp.write_bytes(b"preview")

        with patch("studio.render_mixin.QFileDialog.getSaveFileName", return_value=(str(dest), "")), \
                patch("core.cinematic.opener.opener", side_effect=render) as opener, \
                patch.object(w, "_start_bg_thread", side_effect=lambda target, name: target()), \
                patch("studio.render_mixin.QMessageBox.warning"), \
                patch("studio.render_mixin.QMessageBox.critical"):
            w.btn_export_prelude.click()
            opener.assert_called_once()
            self.assertEqual(opener.call_args.args[1], "Demo")
            self.assertEqual(opener.call_args.args[3:5], (747, 30))
            self.assertEqual(dest.read_bytes(), b"preview")
            self.assertTrue(w.btn_export_prelude.isEnabled())

    def test_trimmed_project_repeat_and_hidden_slots(self):
        from PIL import Image
        from studio.arrange_dialog import RepeatDialog
        w, lane = self.w, self.lane
        w.audio_duration = 48
        shots = []
        for name, t in (("A", 0), ("B", 23), ("C", 35)):
            path = str(self.folder / (name + ".png"))
            Image.new("RGB", (160, 90), "blue").save(path)
            shots.append(dict(path=path, start_sec=t))
        w.apply_shots(shots, "setup")
        original = list(w.storyboard_paths)
        w.ent_main_trim_start.setText("17")
        w.ent_main_trim_end.setText("30")
        w.ent_main_trim_end.editingFinished.emit()
        self.assertEqual(w.storyboard_paths, original)
        before = lane.track()
        self.assertEqual([s["start_sec"] for s in before], [0, 17, 23, 30, 35])
        lane.selected = {1}
        lane.move_one(1)
        after = lane.track()
        self.assertEqual(after[0], before[0])
        self.assertEqual(after[3:], before[3:])
        self.assertEqual([s["path"] for s in after[1:3]], original[1::-1])
        lane.selected = {1}
        dialog = RepeatDialog(lane)
        try:
            self.assertEqual(dialog.start.minimum(), 17)
            self.assertEqual(dialog.end.maximum(), 30)
            result = dialog.plan()
            self.assertEqual(result[-2:], after[-2:])
            dialog.mode.setCurrentIndex(1)
            dialog.count.setValue(2)
            with self.assertRaises(ValueError):
                dialog.plan()
        finally:
            dialog.close()
            dialog.deleteLater()
        w.perform_undo()
        self.assertEqual(w.storyboard_paths, original)
        self.assertEqual(w._get_main_trim_range(), (17, 30))

    def test_clock_range_and_non_destructive_drops(self):
        from PyQt6.QtTest import QTest
        from PyQt6.QtCore import Qt
        from PIL import Image
        from unittest.mock import patch
        w, lane = self.w, self.lane
        w.audio_duration = 120
        path = str(self.folder / "clock.png")
        Image.new("RGB", (160, 90), "red").save(path)

        def enter(field, value):
            field.setFocus()
            field.selectAll()
            QTest.keyClicks(field, value)
            QTest.keyClick(field, Qt.Key.Key_Return)

        enter(w.ent_main_trim_start, "17")
        enter(w.ent_main_trim_end, "01:30")
        self.assertEqual(w.preview_time, 17)
        with patch.object(lane, "warn") as warn:
            enter(w.ent_main_trim_start, "130")
            enter(w.ent_main_trim_end, "16")
            self.assertEqual(warn.call_count, 2)
        self.assertEqual(w._get_main_trim_range(), (17, 90))
        w.trim_lock.click()
        self.assertFalse(w.ent_main_trim_start.isEnabled())
        w.perform_undo()
        self.assertTrue(w.ent_main_trim_start.isEnabled())
        w.perform_redo()
        self.assertTrue(w.trim_lock.isChecked())
        enter(w.jump_time, "31.25")
        w.place_media(path, 17)
        self.assertEqual(lane.track()[1]["end_sec"], 27)
        self.assertFalse(lane.drop_span(95))
        self.assertEqual(lane.hit(w.timeline._sec_to_x(100)), (None, None))
        panel = lane.inspector
        w._switch_tab("clip", 6)
        enter(panel.fields["end_sec"], "01:17.50")
        self.assertEqual(panel.fields["end_sec"].value(), 77.5)
        panel.apply()
        self.assertEqual(lane.track()[1]["end_sec"], 77.5)
        enter(panel.fields["length"], "10")
        panel.apply()
        self.assertEqual(lane.track()[1]["end_sec"], 27)
        with patch.object(lane, "warn") as warn:
            enter(panel.fields["start_sec"], "12")
            panel.apply()
            warn.assert_called_once()
        self.assertEqual(lane.track()[1]["start_sec"], 17)
        w.place_media(path, 22)
        self.assertFalse(lane.drop_span(21.8))
        self.assertFalse(lane.drop_span(22))
        lane.mode.setCurrentIndex(1)
        # Replacing an occupied slot must preserve its original end.
        self.assertTrue(lane.track()[3]["fill"])
        self.assertEqual(lane.drop_span(21.8), [(22, 27)])
        self.assertEqual(w.preview_time, 31.25)
        snapshot = w._build_session_snapshot_dict()
        w.start_new_workspace(confirm=False, persist=False)
        self.assertFalse(w.trim_lock.isChecked())
        w.load_session_state(snapshot)
        self.assertTrue(w.trim_lock.isChecked())
        self.assertEqual(w._get_main_trim_range(), (17, 90))

    def test_context_menu_delete_image_and_undo(self):
        from unittest.mock import patch
        from PyQt6.QtCore import QPoint, Qt
        from PyQt6.QtGui import QContextMenuEvent
        from PyQt6.QtTest import QTest
        from PyQt6.QtWidgets import QMenu
        from PIL import Image

        w, lane = self.w, self.lane
        w.audio_duration = 30
        w._sync_timeline()
        paths = [str(self.folder / f"shot{i}.png") for i in range(2)]
        for i, path in enumerate(paths):
            Image.new("RGB", (64, 36), ("blue", "red")[i]).save(path)
            w.place_media(path, i * 5)
        before = list(w.storyboard_paths)
        self.assertIn(paths[1], before)
        lane.selected.clear()
        pos = QPoint(round(w.timeline._sec_to_x(7)), 18)
        QTest.mouseClick(lane, Qt.MouseButton.RightButton, pos=pos)
        event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, pos, lane.mapToGlobal(pos))

        def choose_delete(menu, global_pos):
            action = next(a for a in menu.actions() if a.text().split("\t")[0] == "刪除")
            action.trigger()
            return action

        with patch.object(QMenu, "exec", choose_delete):
            lane.contextMenuEvent(event)
        self.assertNotIn(paths[1], w.storyboard_paths)
        self.assertIn(paths[0], w.storyboard_paths)
        self.assertTrue(Path(paths[1]).exists())
        w.perform_undo()
        self.assertEqual(w.storyboard_paths, before)

    def test_drag_handles_and_single_clip_default(self):
        from PyQt6.QtCore import Qt, QPoint
        from PyQt6.QtTest import QTest
        from moviepy import ColorClip
        w, lane = self.w, self.lane
        w.audio_duration = 48
        w._sync_timeline()
        w.ent_main_trim_start.setText("00:17")
        w.ent_main_trim_start.editingFinished.emit()
        w.seek_to(31.25)
        path = str(self.folder / "loop.mp4")
        with ColorClip((160, 90), (0, 0, 200), duration=2) as video:
            video.write_videofile(path, fps=5, audio=False, logger=None)
        w.place_media(path, 17)
        self.assertEqual(lane.mode.currentIndex(), 0)
        def pos(t):
            return QPoint(round(w.timeline._sec_to_x(t)), 18)
        def bounds():
            clips = [s for s in lane.track() if not s.get("fill")]
            self.assertEqual(len(clips), 1)
            self.assertEqual(clips[0]["path"], path)
            return clips[0]["start_sec"], clips[0]["end_sec"]
        def drag(a, b, start, end):
            left, no = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
            original = bounds()
            QTest.mousePress(lane, left, no, pos(a))
            QTest.mouseMove(lane, pos(b))
            self.assertEqual(bounds(), original)
            self.assertIsNotNone(lane.adjust_preview)
            shown = lane.ghosts[0]
            QTest.mouseRelease(lane, left, no, pos(b))
            self.assertEqual(bounds(), shown)
            self.assertAlmostEqual(shown[0], start, delta=.09)
            self.assertAlmostEqual(shown[1], end, delta=.09)
            self.assertEqual(w._get_main_trim_range(), (17, None))
            self.assertEqual(w.preview_time, 31.25)
            self.assertEqual(w.timeline._cur_time, 31.25)
        self.assertEqual(bounds(), (17, 19))
        drag(19, 48, 17, 48)
        drag(24, 28, 21, 48)
        drag(48, 34, 21, 34)
        drag(34, 39, 21, 39)
        drag(21, 24, 24, 39)
        drag(24, 19, 19, 39)
        drag(25, 29, 23, 43)
        drag(29, 23, 17, 37)
        drag(37, 48, 17, 48)
        w.perform_undo()
        self.assertAlmostEqual(bounds()[1], 37, delta=.09)
        w.perform_redo()
        self.assertEqual(bounds(), (17, 48))

    def test_drop_fills_only_remaining_gap_from_mouse(self):
        from PyQt6.QtCore import Qt, QPointF, QMimeData
        from PyQt6.QtGui import QDropEvent
        from PIL import Image

        w, lane = self.w, self.lane
        w.audio_duration = 48
        w._sync_timeline()
        w.seek_to(6)
        paths = [str(self.folder / f"{name}.png") for name in "ABCD"]
        for path in paths:
            Image.new("RGB", (160, 90), "red").save(path)
        w.media_bin.add(paths)
        listing = w.media_bin.listing
        listing.setCurrentRow(w.media_bin.paths.index(paths[3]))
        mime = QMimeData()

        class Drop(QDropEvent):
            def source(self):
                return listing

        def drop(at, stop, hard=True):
            ev = Drop(QPointF(w.timeline._sec_to_x(at), 17), Qt.DropAction.CopyAction,
                      mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
            before = lane.track()
            lane.dragMoveEvent(ev)
            self.assertEqual(lane.ghosts, [(at, stop)])
            self.assertEqual(lane.track(), before)
            lane.dropEvent(ev)
            shot = lane.track()[min(lane.selected)]
            self.assertEqual((shot["path"], shot["start_sec"], shot["end_sec"]),
                             (paths[3], at, stop))
            self.assertEqual(shot["hard_cut"], hard)
            self.assertEqual(w.preview_time, 6)
            w.perform_undo()
            self.assertEqual(lane.track(), before)

        drop(17, 27)
        w.apply_shots([dict(path=paths[0], start_sec=0),
                       dict(path=paths[1], start_sec=30, fill=True)], "原鏡止於 30 秒")
        before = lane.track()
        drop(17, 27, hard=False)
        w.perform_redo()
        self.assertEqual(lane.track(), [
            dict(before[0], end_sec=17),
            dict(path=paths[3], start_sec=17, end_sec=27, hard_cut=False, auto_transition=True),
            edits.tail(before, 0, 27),
            before[1],
        ])
        w.perform_undo()
        w.apply_shots([dict(path=paths[0], start_sec=0),
                       dict(path=paths[1], start_sec=10, fill=True),
                       dict(path=paths[1], start_sec=20, fill=True),
                       dict(path=paths[2], start_sec=30)], "準備空白")
        original = lane.track()
        self.assertFalse(lane.drop_span(10.2))
        self.assertFalse(lane.drop_span(29.8))
        drop(17, 27)
        w.perform_redo()
        result = lane.track()
        self.assertEqual(result[0], original[0])
        self.assertEqual(result[1], dict(original[1], end_sec=17))
        self.assertEqual(result[-1], original[-1])
        w.perform_undo()
        drop(8, 10, hard=False)
        self.assertFalse(lane.drop_span(9.8))
        lane.selected = {2}
        lane.run("lock")
        drop(17, 20)
        w.perform_undo()
        w.ent_main_trim_end.setText("26")
        w.ent_main_trim_end.editingFinished.emit()
        drop(17, 26)

    def test_fixed_cut_video_drag_preserves_trim_and_cursor(self):
        from PyQt6.QtCore import Qt, QPoint, QPointF, QMimeData
        from PyQt6.QtTest import QTest
        from PyQt6.QtGui import QDropEvent
        from moviepy import ColorClip
        from PIL import Image
        from unittest.mock import patch

        w, lane = self.w, self.lane
        w.audio_duration = 52
        w._sync_timeline()
        w.ent_main_trim_start.setText("00:17")
        w.ent_main_trim_start.editingFinished.emit()
        w.seek_to(31.25)
        paths = [str(self.folder / name) for name in ("A.png", "B.png", "C.mp4")]
        for path in paths[:2]:
            Image.new("RGB", (160, 90), "red").save(path)
        with ColorClip((160, 90), (0, 0, 200), duration=14) as video:
            video.write_videofile(paths[2], fps=5, audio=False, logger=None)
        w.media_bin.add(paths)
        listing = w.media_bin.listing
        left, no = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
        mime = QMimeData()

        class Drop(QDropEvent):
            def source(self):
                return listing

        def pos(t):
            return QPoint(round(w.timeline._sec_to_x(t)), 17)

        def verify():
            self.assertEqual(w.ent_main_trim_start.text(), "00:17")
            self.assertEqual(w.preview_time, 31.25)
            self.assertEqual(w.timeline._cur_time, 31.25)
            self.assertEqual(w._get_main_trim_range(), (17, None))

        with patch.object(w, "seek_to", wraps=w.seek_to) as seek:
            for path, t in zip(paths, (2, 27, 37)):
                listing.setCurrentRow(w.media_bin.paths.index(path))
                ev = Drop(QPointF(w.timeline._sec_to_x(t), 17), Qt.DropAction.CopyAction, mime, left, no)
                lane.dragMoveEvent(ev)
                self.assertEqual(lane.marker, max(t, 17))
                lane.dropEvent(ev)
                verify()
            cuts = [s["start_sec"] for s in lane.track()]
            self.assertEqual(cuts, [0, 17, 27, 37, 51])
            self.assertFalse(lane.track()[3]["hard_cut"])
            self.assertEqual(lane.mode.currentIndex(), 0)
            QTest.mouseClick(lane, left, no, pos(30))
            verify()
            QTest.mousePress(lane, left, no, pos(40))
            QTest.mouseMove(lane, pos(18))
            self.assertEqual(lane.marker, 17)
            self.assertEqual(w.storyboard_paths[1:-1], paths)
            self.assertEqual([s["path"] for s in lane.order_preview[0]][1:-1], paths[2:] + paths[:2])
            QTest.mouseRelease(lane, left, no, pos(18))
            self.assertEqual(w.storyboard_paths[1:-1], paths[2:] + paths[:2])
            self.assertEqual([s["start_sec"] for s in lane.track()], cuts)
            verify()
            w.perform_undo()
            self.assertEqual(w.storyboard_paths[1:-1], paths)
            verify()
            w.perform_redo()
            verify()
            QTest.keyClick(lane, Qt.Key.Key_Right, Qt.KeyboardModifier.AltModifier)
            self.assertEqual(w.storyboard_paths[1:-1], [paths[0], paths[2], paths[1]])
            QTest.keyClick(lane, Qt.Key.Key_Left, Qt.KeyboardModifier.AltModifier)
            self.assertEqual(w.storyboard_paths[1:-1], paths[2:] + paths[:2])
            w.timeline._zoom = 2
            w.timeline._view_start = 16
            QTest.mousePress(lane, left, no, pos(30))
            QTest.mouseMove(lane, pos(40))
            w.timeline.set_current_time(41)
            self.assertEqual(w.timeline._view_start, 16)
            w.timeline.set_current_time(w.preview_time)
            QTest.mouseRelease(lane, left, no, pos(40))
            self.assertFalse(w.timeline._video_drag_active)
            self.assertEqual([s["start_sec"] for s in lane.track()], cuts)
            self.assertEqual(w.storyboard_paths[1:-1], [paths[2], paths[1], paths[0]])
            verify()
            seek.assert_not_called()

    def test_main_trim_preview(self):
        from unittest.mock import Mock, patch
        from PyQt6.QtTest import QTest
        from PyQt6.QtCore import Qt

        w = self.w
        w.audio_duration = 60
        w.ent_audio.setText("mock.wav")
        player = Mock(is_playing=False)
        with patch.object(w, "audio_player", player), patch.object(
            w.timeline, "set_current_time", wraps=w.timeline.set_current_time
        ) as cursor, patch.object(w, "update_live_preview") as preview:
            w.ent_main_trim_start.selectAll()
            QTest.keyClicks(w.ent_main_trim_start, "00:17")
            QTest.keyClick(w.ent_main_trim_start, Qt.Key.Key_Return)
            self.assertEqual(w.preview_time, 17)
            cursor.assert_called_with(17)
            preview.assert_called()
            w.seek_to(0)
            w.start_preview_playback()
            player.play.assert_called_with(17)
            w.stop_preview_playback()
            w.seek_to(23)
            w.start_preview_playback()
            player.play.assert_called_with(23)
            w.ent_main_trim_end.setText("00:30")
            player.is_playing = True
            player.current_time.return_value = 30.02
            player.stop.side_effect = lambda: setattr(player, "is_playing", False)
            w._on_playback_tick_inner()
            self.assertEqual(w.preview_time, 30)
            w.start_preview_playback()
            player.play.assert_called_with(17)
            w.stop_preview_playback()
            w.preview_mode = "short"
            w.seek_to(5)
            w.start_preview_playback()
            player.play.assert_called_with(5)
            w.stop_preview_playback()
            w.set_preview_mode("main")
            self.assertEqual(w.preview_time, 17)
            w._reset_main_trim()
            self.assertEqual(w.preview_time, 0)

    def test_qt_drop_drag_keys_and_restore(self):
        from PyQt6.QtCore import Qt, QPoint, QPointF, QMimeData
        from PyQt6.QtTest import QTest
        from PyQt6.QtGui import QDropEvent
        from PIL import Image

        w, lane = self.w, self.lane
        w.audio_duration = 30
        w._sync_timeline()
        paths = [str(self.folder / f"{i}.png") for i in range(3)]
        for p, color in zip(paths, ["red", "green", "blue"]):
            Image.new("RGB", (64, 36), color).save(p)
        w.media_bin.add(paths)
        listing = w.media_bin.listing

        class Drop(QDropEvent):
            def source(self):
                return listing

        left = Qt.MouseButton.LeftButton
        ctrl = Qt.KeyboardModifier.ControlModifier
        shift = Qt.KeyboardModifier.ShiftModifier
        no = Qt.KeyboardModifier.NoModifier

        def pos(t):
            return QPoint(round(w.timeline._sec_to_x(t)), 18)

        mime = QMimeData()
        for i, t in enumerate((0, 5, 10, 15, 20, 25)):
            listing.setCurrentRow(i % 3)
            ev = Drop(QPointF(pos(t)), Qt.DropAction.CopyAction, mime, left, no)
            lane.dropEvent(ev)
            self.assertTrue(ev.isAccepted())
        self.assertEqual(w.storyboard_paths, paths * 2)
        self.assertEqual(listing.count(), 3)
        lane.mode.setCurrentIndex(1)  # Explicit time/overwrite mode
        lane.snap.setChecked(False)

        def drag(a, b, mod=no):
            QTest.mousePress(lane, left, mod, pos(a))
            QTest.mouseMove(lane, pos(b))
            QTest.mouseRelease(lane, left, mod, pos(b))

        lane.mode.setCurrentIndex(2)  # Explicit rolling edit
        drag(5, 6)
        lane.mode.setCurrentIndex(1)
        self.assertAlmostEqual(lane.track()[1]["start_sec"], 6, delta=0.06)
        drag(7, 12)
        self.assertEqual(lane.track()[1].get("fill"), True)
        w.perform_undo()
        self.assertEqual(w.storyboard_paths, paths * 2)
        drag(7, 12, ctrl)
        self.assertEqual(w.storyboard_paths.count(paths[1]), 3)
        w.perform_undo()
        QTest.mouseClick(lane, left, no, pos(7))
        QTest.keyClick(lane, Qt.Key.Key_C, ctrl)
        w.seek_to(21)
        QTest.keyClick(lane, Qt.Key.Key_V, ctrl)
        self.assertEqual(w.storyboard_paths.count(paths[1]), 3)
        w.perform_undo()
        w.seek_to(13)
        QTest.keyClick(lane, Qt.Key.Key_B, ctrl)
        self.assertEqual(len(lane.track()), 7)
        QTest.keyClick(lane, Qt.Key.Key_Delete)
        self.assertTrue(lane.track()[3].get("fill"))
        w.perform_undo()
        QTest.mouseClick(lane, left, no, pos(2))
        QTest.mouseClick(lane, left, shift, pos(8))
        QTest.keyClick(lane, Qt.Key.Key_G, ctrl)
        self.assertTrue(lane.track()[0].get("group"))
        QTest.keyClick(lane, Qt.Key.Key_L, ctrl)
        self.assertTrue(lane.track()[1].get("locked"))
        lane.snap.setChecked(True)
        w.timeline._beats = [11.0]
        w.timeline._subtitles = [(17.0, 18.0, "test", 1)]
        self.assertEqual(lane.snap_time(11.02), 11)
        self.assertEqual(lane.snap_time(17.02), 17)

    def test_closing_gap_rechecks_image_transition_unless_manual(self):
        from PIL import Image

        w, lane = self.w, self.lane
        w.audio_duration = 32
        for t, color in [(0, "red"), (15, "blue")]:
            path = str(self.folder / (color + ".png"))
            Image.new("RGB", (64, 36), color).save(path)
            w.place_media(path, t)

        def trim(end):
            track, i = edits.adjust_clip(lane.track(), 0, 1, end, 0, 32)
            lane.commit(track, "trim", {i})

        self.assertTrue(lane.track()[2]["hard_cut"])
        trim(15)
        self.assertFalse(lane.track()[1]["hard_cut"])
        trim(10)
        self.assertTrue(lane.track()[2]["hard_cut"])
        trim(15)
        lane.selected = {1}
        lane.batch_set("hard_cut", True)
        trim(10)
        trim(15)
        self.assertTrue(lane.track()[1]["hard_cut"])

    def test_image_transition_sampling_and_legacy_undo(self):
        from PIL import Image

        w, lane = self.w, self.lane
        w.audio_duration = 35
        for t, color in [(0, "red"), (10, "blue"), (25, "green")]:
            path = str(self.folder / (color + ".png"))
            Image.new("RGB", (64, 36), color).save(path)
            w.place_media(path, t)

        def sample():
            return sample_storyboard_blend_ex(w.storyboard_schedule, 9.525,
                                              shots=w.storyboard_items)

        self.assertAlmostEqual(sample()[-1], .5)
        self.assertTrue(lane.track()[3]["hard_cut"])
        lane.selected = {1}
        lane.batch_set("hard_cut", True)
        self.assertIsNone(sample()[2])
        w.btn_clip_transitions.click()
        self.assertAlmostEqual(sample()[-1], .5)
        self.assertTrue(lane.track()[3]["hard_cut"])
        w.perform_undo()
        self.assertIsNone(sample()[2])

    def test_first_drop_at_nonzero_and_both_outer_edges(self):
        from PIL import Image

        w = self.w
        src = str(self.folder / "image.png")
        Image.new("RGB", (160, 90), "red").save(src)
        w.audio_duration = 30
        w.place_media(src, 12)
        self.assertEqual(self.lane.track()[1]["start_sec"], 12)
        w.perform_undo()
        self.assertEqual(self.lane.track(), [])
        w.place_media(src, 0)
        panel = self.lane.inspector
        panel.fields["start_sec"].setValue(3)
        panel.fields["end_sec"].setValue(18)
        panel.apply()
        self.assertEqual([s["start_sec"] for s in self.lane.track()], [0, 3, 18])
        self.assertTrue(self.lane.track()[-1].get("fill"))

    def test_tenth_clip_preview_and_encoded_mp4(self):
        import cli
        import numpy as np
        from moviepy import ColorClip, concatenate_videoclips, VideoFileClip
        from PIL import Image
        from core.render_engine import render_mv_video

        w = self.w
        img, vid, wav, out = [
            str(self.folder / name)
            for name in ["red.png", "source.mp4", "audio.wav", "result.mp4"]
        ]
        Image.new("RGB", (160, 90), "red").save(img)
        seq = concatenate_videoclips(
            [
                ColorClip((160, 90), color=c, duration=1)
                for c in [(0, 0, 255), (0, 255, 0)]
            ]
        )
        seq.write_videofile(vid, fps=10, logger=None)
        seq.close()
        with wave.open(wav, "wb") as f:
            f.setparams((1, 2, 22050, 0, "NONE", ""))
            f.writeframes(bytes(22050 * 2 * 12))
        w.audio_duration = 12
        shots = [
            dict(path=img if i % 2 == 0 else vid, start_sec=float(i), hard_cut=True)
            for i in range(10)
        ]
        w.apply_shots(shots, "測試")
        lane = w.video_lane
        lane.selected = {9}
        lane.refresh()
        panel = lane.inspector
        for k, val in [("clip_in", 1.1), ("clip_out", 1.9), ("speed", 0.5)]:
            panel.fields[k].setValue(val)
        panel.apply()
        self.assertEqual(w.storyboard_items[9]["clip_in"], 1.1)
        self.assertNotIn("clip_in", w.storyboard_items[1])
        from core.remotion_bridge import _stage_storyboard_clips

        stage = self.folder / "job"
        stage.mkdir()
        staged = _stage_storyboard_clips(
            {"storyboard_items": w.storyboard_items}, stage, "job", 7, 4
        )
        self.assertEqual(len(staged), 3)
        self.assertEqual(staged[-1]["sourceIn"], 1.1)
        self.assertEqual(staged[-1]["sourceOut"], 1.9)
        self.assertEqual(staged[-1]["speed"], 0.5)
        self.assertTrue(staged[-1]["hardCut"])
        cfg = cli.build_default_style_cfg(
            aspect_ratio="16:9",
            fps=5,
            quality_mode="fast",
            enable_gpu=False,
            enable_subtitles=False,
        )
        cfg.update(
            storyboard_items=w.storyboard_items,
            enable_wave=False,
            enable_cd=False,
            enable_pb=False,
            enable_vignette=False,
            enable_scrim=False,
            bg_dim=0,
            bg_motion="static",
            enable_intro_card=False,
        )
        render_mv_video(
            audio_path=wav,
            visual_path=img,
            cd_cover_path="",
            song_title="test",
            output_path=out,
            full_subtitles=[],
            style_cfg=cfg,
            start_sec=7,
            end_sec=11,
            enable_parallel=False,
        )

        def channel(frame):
            return int(np.argmax(np.asarray(frame)[:, :, :3].mean(axis=(0, 1))))

        with VideoFileClip(out, audio=False) as result:
            for t, color in [(7.4, 2), (8.4, 0), (9.4, 1), (10.4, 1)]:
                preview = w._render_preview_background(
                    False, t, 320, 180, 0.25, 0, 0.0, (255, 255, 255)
                )
                self.assertEqual(channel(preview), color, t)
                self.assertEqual(channel(result.get_frame(t - 7)), color, t)

    def test_export_at_17(self):
        import cli
        import lyrics_aligner
        import numpy as np
        from moviepy import VideoFileClip, ColorClip, concatenate_videoclips
        from PIL import Image
        from core.render_engine import render_mv_video

        w = self.w
        import subprocess
        root = self.folder
        wav, red, blue, video, normal, fast = [
            str(root / name) for name in ("tone.wav", "before.png", "after.png",
                                          "source.mp4", "normal.mp4", "fast.mp4")]
        sr = 44100
        t = np.arange(sr * 20) / sr
        tone = np.sin(2 * np.pi * t * np.where(t < 17, 440, 880))
        with wave.open(wav, "wb") as f:
            f.setparams((1, 2, sr, 0, "NONE", ""))
            f.writeframes((tone * 16000).astype("<i2").tobytes())
        colors = [(200, 0, 0), (0, 0, 200)]
        for img, color in zip((red, blue), colors):
            Image.new("RGB", (320, 180), color).save(img)
        with concatenate_videoclips([
            ColorClip((320, 180), color, duration=dur)
            for color, dur in zip(colors, (17, 3))
        ]) as seq:
            seq.write_videofile(video, fps=5, audio=False, logger=None)
        w.audio_duration = 20
        w.ent_main_trim_start.setText("00:17")
        w.ent_main_trim_end.clear()
        start, end = w._get_main_trim_range()
        self.assertEqual((start, end), (17, None))
        from unittest.mock import patch
        w.ent_visual.setText(video)
        w.ent_short_visual.setText(video)
        with patch.object(w, "_get_active_short_time_range", return_value=(17, 20)):
            for is_short, dominant in [(False, 2), (True, 0)]:
                preview = w._render_preview_background(
                    is_short, start, 320, 180, 0.25, 0, 0.0, (255, 255, 255))
                self.assertEqual(np.asarray(preview)[:, :, :3].mean(axis=(0, 1)).argmax(), dominant)
        w._close_preview_video()
        cfg = cli.build_default_style_cfg(aspect_ratio="16:9", fps=5,
            quality_mode="fast", enable_gpu=False, enable_subtitles=True)
        cfg.update(storyboard_items=[dict(path=p, start_sec=s, hard_cut=True)
                                     for p, s in [(red, 0), (blue, 17)]],
                   enable_wave=False, enable_cd=False, enable_pb=False,
                   enable_vignette=False, enable_scrim=False, bg_dim=0,
                   bg_motion="static", enable_intro_card=False)
        lines = [(1, 2, "BEFORE"), (17.4, 18.6, "AFTER")]
        render_mv_video(wav, red, "", "", normal, lines, cfg, start_sec=start,
                        end_sec=end, enable_parallel=False)
        sliced = w._slice_export_lines_for_range(
            [dict(start=a, end=b, text=c) for a, b, c in lines], start, 20)
        self.assertEqual([row["text"] for row in sliced], ["AFTER"])
        self.assertAlmostEqual(sliced[0]["start"], 0.4)
        ass = lyrics_aligner.format_ass(sliced, width=640, height=360, font_size=36)
        lyrics_aligner.fast_burn_subtitles_ffmpeg(
            wav, video, fast, ass, width=640, height=360, fps=5, use_gpu=False,
            bg_motion="static", start_sec=start, clip_dur=w.audio_duration-start)
        single = str(root / "single.mp4")
        cfg.update(storyboard_items=[], video_loop_mode="loop")
        render_mv_video(wav, video, "", "", single, lines, cfg, start_sec=start,
                        end_sec=end, enable_parallel=False)
        short = str(root / "short.mp4")
        loop = str(root / "loop.mp4")
        with concatenate_videoclips([
            ColorClip((320, 180), color, duration=dur)
            for color, dur in zip(colors, (1, 3))
        ]) as seq:
            seq.write_videofile(short, fps=5, audio=False, logger=None)
        lyrics_aligner.fast_burn_subtitles_ffmpeg(
            wav, short, loop, ass, width=640, height=360, fps=5, use_gpu=False,
            bg_motion="static", start_sec=start, clip_dur=w.audio_duration-start)
        vertical = str(root / "vertical.mp4")
        vertical_fast = str(root / "vertical_fast.mp4")
        spec = w._build_short_job_spec(video, str(root), "test", suffix="short")
        short_cfg = w._build_short_style_cfg(cfg, spec)
        self.assertTrue(short_cfg["clip_relative_background"])
        short_cfg.update(enable_cd=False, enable_wave=False, enable_pb=False,
                         enable_short_cta=False, fade_sec=0)
        render_mv_video(wav, video, "", "", vertical, lines, short_cfg, start_sec=start,
                        end_sec=end, enable_parallel=False)
        lyrics_aligner.fast_burn_subtitles_ffmpeg(
            wav, video, vertical_fast, lyrics_aligner.format_ass(
                sliced, width=360, height=640, font_size=36),
            width=360, height=640, fps=5, use_gpu=False, bg_motion="static",
            start_sec=start, clip_dur=w.audio_duration-start, clip_relative_background=True)
        for output in (normal, fast, single, loop, vertical, vertical_fast):
            with self.subTest(output=output), VideoFileClip(output, audio=False) as result:
                self.assertAlmostEqual(result.duration, 3, delta=0.1)
                pcm = subprocess.check_output([
                    lyrics_aligner.get_ffmpeg_exe(), "-v", "error", "-i", output,
                    "-t", "0.25", "-ac", "1", "-ar", str(sr), "-f", "s16le", "-"
                ])
                samples = np.frombuffer(pcm, dtype="<i2")
                self.assertEqual(len(samples), sr // 4)
                freq = np.argmax(abs(np.fft.rfft(samples))) * 4
                self.assertAlmostEqual(freq, 880, delta=4)
                frame = result.get_frame(0)
                expected = 0 if output in (vertical, vertical_fast) else 2
                self.assertEqual(np.argmax(frame.mean(axis=(0, 1))), expected)
                def white(time):
                    return (result.get_frame(time).min(axis=2) > 190).sum()
                self.assertGreater(white(1), max(white(0), white(2.6)) + 20)

    def test_ctrl_a_excludes_fill_slots(self):
        import tempfile
        from PIL import Image
        from PyQt6.QtCore import Qt
        from PyQt6.QtGui import QKeyEvent

        w, lane = self.w, self.lane
        w.audio_duration = 12.0
        with tempfile.TemporaryDirectory() as tmp:
            img = str(Path(tmp) / "shot.png")
            Image.new("RGB", (32, 32), "blue").save(img)
            w.apply_shots([
                {"path": w.track_background(), "start_sec": 0.0, "end_sec": 4.0, "fill": True},
                {"path": img, "start_sec": 4.0, "end_sec": 8.0},
                {"path": w.track_background(), "start_sec": 8.0, "end_sec": 12.0, "fill": True},
            ], "test")
            ev = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
            lane.keyPressEvent(ev)
            self.assertEqual(lane.selected, {1})
            for idx in lane.selected:
                self.assertFalse(lane.track()[idx].get("fill"))
