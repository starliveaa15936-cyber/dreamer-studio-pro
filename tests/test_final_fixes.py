import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import av
import numpy as np
from PIL import Image

from core import compilation, crossfade_join, remotion_bridge
from tests.test_output_integrity import ffmpeg


class Folder(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="dreamer_final_")
        self.addCleanup(shutil.rmtree, self.dir, True)

    def path(self, name):
        return os.path.join(self.dir, name)


def lights(path):
    """Mean brightness of every frame, and the presentation times."""
    with av.open(path) as file:
        frames = list(file.decode(video=0))
        base = file.streams.video[0].time_base
        return (np.array([f.to_ndarray(format="gray").mean() for f in frames]),
                np.array([float(f.pts * base) for f in frames]))


def samples(path):
    with av.open(path) as file:
        resampler = av.AudioResampler("flt", "stereo", 48000)
        parts = [r.to_ndarray().reshape(-1, 2) for f in file.decode(audio=0) for r in resampler.resample(f)]
    return np.concatenate(parts)


class CrossfadeTests(Folder):
    def clip(self, name, seconds, low, tone=440, rate="30", size="320x180", sound=True):
        """Brightness rises by one step per frame and wraps, so every frame can be recognised."""
        path = self.path(name)
        audio = ["-f", "lavfi", "-i", f"sine=frequency={tone}:sample_rate=48000:duration={seconds}"] if sound else []
        ffmpeg("-f", "lavfi", "-i", f"color=black:s={size}:r={rate}:d={seconds}", *audio,
               "-vf", f"geq=lum='{low}+4*mod(N,20)':cb=128:cr=128,setparams=range=tv:colorspace=bt709",
               "-c:v", "libx264", "-preset", "ultrafast", "-crf", "8", "-pix_fmt", "yuv420p",
               *(["-c:a", "aac", "-b:a", "192k"] if sound else []), path)
        return compilation.probe_compilation_clip(path)

    def join(self, clips, **options):
        out = self.path("joined.mp4")
        made = []
        real = crossfade_join.Joiner.make

        def make(joiner, part, path, seek=True):
            made.append(part)
            return real(joiner, part, path, seek)

        with mock.patch.object(crossfade_join.Joiner, "make", make):
            result = compilation.render_compilation_video(
                clips, out, transition_mode="crossfade", use_gpu=False, **options)
        return out, made, result

    def test_every_frame_is_encoded_once_and_lands_in_its_place(self):
        clips = [self.clip("a.mp4", 6, 40), self.clip("b.mp4", 5, 130, 660), self.clip("c.mp4", 7, 60, 880)]
        out, made, _ = self.join(clips, transition_sec=1.0, loop_count=2)
        self.assertEqual(len(made), len(set(made)))
        # Bodies: first a, b, c, a in the middle, last c. Joins: a-b, b-c, c-a.
        self.assertEqual(len(made), 8)

        durations = [6, 5, 7] * 2
        starts = compilation.crossfade_starts([c["duration"] for c in clips] * 2, 1.0)
        got, times = lights(out)
        total = round((sum(durations) - 5) * 30)
        self.assertEqual(len(got), total)
        np.testing.assert_allclose(np.diff(times), 1 / 30, atol=0.0005)
        source = [lights(c["path"])[0] for c in clips] * 2
        expected = np.zeros(total)
        for n, (start, light) in enumerate(zip(starts, source)):
            at = round(start * 30)
            shared = 30 if n else 0
            rise = np.arange(shared) / 30
            expected[at:at + shared] = expected[at:at + shared] * (1 - rise) + light[:shared] * rise
            expected[at + shared:at + len(light)] = light[shared:]
        self.assertLess(np.abs(got - expected).max(), 2.6)

    def test_sound_has_no_gap_and_follows_the_chapters(self):
        clips = [self.clip(f"{n}.mp4", 4, 40, tone) for n, tone in enumerate((400, 600, 800))]
        out, _, _ = self.join(clips, transition_sec=1.0)
        chapters, total = compilation.build_compilation_chapters(clips, "crossfade", 1.0)
        sound = samples(out)[:, 0]
        self.assertAlmostEqual(len(sound) / 48000, total, delta=0.05)

        def level(at, tone):
            part = sound[int(at * 48000):int(at * 48000) + 4800]
            wave = np.exp(-2j * np.pi * tone * np.arange(len(part)) / 48000)
            return 2 * abs((part * wave).mean())

        for (start, _), tone in zip(chapters, (400, 600, 800)):
            full = level(start + 2, tone)
            self.assertGreater(full, 0.05)
            if start:  # Halfway through the join both are at half level.
                self.assertAlmostEqual(level(start + 0.45, tone) / full, 0.5, delta=0.08)
                self.assertAlmostEqual(level(start + 0.45, tone - 200) / full, 0.5, delta=0.08)
        body = sound[int(1.1 * 48000):int(2.9 * 48000)]
        blocks = np.sqrt((body[:len(body) // 480 * 480].reshape(-1, 480) ** 2).mean(1))
        self.assertLess(blocks.max() / blocks.min(), 1.15)

    def test_mixed_sources_and_a_short_middle_song_match_the_chapters(self):
        clips = [
            self.clip("a.mp4", 5, 40, rate="30000/1001"),
            self.clip("b.mp4", 1.5, 130, rate="24", size="180x320"),
            self.clip("c.mp4", 5, 60, sound=False),
        ]
        out, _, result = self.join(clips, transition_sec=2.0)
        _, total = compilation.build_compilation_chapters(clips, "crossfade", 2.0)
        light, _ = lights(out)
        self.assertAlmostEqual(len(light) * 1001 / 30000, total, delta=0.04)
        self.assertAlmostEqual(len(samples(out)) / 48000, total, delta=0.05)
        self.assertEqual(compilation.probe_compilation_clip(out)["width"], 320)

    def test_picture_that_ends_early_holds_its_last_frame(self):
        self.clip("short.mp4", 1, 40)
        ffmpeg("-i", self.path("short.mp4"), "-f", "lavfi", "-i", "sine=frequency=440:duration=9",
               "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", self.path("long.mp4"))
        clips = [compilation.probe_compilation_clip(self.path("long.mp4")), self.clip("b.mp4", 4, 130)]
        out, _, _ = self.join(clips, transition_sec=1.0)
        light, _ = lights(out)
        self.assertEqual(len(light), 360)
        self.assertAlmostEqual(light[200], lights(self.path("short.mp4"))[0][-1], delta=2)

    def test_gpu_failure_redoes_all_parts_with_one_encoder(self):
        clips = [self.clip("a.mp4", 3, 40), self.clip("b.mp4", 3, 130)]
        used, real = [], compilation._run_ffmpeg_cancellable

        def run(cmd, **options):
            if "h264_nvenc" in cmd:
                used.append("gpu")
                if len(used) > 1:
                    return 1, "no session"
                cmd = [{"h264_nvenc": "libx264", "p4": "ultrafast", "-cq": "-crf"}.get(c, c) for c in cmd]
            elif "libx264" in cmd:
                used.append("cpu")
            return real(cmd, **options)

        with mock.patch.object(compilation, "_run_ffmpeg_cancellable", run):
            compilation.render_compilation_video(clips, self.path("o.mp4"), transition_mode="crossfade",
                                                 transition_sec=1.0, use_gpu=True)
        self.assertEqual(used[-3:], ["cpu"] * 3)
        self.assertEqual(len(lights(self.path("o.mp4"))[0]), 150)

    def test_cancel_leaves_nothing_behind(self):
        clips = [self.clip("a.mp4", 3, 40), self.clip("b.mp4", 3, 130)]
        for stage in ("轉場", "音訊"):
            cancel = threading.Event()
            with self.assertRaises(InterruptedError):
                compilation.render_compilation_video(
                    clips, self.path("o.mp4"), transition_mode="crossfade", transition_sec=1.0, use_gpu=False,
                    cancel_event=cancel, progress_callback=lambda *a: cancel.set() if stage in str(a) else None)
            self.assertFalse([n for n in os.listdir(self.dir) if n.startswith("o")])


class RemotionHangTests(unittest.TestCase):
    def process(self, code):
        proc = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        return proc

    def test_silent_process_can_be_cancelled(self):
        proc, cancel = self.process("import time; print('10%', flush=True); time.sleep(60)"), threading.Event()
        lines = remotion_bridge._process_lines(proc, cancel)
        self.assertEqual(next(lines), "10%")
        threading.Timer(0.3, cancel.set).start()
        start = time.monotonic()
        with self.assertRaises(InterruptedError):
            next(lines)
        self.assertLess(time.monotonic() - start, 5)
        self.assertIsNotNone(proc.wait(5))

    def test_silent_process_is_stopped_after_the_limit(self):
        proc = self.process("import time; time.sleep(60)")
        with mock.patch.object(remotion_bridge, "STALLED_SECONDS", 1), self.assertRaisesRegex(RuntimeError, "沒有任何回應"):
            list(remotion_bridge._process_lines(proc))
        self.assertIsNotNone(proc.wait(5))

    def test_normal_output_arrives_complete(self):
        proc = self.process("[print(i) for i in range(500)]")
        self.assertEqual(list(remotion_bridge._process_lines(proc)), [str(i) for i in range(500)])


class VignetteTests(Folder):
    def test_cpu_and_gpu_exports_look_the_same(self):
        from core import render_engine
        from tests.test_extra_tracks import BASE

        background = self.path("bg.png")
        Image.new("RGB", (1920, 1080), (200, 160, 120)).save(background)
        for look in ("none", "warm_film", "dark_cinema"):
            frames = []
            for gpu in (True, False):
                style = {**BASE, "enable_gpu": gpu, "bg_motion": "static", "bg_dim": 20, "color_grade": look,
                         "enable_vignette": True, "enable_scrim": True}
                make, clips = render_engine._build_frame_renderer(
                    np.zeros(22050 * 4), 22050, 4, background, "", "", [], {}, style, 0, lambda: False)
                try:
                    if gpu and not any(type(c).__name__ == "GpuFrameCompositor" for c in clips):
                        self.skipTest("no GPU")
                    frames.append(np.asarray(make(1.0)).astype(int))
                finally:
                    for clip in clips:
                        render_engine._safe_close_clip(clip)
            self.assertLessEqual(np.abs(frames[0] - frames[1]).max(), 4, look)
            self.assertGreater(frames[1][540, 960].sum(), frames[1][5, 5].sum() * 1.3)


try:
    from PyQt6 import sip
    from PyQt6.QtCore import QPointF, Qt
    from PyQt6.QtGui import QMouseEvent
    from PyQt6.QtWidgets import QApplication
    from studio_app import DreamerStudioWindow
except ImportError:
    DreamerStudioWindow = None


@unittest.skipIf(DreamerStudioWindow is None, "PyQt6 missing")
class StudioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.w = w = DreamerStudioWindow(prompt_session=False)
        w.save_last_config = w.save_session_state = lambda *a, **k: None
        self.addCleanup(lambda: (w.close(), sip.delete(w)))
        w.undo_stack.clear()

    def mouse(self, kind, x, y):
        tl, left, none = self.w.timeline, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton
        event = QMouseEvent(getattr(QMouseEvent.Type, "MouseButton" + kind if kind != "Move" else "MouseMove"),
                            QPointF(x, y), QPointF(x, y), none if kind == "Move" else left,
                            none if kind == "Release" else left, Qt.KeyboardModifier.NoModifier)
        getattr(tl, {"Press": "mousePressEvent", "Move": "mouseMoveEvent", "Release": "mouseReleaseEvent",
                     "DblClick": "mouseDoubleClickEvent"}[kind])(event)

    def test_volume_curve_drag_is_one_undo_step(self):
        w, tl = self.w, self.w.timeline
        tl.resize(900, 200)
        tl._duration = 60.0
        tl.set_volume_curve_state(True, "master", [])
        points = lambda: w.audio_mix_cfg["curves"]["master"]
        y = next(y for y in range(tl.height()) if tl._in_wave_track(400, y)) + 20

        self.mouse("Press", 400, y)
        for step in range(1, 9):
            self.mouse("Move", 400 + step * 5, y + step)
        self.mouse("Release", 440, y + 8)
        first = [list(p) for p in points()]
        self.assertEqual(len(first), 1)
        self.assertEqual(len(w.undo_stack._undo), 1)

        self.mouse("Press", 440, y + 8)
        self.mouse("Move", 600, y + 2)
        self.mouse("Release", 600, y + 2)
        second = [list(p) for p in points()]
        self.assertNotEqual(first, second)
        self.mouse("DblClick", 600, y + 2)
        self.assertEqual(points(), [])

        for wanted in (second, first, []):
            w.perform_undo()
            self.assertEqual(points(), wanted)
            self.assertEqual(tl._vol_points, wanted)
        self.assertFalse(w.undo_stack.can_undo)
        for wanted in (first, second, []):
            w.perform_redo()
            self.assertEqual(points(), wanted)

    def test_mix_controls_can_be_undone(self):
        w = self.w
        w.sl_mix_vocal.setValue(-60)
        w.sl_mix_vocal.setValue(-80)
        w.btn_mute_inst.setChecked(True)
        self.assertEqual(len(w.undo_stack._undo), 2)
        w.perform_undo()
        self.assertFalse(w.btn_mute_inst.isChecked())
        self.assertEqual(w.audio_mix_cfg["vocal_gain_db"], -8.0)
        w.perform_undo()
        self.assertEqual((w.sl_mix_vocal.value(), w.audio_mix_cfg["vocal_gain_db"]), (0, 0.0))

    def test_undo_keeps_the_mix_of_a_new_song(self):
        w = self.w
        w.sl_mix_vocal.setValue(-60)
        w._suppress_ui_events = True
        w.ent_audio.setText("another.wav")
        w._suppress_ui_events = False
        w.perform_undo()
        self.assertEqual(w.audio_mix_cfg["vocal_gain_db"], -6.0)

    def test_short_ranges_can_be_undone(self):
        w = self.w
        w.audio_duration = 120.0
        w.ent_short_start.setText("0:10")
        w.ent_short_end.setText("0:40")
        w.undo_stack.clear()
        for step in range(5):
            w.timeline.shortRangeChanged.emit(12.0 + step, 45.0)
        w._add_new_extra_short_timeline()
        self.assertEqual(len(w.extra_short_clips), 1)
        w.perform_undo()
        self.assertEqual(w.extra_short_clips, [])
        self.assertEqual(w._get_short_time_range(120.0), (16.0, 45.0))
        w.perform_undo()
        self.assertEqual(w._get_short_time_range(120.0), (10.0, 40.0))
        w.perform_redo()
        w.perform_redo()
        self.assertEqual(len(w.extra_short_clips), 1)
        w._on_extra_short_visual_selected(0, "cover.png")
        self.assertEqual(w.extra_short_clips[0]["visual_path"], "cover.png")
        w.perform_undo()
        self.assertEqual(w.extra_short_clips[0]["visual_path"], "")

    def test_remotion_still_can_be_cancelled(self):
        w, seen = self.w, threading.Event()

        def hang(*_a, cancel_event=None, **_k):
            seen.set()
            cancel_event.wait(20)
            raise InterruptedError("cancelled")

        with mock.patch("core.remotion_bridge.render_mv_with_remotion", hang), \
                mock.patch("core.remotion_bridge.is_remotion_available", return_value=True), \
                mock.patch("studio.render_mixin.QMessageBox") as box:
            w.ent_audio.setText(__file__)
            w._start_remotion_still_preview()
            self.assertTrue(seen.wait(10))
            w._start_remotion_still_preview()
            end = time.monotonic() + 10
            while w._remotion_preview_busy and time.monotonic() < end:
                self.app.processEvents()
                time.sleep(0.01)
            self.assertFalse(w._remotion_preview_busy)
            box.warning.assert_not_called()


if __name__ == "__main__":
    unittest.main()
