"""The live preview shows the same opener, on the same frames, as the export."""

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PIL import Image

from core.cinematic.prelude import frames_before_lyrics, prepare, return_fade_frames
from core.video_reader import open_video
from tests.test_output_integrity import ffmpeg
from tests.test_shot_camera import photo


class PreludePreviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp.name)
        cls.pictures = cls.root / "圖片"
        cls.pictures.mkdir()
        for n in range(5):
            photo(n, (960, 540)).save(cls.pictures / f"{n}.png")
        cls.audio = str(cls.root / "song.wav")
        ffmpeg("-f", "lavfi", "-i", "sine=220:d=12", cls.audio)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def setUp(self):
        from PyQt6 import sip
        from PyQt6.QtWidgets import QApplication
        from studio_app import DreamerStudioWindow
        self.app = QApplication.instance() or QApplication([])
        self.w = w = DreamerStudioWindow(prompt_session=False)
        self.addCleanup(lambda: (self.close(), sip.delete(w)))
        w.save_session_state = w.save_last_config = lambda: None
        w.start_new_workspace(confirm=False, persist=False)
        w.ent_audio.setText(self.audio)
        w.audio_duration = 12.0
        w.ent_song_title.setText("測試歌")
        w.txt_lyrics.setPlainText("[00:03.00]第一句\n[00:06.00]第二句")
        w.apply_shots([dict(path=str(self.pictures / "0.png"), start_sec=0)], "setup")
        self.p = w.prelude_preview
        self.p.timer.stop()  # The tests call poll themselves.
        self.p.folder = Path(tempfile.mkdtemp(dir=self.root))

    def close(self):
        while not self.w.close():
            self.app.processEvents()
            time.sleep(.05)
            if self.w._join_bg_threads(timeout_sec=5):
                self.w.close()
                break

    def build(self):
        self.p.poll()
        self.p.poll()
        deadline = time.time() + 60
        while self.p.reader is None and "製作中" in self.w.prelude_state.text() and time.time() < deadline:
            self.app.processEvents()
            time.sleep(.02)
        self.assertIsNotNone(self.p.reader, self.w.prelude_state.text())

    def shown(self, t):
        self.w.preview_time = t
        with mock.patch.object(self.w.canvas, "set_frame_pil") as drawn:
            self.w.update_live_preview()
            return drawn.call_args.args[0]

    def test_matches_the_exported_opener_then_fades_into_the_mv(self):
        plain = np.asarray(self.shown(2.1).convert("RGB"), np.float32)
        self.w.sw_prelude.setChecked(True)
        self.build()
        with tempfile.TemporaryDirectory() as folder:
            cfg = self.w._collect_render_style_cfg()
            subs, _ = self.w._get_cached_subtitles()
            path, count = prepare(cfg, self.audio, self.w.ent_visual.text(), "測試歌", subs, 0, 12, folder,
                                  lambda *_: None, None)
            self.assertEqual((count, self.p.count), (60, 60))
            with open_video(path, audio=False) as export:
                for n in (0, 10, 25, 33, 40, 50, 59):
                    image = self.shown(n / 30)
                    want = Image.fromarray(export.get_frame((n + .3) / 30)).resize(image.size, Image.BILINEAR)
                    diff = np.abs(np.asarray(image, np.float32) - np.asarray(want, np.float32)).mean()
                    self.assertLess(diff, 6, n)
        self.assertIsNone(self.w.last_wave_bbox)
        fade = return_fade_frames(cfg, 30)
        self.assertEqual(self.p.frame(60 / 30, 64, 36, True), (None, 1 / fade))
        n = 63  # 2.1 seconds
        got = np.asarray(self.shown(2.1).convert("RGB"), np.float32)
        self.assertLess(np.abs(got - plain * (n - 60 + 1) / fade).mean(), 1.5)
        self.assertEqual(self.p.frame(5, 64, 36, True), (None, 1.0))

    def test_quiet_style_dissolves_like_the_export(self):
        w = self.w
        w.sw_prelude.setChecked(True)
        w.cb_prelude_style.setCurrentIndex(w.cb_prelude_style.findData("quiet"))
        w.ent_prelude_credit.setText("演唱 某某")
        self.assertTrue(w.ent_prelude_credit.isEnabled())
        self.build()
        first = self.p.key
        self.assertEqual((self.p.count, self.p.fade), (60, 27))
        opener, middle, mv = (np.asarray(self.shown(n / 30).convert("RGB"), np.float32) for n in (59, 73, 95))
        self.assertGreater(np.abs(opener - mv).mean(), 3)
        w.sw_prelude.setChecked(False)
        plain = np.asarray(self.shown(73 / 30).convert("RGB"), np.float32)
        w.sw_prelude.setChecked(True)
        part = 14 / 28
        self.assertLess(np.abs(middle - (opener * (1 - part) + plain * part)).mean(), 2)
        w.ent_prelude_credit.setText("")
        self.p.poll()
        self.p.poll()
        self.assertNotEqual(self.p.key, first)

    def test_colour_and_weather_rebuild_the_preview_and_are_saved(self):
        w = self.w
        w.sw_prelude.setChecked(True)
        self.build()
        keys = [self.p.key]
        before = np.asarray(self.shown(1.0).convert("RGB"), np.float32)
        for box, value in ((w.cb_prelude_colour, "picture"), (w.cb_prelude_weather, "snow")):
            box.setCurrentIndex(box.findData(value))
            self.build()
            keys.append(self.p.key)
            after = np.asarray(self.shown(1.0).convert("RGB"), np.float32)
            self.assertGreater(np.abs(after - before).mean(), .1, value)
            before = after
        self.assertEqual(len(set(keys)), 3)
        saved = w._build_session_snapshot_dict()
        self.assertEqual((saved["prelude_colour"], saved["prelude_weather"]), ("picture", "snow"))
        self.assertEqual(w._collect_render_style_cfg()["prelude_weather"], "snow")
        w._restore_prelude({})  # Projects from before keep the designed look.
        self.assertEqual((w.cb_prelude_colour.currentData(), w.cb_prelude_weather.currentData()), ("style", "none"))
        w._restore_prelude(saved)
        self.assertEqual((w.cb_prelude_colour.currentData(), w.cb_prelude_weather.currentData()), ("picture", "snow"))

    def test_op_styles_follow_the_trim_point(self):
        w = self.w
        w.sw_prelude.setChecked(True)
        w.cb_prelude_style.setCurrentIndex(w.cb_prelude_style.findData("op1"))
        with mock.patch.object(w, "_get_main_trim_range", return_value=(1.0, None)):
            self.build()
            self.assertEqual(self.p.count, 30)
            self.assertIsNone(self.p.frame(.5, 64, 36, True)[0])
            self.assertIsNotNone(self.p.frame(1.0, 64, 36, True)[0])
            self.assertEqual(self.p.frame(2.0, 64, 36, True), (None, 1.0))

    def test_moving_the_subject_rebuilds_the_preview_and_can_be_undone(self):
        from core.cinematic.subject import picture_id
        w = self.w
        w.sw_prelude.setChecked(True)
        self.assertFalse(w.btn_prelude_subjects.isEnabled())  # The classic pages have no aimed camera.
        w.cb_prelude_style.setCurrentIndex(w.cb_prelude_style.findData("op2"))
        self.assertTrue(w.btn_prelude_subjects.isEnabled())
        self.build()
        first, before = self.p.key, np.asarray(self.shown(1.0).convert("RGB"), np.float32)
        marks = {picture_id(p): [.1, .15] for p in self.pictures.glob("*.png")}

        def choose(dialog):
            dialog.marks = dict(marks)
            return True
        with mock.patch("studio.subject_dialog.SubjectDialog.exec", choose):
            w.btn_prelude_subjects.click()
        self.assertEqual(w._prelude_settings()["prelude_marks"], marks)
        self.assertEqual(w._collect_render_style_cfg()["prelude_marks"], marks)
        self.build()
        self.assertNotEqual(self.p.key, first)
        after = np.asarray(self.shown(1.0).convert("RGB"), np.float32)
        self.assertGreater(np.abs(after - before).mean(), 2)
        w.perform_undo()
        self.assertEqual(w.prelude_marks, {})
        w._restore_prelude({"prelude_marks": marks})
        self.assertEqual(w.prelude_marks, marks)

    def test_changes_drop_the_old_opener_and_the_cache_is_reused(self):
        w = self.w
        w.sw_prelude.setChecked(True)
        self.build()
        first = self.p.key
        w.sp_prelude_gap.setValue(2.0)
        self.p.poll()
        self.assertIsNone(self.p.reader)
        self.p.poll()
        self.assertNotEqual(self.p.key, first)
        w.sp_prelude_gap.setValue(1.0)
        self.p.poll()
        self.p.poll()
        self.assertEqual(self.p.key, first)
        self.assertIsNotNone(self.p.reader)  # From the cache, without a new build.
        w.sw_prelude.setChecked(False)
        self.assertIsNone(self.p.frame(0, 64, 36, True)[0])
        self.p.poll()
        self.assertIsNone(self.p.reader)

    def test_problems_are_explained_and_short_video_is_unaffected(self):
        w = self.w
        w.ent_prelude.setText(str(self.root / "missing"))
        w.sw_prelude.setChecked(True)
        self.p.poll()
        self.assertIn("找不到", w.prelude_state.text())
        w.ent_prelude.setText("")
        with mock.patch("studio.prelude_preview.prepare", side_effect=RuntimeError("沒有 GPU")):
            self.p.poll()
            self.p.poll()
            deadline = time.time() + 5
            while "GPU" not in w.prelude_state.text() and time.time() < deadline:
                self.app.processEvents()
        self.assertIn("沒有 GPU", w.prelude_state.text())
        with mock.patch.object(self.p, "frame") as frame:
            w.preview_mode = "short"
            w.update_live_preview()
            frame.assert_not_called()

    def test_another_window_may_already_use_the_same_opener(self):
        w = self.w
        w.sw_prelude.setChecked(True)
        self.build()
        key, target = self.p.key, self.p._file(self.p.key)
        for n in range(13):
            (self.p.folder / f"{n}.mp4").touch()
            os.utime(self.p.folder / f"{n}.mp4", (n, n))
        problems = []
        self.p.built.connect(lambda _key, error: problems.append(error))
        cfg = self.p._spec()
        with open(self.p.folder / "0.mp4", "rb"):  # Windows refuses to delete or replace an open file.
            self.p._build(key, cfg[3], cfg[4], self.p.cancel)
        self.assertEqual(problems, [""])
        self.assertTrue(target.is_file())

    def test_an_export_or_closing_cancels_the_build(self):
        w = self.w
        w.sw_prelude.setChecked(True)
        self.p.poll()
        self.p.poll()
        cancel = self.p.cancel
        w.is_rendering = True
        self.p.poll()
        w.is_rendering = False
        self.assertTrue(cancel.is_set())
        self.assertTrue(w._join_bg_threads(timeout_sec=20))
        self.assertEqual(list(self.p.folder.glob("*.mp4")), [])
        self.assertEqual(frames_before_lyrics([(3, 4, "a")]), 60)


if __name__ == "__main__":
    unittest.main()
