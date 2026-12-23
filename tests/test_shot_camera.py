"""Per-shot camera on the GPU, instant clip settings, and speed changes after a split."""

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PIL import Image, ImageFilter

from core import clip_track
from core.beat_analyzer import sample_storyboard_blend_ex
from core.gpu_compositor import create_gpu_compositor
from core.render_engine import _build_frame_renderer, _safe_close_clip, compute_video_loop_sample
from core.shot_effects import CAMERAS, camera_view, gpu_view, playback, transform

SIZE = (640, 360)


def photo(seed=1, size=SIZE):
    """Smooth, asymmetric colours, so that a wrong crop, flip or position is visible."""
    noise = np.random.default_rng(seed).integers(0, 256, (9, 16, 3), np.uint8)
    return Image.fromarray(noise).resize(size, Image.BICUBIC).filter(ImageFilter.GaussianBlur(3))


def compositor(test, size=SIZE):
    comp = create_gpu_compositor(*size)
    if comp is None:
        test.skipTest("沒有 OpenGL 3.3")
    test.addCleanup(comp.release)
    return comp


def close(test, a, b, limit=2.0, message=""):
    a, b = (np.asarray(x.convert("RGB") if isinstance(x, Image.Image) else x, np.float32) for x in (a, b))
    test.assertEqual(a.shape, b.shape)
    # The outermost pixels differ by half a texel between the two resamplers.
    test.assertLess(np.abs(a - b)[2:-2, 2:-2].max(), limit, message)


class CameraTests(unittest.TestCase):
    def test_gpu_matches_the_pillow_camera_for_every_move(self):
        comp, clear, image = compositor(self), Image.new("RGBA", SIZE), photo()
        comp.set_background_image(image, key="photo")
        shots = [dict(camera=c, camera_seconds=2, travel=.3) for c in CAMERAS if c]
        shots += [dict(zoom=1.7), dict(mirror_x=True), dict(mirror_y=True),
                  dict(mirror_x=True, mirror_y=True, zoom=1.4, camera="left", camera_seconds=2),
                  dict(camera="up", camera_seconds=2, phase=3, camera_phase=.6)]
        for shot in shots:
            for t in (0, .7, 1.3, 5):
                close(self, comp.compose_frame(clear, view=gpu_view(shot, t)), transform(image, shot, t),
                      message=f"{shot} {t}")
        self.assertIsNone(gpu_view({}, 1))

    def test_a_wide_source_is_cropped_to_the_canvas_before_the_camera(self):
        comp = compositor(self)
        wide = photo(size=(1200, 360))
        shot = dict(camera="right", camera_seconds=1, travel=.5)
        comp.set_background_image(wide)
        canvas = wide.crop((280, 0, 920, 360))
        close(self, comp.compose_frame(Image.new("RGBA", SIZE), view=gpu_view(shot, 1)), transform(canvas, shot, 1))

    def test_both_sides_of_a_transition_may_use_the_same_picture(self):
        comp, clear = compositor(self), Image.new("RGBA", SIZE)
        one, other = photo(1), photo(2)
        comp.set_background_image(other, key="other", slot="b")
        a, b = dict(zoom=2), dict(mirror_x=True)
        for _ in range(3):
            comp.set_background_image(one, key="one", slot="a")
            comp.set_background_image(one, key="one", slot="b")
            got = comp.compose_frame(clear, blend_ratio=.5, view=gpu_view(a, 0), view_b=gpu_view(b, 0))
            close(self, got, Image.blend(transform(one, a, 0), transform(one, b, 0), .5))

    def test_export_with_cpu_and_gpu_agree_for_image_and_video_shots(self):
        with tempfile.TemporaryDirectory() as folder:
            picture = str(Path(folder, "a.png"))
            photo().save(picture)
            video = str(Path(folder, "b.mp4"))
            from tests.test_output_integrity import ffmpeg
            ffmpeg("-loop", "1", "-i", picture, "-t", "4", "-r", "30", "-c:v", "libx264", "-qp", "4",
                   "-pix_fmt", "yuv444p", video)
            shots = [dict(path=picture, start_sec=0, camera="in", camera_seconds=3, travel=.4),
                     dict(path=video, start_sec=3, camera="left", camera_seconds=2, mirror_y=True),
                     dict(path=picture, start_sec=6, mirror_x=True, zoom=1.5)]
            out = {}
            for gpu in (False, True):
                cfg = dict(aspect_ratio="16:9", bg_dim=0, enable_vignette=False, enable_scrim=False, bg_blur=0,
                           bg_motion="breathe", enable_gpu=gpu, enable_cd=False, enable_wave=False, enable_pb=False,
                           enable_subtitles=False, storyboard_items=shots, wave_style="none", subtitle_effect="none",
                           enable_glow=False, sub_offset_x=0, sub_offset_y=0, sub_backdrop="none")
                with mock.patch("core.render_engine.get_canvas_size", return_value=SIZE):
                    frame, used = _build_frame_renderer(
                        np.zeros(22050 * 9), 22050, 9, picture, "", "", [], {}, cfg, 0, lambda: False,
                        storyboard_schedule=[(0, 3, 0), (3, 6, 1), (6, 9, 2)])
                try:
                    out[gpu] = [frame(t).copy() for t in (0, 1.5, 2.6, 3.5, 4.5, 5.5, 7)]
                finally:
                    for item in used:
                        _safe_close_clip(item)
            for cpu, gpu in zip(out[False], out[True]):
                close(self, cpu, gpu, 5)


class SpeedAfterSplitTests(unittest.TestCase):
    TRACK = [dict(path="a.mp4", start_sec=0, end_sec=6, hard_cut=True, clip_in=1, clip_out=9, loop_mode="loop",
                  camera="in", camera_seconds=6, travel=.5)]

    def source(self, track, t):
        i, start, *_ = sample_storyboard_blend_ex([(s["start_sec"], s["end_sec"], n) for n, s in enumerate(track)],
                                                  t, shots=track)
        return compute_video_loop_sample(t - start, 10, **playback(track[i], "loop"))[0], camera_view(track[i], t - start)

    def test_second_half_keeps_its_first_frame_and_camera(self):
        for first, second in ((1, 2), (1, .5), (2, .25), (.5, 4)):
            track = [dict(self.TRACK[0], speed=first)]
            before = self.source(track, 2)
            halves = clip_track.split(track, 2)
            self.assertAlmostEqual(self.source(halves, 2)[0], before[0], places=2)
            clip_track.set_speed(halves[1], second)
            source, camera = self.source(halves, 2)
            self.assertAlmostEqual(source, before[0], delta=.01)
            np.testing.assert_allclose(camera, before[1], atol=1e-6)
            later = self.source(halves, 3)
            self.assertAlmostEqual(later[0], 1 + (before[0] - 1 + second) % 8, delta=.01)
            np.testing.assert_allclose(later[1], self.source(track, 3)[1], atol=1e-6)

    def test_splitting_again_and_changing_back_stays_continuous(self):
        halves = clip_track.split([dict(self.TRACK[0])], 2)
        clip_track.set_speed(halves[1], 2)
        want = self.source(halves, 4)
        parts = clip_track.split(halves, 4)
        got = self.source(parts, 4)
        self.assertAlmostEqual(got[0], want[0], delta=.01)
        np.testing.assert_allclose(got[1], want[1], atol=1e-6)
        clip_track.set_speed(halves[1], 1)
        self.assertAlmostEqual(halves[1]["phase"], 2, places=2)

    def test_an_unsplit_shot_only_changes_speed(self):
        shot = dict(path="a.mp4")
        clip_track.set_speed(shot, 2)
        self.assertEqual(shot, dict(path="a.mp4", speed=2))


class InspectorTests(unittest.TestCase):
    def setUp(self):
        from PyQt6 import sip
        from PyQt6.QtWidgets import QApplication
        from studio_app import DreamerStudioWindow
        self.app = QApplication.instance() or QApplication([])
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.w = w = DreamerStudioWindow(prompt_session=False)
        self.addCleanup(lambda: (w.close(), sip.delete(w)))
        w.save_session_state = w.save_last_config = lambda: None
        w.start_new_workspace(confirm=False, persist=False)
        w.audio_duration = 12
        from tests.test_output_integrity import ffmpeg
        video = str(Path(temp.name, "v.mp4"))
        ffmpeg("-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=5", video)
        picture = str(Path(temp.name, "p.png"))
        photo().save(picture)
        w.apply_shots([dict(path=video, start_sec=0, hard_cut=True, phase=1.234),
                       dict(path=picture, start_sec=6, hard_cut=True)], "setup")
        w.undo_stack.clear()
        w.video_lane.selected = {0}
        w.video_lane.refresh()
        self.editor = w.video_lane.inspector

    @property
    def shot(self):
        return self.w.storyboard_items[0]

    def test_changes_apply_at_once_and_touch_nothing_else(self):
        before = dict(self.shot)
        with mock.patch.object(self.w.canvas, "set_frame_pil") as drawn:
            self.editor.mx.setChecked(True)
            drawn.assert_called()
        self.assertEqual(self.shot, dict(before, mirror_x=True))
        self.editor.zoom.setValue(150)
        self.assertEqual(self.shot["zoom"], 1.5)
        self.assertEqual(self.shot["phase"], 1.234)

    def test_dragging_one_control_is_one_undo_step(self):
        for value in range(110, 200, 10):
            self.editor.zoom.setValue(value)
        self.editor.travel.setValue(40)
        self.assertEqual(len(self.w.undo_stack._undo), 2)
        self.w.perform_undo()
        self.assertEqual(self.shot["zoom"], 1.9)
        self.editor.zoom.setValue(300)  # A new edit after an undo needs its own step.
        self.w.perform_undo()
        self.assertEqual(self.shot["zoom"], 1.9)
        self.w.perform_undo()
        self.assertNotIn("zoom", self.shot)
        self.assertEqual(self.editor.zoom.value(), 100)

    def test_a_pause_starts_a_new_undo_step(self):
        self.editor.zoom.setValue(120)
        with mock.patch("studio.project_mixin.time.monotonic", return_value=time.monotonic() + 5):
            self.editor.zoom.setValue(140)
        self.assertEqual(len(self.w.undo_stack._undo), 2)

    def test_speed_keeps_the_frame_after_a_split(self):
        self.w.preview_time = 3.0
        self.w.video_lane.run("split")
        phase = self.w.storyboard_items[1]["phase"]
        self.editor.fields["speed"].setValue(2)
        second = self.w.storyboard_items[1]
        self.assertAlmostEqual(second["phase"] * 2, phase, places=2)
        self.assertEqual(self.editor.fields["speed"].value(), 2)
        self.w.video_lane.batch_set("speed", 1)
        self.assertAlmostEqual(self.w.storyboard_items[1]["phase"], phase, places=2)

    def test_invalid_values_are_refused_and_shown_again(self):
        with mock.patch.object(self.w.video_lane, "warn") as warn:
            self.editor.fields["clip_in"].setValue(50)
            warn.assert_called_once()
        self.assertNotIn("clip_in", self.shot)
        self.assertEqual(self.editor.fields["clip_in"].value(), 0)
        self.assertFalse(self.w.undo_stack.can_undo)
        self.editor.fields["end_sec"].setValue(4)
        self.assertEqual(self.w.video_lane.track()[0]["end_sec"], 4)

    def test_locked_or_unselected_clips_cannot_change(self):
        lane = self.w.video_lane
        lane.run("lock")
        before = [dict(s) for s in self.w.storyboard_items]
        self.editor.mx.setChecked(True)
        lane.selected = set()
        lane.refresh()
        self.editor.mx.toggle()
        self.assertEqual(self.w.storyboard_items, before)

    def test_scrolling_over_a_field_does_not_edit(self):
        from PyQt6.QtCore import QPoint, QPointF, Qt
        from PyQt6.QtGui import QWheelEvent
        for box in (self.editor.zoom, self.editor.camera):
            event = QWheelEvent(QPointF(5, 5), QPointF(5, 5), QPoint(), QPoint(0, 120), Qt.MouseButton.NoButton,
                                Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
            self.app.sendEvent(box, event)
        self.assertNotIn("zoom", self.shot)
        self.assertNotIn("camera", self.shot)

    def test_preview_matches_with_and_without_the_gpu(self):
        lane = self.w.video_lane
        lane.selected = {1}
        lane.refresh()
        self.editor.camera.setCurrentIndex(self.editor.camera.findData("left"))
        self.editor.mx.setChecked(True)
        for switch in (self.w.sw_vignette, self.w.sw_scrim, self.w.sw_wave, self.w.sw_cd, self.w.sw_pb):
            switch.setChecked(False)
        self.w.sl_dim.setValue(0)
        self.w.cb_color_grade.setCurrentIndex(0)
        seen = []
        for gpu in (False, True):
            self.w.sw_gpu.setChecked(gpu)
            self.w.preview_time = 8.0
            with mock.patch.object(self.w.canvas, "set_frame_pil") as drawn:
                self.w.update_live_preview()
                seen.append(drawn.call_args.args[0])
        a, b = (np.asarray(x.convert("RGB"), np.float32) for x in seen)
        self.assertLess(np.abs(a - b).mean(), 1.5)


if __name__ == "__main__":
    unittest.main()
