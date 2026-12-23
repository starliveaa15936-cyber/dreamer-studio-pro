"""Per-shot colour: one table for every engine, LUT files, and matching across the track."""

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PIL import Image

from core import shot_grade
from core.render_engine import _build_frame_renderer, _safe_close_clip
from tests.test_output_integrity import ffmpeg
from tests.test_shot_camera import SIZE, close, compositor, photo

LOOK = dict(exposure=18, contrast=20, saturation=-30, temperature=35, tint=-10)


def cube(path, change, size=17, extra=""):
    axis = np.linspace(0, 1, size)
    with open(path, "w", encoding="utf-8") as f:
        f.write(f'# test\nTITLE "x"\n{extra}LUT_3D_SIZE {size}\n')
        for b in axis:
            for g in axis:
                for r in axis:
                    f.write("%f %f %f\n" % change(r, g, b))
    return str(path)


class TableTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def values(self, shot, colour):
        return shot_grade.apply(Image.new("RGB", (4, 4), colour), shot).getpixel((1, 1))

    def test_nothing_set_means_nothing_done(self):
        image = photo()
        for shot in ({}, dict(exposure=0, tint=0), dict(lut="", lut_strength=100), dict(lut="missing.cube")):
            self.assertIs(shot_grade.apply(image, shot), image)

    def test_each_slider_moves_the_right_way(self):
        grey, skin = (120, 120, 120), (190, 140, 120)
        self.assertGreater(self.values(dict(exposure=50), grey)[0], 160)
        self.assertLess(self.values(dict(exposure=-50), grey)[0], 90)
        self.assertGreater(self.values(dict(contrast=60), (180,) * 3)[0], 185)
        self.assertLess(self.values(dict(contrast=60), (60,) * 3)[0], 50)
        r, g, b = self.values(dict(saturation=-100), skin)
        self.assertLessEqual(max(r, g, b) - min(r, g, b), 1)
        r, g, b = self.values(dict(temperature=60), grey)
        self.assertTrue(r > g > b)
        r, g, b = self.values(dict(tint=60), grey)
        self.assertTrue(r > g < b)

    def test_cube_channel_order_strength_domain_and_1d(self):
        swap = cube(self.root / "交換.cube", lambda r, g, b: (b, r, g))
        self.assertEqual(self.values(dict(lut=swap), (10, 100, 200)), (200, 10, 100))
        half = self.values(dict(lut=swap, lut_strength=50), (10, 100, 200))
        np.testing.assert_allclose(half, (105, 55, 150), atol=1)
        self.assertEqual(self.values(dict(lut=swap, lut_strength=0), (10, 100, 200)), (10, 100, 200))
        wide = cube(self.root / "w.cube", lambda r, g, b: (r, g, b), extra="DOMAIN_MIN 0 0 0\nDOMAIN_MAX 2 2 2\n")
        np.testing.assert_allclose(self.values(dict(lut=wide), (200, 100, 40)), (100, 50, 20), atol=1)
        flat = self.root / "1d.cube"
        flat.write_text("LUT_1D_SIZE 3\n1 0 0\n0.5 0.5 0.25\n0 1 1\n", encoding="utf-8")
        np.testing.assert_allclose(self.values(dict(lut=str(flat)), (0, 255, 128)), (255, 255, 64), atol=2)

    def test_bad_cube_files_are_refused_with_a_reason(self):
        for n, text in enumerate(("", "hello", "LUT_3D_SIZE 2\n0 0 0\n", "LUT_3D_SIZE x\n", "LUT_1D_SIZE 2\n0 0 nan\n1 1 1\n",
                                  "LUT_3D_SIZE 9999\n0 0 0\n", "DOMAIN_MAX 0 0 0\nLUT_1D_SIZE 2\n0 0 0\n1 1 1\n")):
            path = self.root / f"{n}.cube"
            path.write_text(text, encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "無法使用 LUT"):
                shot_grade.load_cube(str(path))
            self.values(dict(lut=str(path), exposure=10), (9, 9, 9))  # A render carries on with the sliders.

    def test_edited_cube_file_is_read_again(self):
        path = cube(self.root / "a.cube", lambda r, g, b: (r, g, b), 2)
        self.assertEqual(self.values(dict(lut=path), (10, 100, 200)), (10, 100, 200))
        cube(path, lambda r, g, b: (1 - r, 1 - g, 1 - b), 2)
        os.utime(path, (1, 1))
        self.assertEqual(self.values(dict(lut=path), (10, 100, 200)), (245, 155, 55))

    def test_gpu_equals_cpu_on_both_sides_of_a_transition(self):
        comp, clear = compositor(self), Image.new("RGBA", SIZE)
        one, two = photo(1), photo(2)
        lut = dict(LOOK, lut=cube(self.root / "l.cube", lambda r, g, b: (r ** 1.4, g, b ** .7)), lut_strength=70)
        for a, b in ((LOOK, {}), ({}, lut), (lut, LOOK)):
            comp.set_background_image(one, key=1, slot="a")
            comp.set_background_image(two, key=2, slot="b")
            close(self, comp.compose_frame(clear, look=a), shot_grade.apply(one, a), 2.5)
            got = comp.compose_frame(clear, blend_ratio=.5, look=a, look_b=b)
            close(self, got, Image.blend(shot_grade.apply(one, a), shot_grade.apply(two, b), .5), 2.5)

    def test_all_export_paths_agree(self):
        picture = str(self.root / "a.png")
        photo().save(picture)
        video = str(self.root / "b.mp4")
        ffmpeg("-loop", "1", "-i", picture, "-t", "4", "-r", "30", "-c:v", "libx264", "-qp", "4", "-pix_fmt",
               "yuv444p", video)
        shots = [dict(path=picture, start_sec=0, **LOOK), dict(path=picture, start_sec=3),
                 dict(path=video, start_sec=6, zoom=1.3, **LOOK)]
        for motion in ("static", "breathe"):
            out = {}
            for gpu in (False, True):
                cfg = dict(aspect_ratio="16:9", bg_dim=20, enable_vignette=False, enable_scrim=False, bg_blur=0,
                           bg_motion=motion, enable_gpu=gpu, enable_cd=False, enable_wave=False, enable_pb=False,
                           enable_subtitles=False, storyboard_items=shots, wave_style="none", subtitle_effect="none",
                           enable_glow=False, sub_offset_x=0, sub_offset_y=0, sub_backdrop="none")
                with mock.patch("core.render_engine.get_canvas_size", return_value=SIZE):
                    frame, used = _build_frame_renderer(
                        np.zeros(22050 * 9), 22050, 9, picture, "", "", [], {}, cfg, 0, lambda: False,
                        storyboard_schedule=[(0, 3, 0), (3, 6, 1), (6, 9, 2)])
                try:
                    out[gpu] = [frame(t).astype(float) for t in (0, 1.5, 2.6, 4, 7)]
                finally:
                    for item in used:
                        _safe_close_clip(item)
            for cpu, gpu in zip(out[False], out[True]):
                self.assertLess(np.abs(cpu - gpu).mean(), 3, motion)
            self.assertGreater(np.abs(out[True][1] - out[True][3]).mean(), 5)

    def test_remotion_clips_are_graded(self):
        from core.remotion_bridge import _stage_storyboard_clips
        from core.video_reader import open_video
        picture = str(self.root / "a.png")
        Image.new("RGB", (320, 180), (120, 120, 120)).save(picture)
        cfg = dict(fps=5, storyboard_items=[dict(path=picture, start_sec=0, temperature=80)])
        (self.root / "job").mkdir()
        clip, = _stage_storyboard_clips(cfg, self.root / "job", "job", 0, 1)
        self.assertTrue(clip["baked"])
        with open_video(str(self.root / clip["file"]), audio=False) as video:
            r, _, b = video.get_frame(0).mean(axis=(0, 1))
        self.assertGreater(r, b + 40)


class MatchTests(unittest.TestCase):
    def test_a_shifted_copy_is_brought_back_to_the_reference(self):
        base = photo(3)
        for shift in (dict(exposure=-35), dict(temperature=50, tint=20), dict(contrast=-35, saturation=40), LOOK):
            changed = shot_grade.apply(base, shift)
            goal, sample = shot_grade.pixels([base]), shot_grade.pixels([changed])
            fixed = shot_grade.apply(changed, shot_grade.match(sample, {}, goal, {}))
            before = np.abs(np.asarray(changed, float) - np.asarray(base, float)).mean()
            after = np.abs(np.asarray(fixed, float) - np.asarray(base, float)).mean()
            self.assertLess(after, before * .4, shift)

    def test_extreme_pictures_stay_within_the_sliders(self):
        flat = [Image.new("RGB", (64, 36), c) for c in ("black", "white", (90, 90, 90), "red")]
        for a in flat:
            for b in (*flat, photo()):
                for value in shot_grade.match(shot_grade.pixels([a]), {}, shot_grade.pixels([b]), {}).values():
                    self.assertLessEqual(abs(value), 70)


class StudioTests(unittest.TestCase):
    def setUp(self):
        from PyQt6 import sip
        from PyQt6.QtWidgets import QApplication
        from studio_app import DreamerStudioWindow
        self.app = QApplication.instance() or QApplication([])
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.w = w = DreamerStudioWindow(prompt_session=False)
        self.addCleanup(lambda: (w.close(), sip.delete(w)))
        w.save_session_state = w.save_last_config = lambda: None
        w.start_new_workspace(confirm=False, persist=False)
        w.audio_duration = 12
        base = photo(4)
        paths = []
        for name, look in (("a", {}), ("b", dict(temperature=60)), ("c", dict(exposure=-40)), ("d", dict(tint=50))):
            paths.append(str(self.root / f"{name}.png"))
            shot_grade.apply(base, look).save(paths[-1])
        video = str(self.root / "v.mp4")
        ffmpeg("-loop", "1", "-i", paths[2], "-t", "3", "-r", "30", "-c:v", "libx264", "-pix_fmt", "yuv420p", video)
        w.apply_shots([dict(path=p, start_sec=n * 3, hard_cut=True, **({"locked": True} if n == 3 else {}))
                       for n, p in enumerate((paths[0], paths[1], video, paths[3]))], "setup")
        w.undo_stack.clear()
        self.lane = w.video_lane
        self.lane.selected = {0}
        self.lane.refresh()

    def wait(self):
        deadline = time.time() + 20
        while self.lane.matcher.busy and time.time() < deadline:
            self.app.processEvents()
        self.assertFalse(self.lane.matcher.busy)

    def test_match_the_track_in_one_undo_step(self):
        self.lane.inspector.match_btn.click()
        self.assertFalse(self.lane.inspector.match_btn.isEnabled())
        self.wait()
        a, b, c, d = self.w.storyboard_items
        self.assertLess(b["temperature"], -25)
        self.assertGreater(c["exposure"], 20)
        self.assertNotIn("tint", d)  # Locked.
        self.assertIsNone(shot_grade.grade_key(a))
        self.w.perform_undo()
        self.assertTrue(all(shot_grade.grade_key(s) is None for s in self.w.storyboard_items))
        self.assertTrue(self.lane.inspector.match_btn.isEnabled())

    def test_edits_made_during_the_analysis_win(self):
        self.lane.matcher.start()
        self.lane.inspector.sliders["contrast"].setValue(12)
        with mock.patch.object(self.lane, "warn") as warn:
            self.wait()
            warn.assert_called_once()
        self.assertEqual([shot_grade.grade_key(s) is None for s in self.w.storyboard_items], [False, True, True, True])

    def test_sliders_lut_copy_reset_session_bundle_and_relink(self):
        from core.projects import export_project_bundle_zip, import_project_bundle_zip
        editor, w = self.lane.inspector, self.w
        plain = self.picture()
        editor.sliders["exposure"].setValue(40)
        self.assertEqual(w.storyboard_items[0]["exposure"], 40)
        self.assertGreater(self.picture().mean(), plain.mean() + 10)
        lut = cube(self.root / "look.cube", lambda r, g, b: (r, 0, 0), 2)
        with mock.patch("studio.video_lane.QFileDialog.getOpenFileName", return_value=(lut, "")):
            editor.lut_btn.click()
        self.assertEqual(editor.lut_btn.text(), "look.cube")
        editor.lut_strength.setValue(80)
        bad = self.root / "bad.cube"
        bad.write_text("x")
        with mock.patch.object(self.lane, "warn") as warn:
            editor.set_lut(str(bad))
            warn.assert_called_once()
        self.assertEqual(w.storyboard_items[0]["lut"], lut)
        editor.copy_look_btn.click()
        self.assertEqual([s.get("lut_strength") for s in w.storyboard_items], [80, 80, 80, None])

        saved = w._build_session_snapshot_dict()
        bundle = str(self.root / "b.zip")
        export_project_bundle_zip({"session": saved}, bundle)
        doc = import_project_bundle_zip(bundle, str(self.root / "out"))
        moved = doc["session"]["storyboard_items"][1]["lut"]
        self.assertTrue(os.path.isfile(moved) and "out" in moved)

        os.rename(lut, self.root / "renamed.cube")
        self.assertIn(lut, w.media_bin.missing_paths())
        from core.preflight import run_export_preflight
        report = run_export_preflight(
            audio_path="", visual_path="", audio_duration=12, subtitles_with_ln=[], unmatched_lines=set(),
            style_cfg={}, storyboard_items=w.storyboard_items)
        self.assertIn("missing_lut", [i.code for i in report.issues])
        w.media_bin.replace_paths({lut: moved})
        self.assertEqual(w.storyboard_items[0]["lut"], moved)
        self.lane.selected = {0}
        self.lane.refresh()
        editor.reset_look_btn.click()
        self.assertIsNone(shot_grade.grade_key(w.storyboard_items[0]))
        self.assertEqual(editor.lut_btn.text(), "選擇 .cube")

    def picture(self):
        self.w.preview_time = 1.0
        with mock.patch.object(self.w.canvas, "set_frame_pil") as drawn:
            self.w.update_live_preview()
            return np.asarray(drawn.call_args.args[0].convert("RGB"), float)

    def test_preview_agrees_with_and_without_the_gpu(self):
        for switch in (self.w.sw_vignette, self.w.sw_scrim, self.w.sw_wave, self.w.sw_cd, self.w.sw_pb):
            switch.setChecked(False)
        self.lane.inspector.sliders["temperature"].setValue(70)
        for blur in (0, 12):
            self.w.sl_blur.setValue(blur)
            seen = []
            for gpu in (False, True):
                self.w.sw_gpu.setChecked(gpu)
                seen.append(self.picture())
            self.assertLess(np.abs(seen[0] - seen[1]).mean(), 3)


if __name__ == "__main__":
    unittest.main()
