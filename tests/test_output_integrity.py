"""Exports keep their colours and pitch; queued and reviewed projects keep their own data."""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import cli
import lyrics_aligner
from core.compilation import can_stream_copy, probe_compilation_clip, render_compilation_video
from core.render_engine import _encode_frames_via_ffmpeg_pipe, _mux_video_with_audio_and_sfx, get_ffmpeg_exe

PINK = (255, 60, 180)


def ffmpeg(*args):
    return subprocess.run([get_ffmpeg_exe(), "-y", "-v", "error", *map(str, args)], check=True, capture_output=True).stdout


def tone(path, rate, seconds=3):
    ffmpeg("-f", "lavfi", "-i", f"sine=f=1000:r={rate}:d={seconds}", path)
    return str(path)


def make_mv(path, rate, vf="null", seconds=3):
    ffmpeg("-f", "lavfi", "-i", f"testsrc=s=320x180:r=30:d={seconds}", "-f", "lavfi", "-i",
           f"sine=f=1000:r={rate}:d={seconds}", "-vf", vf, "-c:v", "libx264", "-pix_fmt", "yuv420p",
           "-c:a", "aac", "-shortest", path)
    return str(path)


def pixel_as_bt709(path):
    """Decode the way YouTube and players do: BT.709 whatever the file says."""
    raw = ffmpeg("-i", path, "-frames:v", "1", "-vf",
                 "scale=in_color_matrix=bt709:in_range=tv,format=rgb24", "-f", "rawvideo", "-")
    width = probe_compilation_clip(str(path))["width"]
    return np.frombuffer(raw, np.uint8).reshape(-1, width, 3)[40, 40].astype(int)


def pitch(path, second):
    raw = np.frombuffer(ffmpeg("-i", path, "-ac", "1", "-ar", "48000", "-f", "s16le", "-"), np.int16)
    part = raw[int(second * 48000):int((second + 1) * 48000)]
    return int(np.argmax(np.abs(np.fft.rfft(part * np.hanning(len(part))))))


class ColourTests(unittest.TestCase):
    def assert_pink(self, path):
        self.assertIn("bt709", probe_compilation_clip(str(path))["color"])
        self.assertLessEqual(np.abs(pixel_as_bt709(path) - PINK).max(), 5, pixel_as_bt709(path))

    def test_main_encoder_and_compilation_keep_rgb(self):
        with tempfile.TemporaryDirectory() as td:
            frame = np.full((180, 320, 3), PINK, np.uint8)
            silent = Path(td, "v.mp4")
            _encode_frames_via_ffmpeg_pipe(lambda t: frame, 2, 30, str(silent), "libx264", "veryfast",
                                           ["-crf", "19", "-pix_fmt", "yuv420p"])
            self.assert_pink(silent)
            new = Path(td, "new.mp4")
            _mux_video_with_audio_and_sfx(["-i", str(silent)], tone(Path(td, "a.wav"), 44100), str(new), 0, 2, 2, 0)
            self.assert_pink(new)
            self.assertEqual(probe_compilation_clip(str(new))["sample_rate"], 48000)

            # Exports from earlier versions are untagged BT.601.
            old = Path(td, "old.mp4")
            ffmpeg("-f", "lavfi", "-i", "color=0xFF3CB4:s=320x180:r=30:d=2,format=rgb24", "-i", Path(td, "a.wav"),
                   "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-ar", "48000", "-shortest", old)
            self.assertGreater(np.abs(pixel_as_bt709(old) - PINK).max(), 10)
            clips = [probe_compilation_clip(str(p)) for p in (old, new)]
            self.assertFalse(can_stream_copy(clips)[0])
            joined = Path(td, "joined.mp4")
            render_compilation_video(clips, str(joined))
            self.assert_pink(joined)

    def test_fast_burn_keeps_rgb_for_png_and_jpeg(self):
        with tempfile.TemporaryDirectory() as td:
            audio = tone(Path(td, "a.wav"), 44100, 1)
            for ext in ("png", "jpg"):
                image = Path(td, "bg." + ext)
                Image.new("RGB", (320, 180), PINK).save(image, **({"quality": 95} if ext == "jpg" else {}))
                out = Path(td, ext + ".mp4")
                lyrics_aligner.fast_burn_subtitles_ffmpeg(
                    audio, str(image), str(out), "[Script Info]\nScriptType: v4.00+\n", 320, 180,
                    use_gpu=False, bg_motion="static")
                self.assert_pink(out)
                self.assertEqual(probe_compilation_clip(str(out))["sample_rate"], 48000)


class CompilationTests(unittest.TestCase):
    def test_mixed_sample_rates_keep_pitch_and_length(self):
        with tempfile.TemporaryDirectory() as td:
            clips = [probe_compilation_clip(make_mv(Path(td, f"{r}.mp4"), r)) for r in (48000, 44100)]
            ok, reason = can_stream_copy(clips)
            self.assertFalse(ok)
            self.assertIn("取樣率", reason)
            out = Path(td, "all.mp4")
            render_compilation_video(clips, str(out))
            self.assertAlmostEqual(pitch(out, 1), 1000, delta=2)
            self.assertAlmostEqual(pitch(out, 4), 1000, delta=2)
            self.assertAlmostEqual(probe_compilation_clip(str(out))["duration"], 6, delta=.15)

    def test_same_format_still_joins_without_reencoding(self):
        with tempfile.TemporaryDirectory() as td:
            clips = [probe_compilation_clip(make_mv(Path(td, f"{i}.mp4"), 48000)) for i in range(2)]
            self.assertTrue(can_stream_copy(clips)[0])


class ReviewTests(unittest.TestCase):
    def export(self, root, lyrics="[00:01.00] 原句"):
        from core.automation_pipeline import export_review_project_dsp
        return Path(export_review_project_dsp(
            review_dir=str(root), song_title="歌", audio_path="", visual_path="", cd_cover_path="",
            lyrics_text=lyrics, aligned_lines_cache=[{"start": 1.0, "words": [("原", 1, 2)]}],
            unmatched_indices=[1], supplemented_indices=[], style_cfg={"bg_dim": 20}, raw_preset_doc=None,
            qc_result={"blocking_reasons": ["x"]}, register_in_library=True)[0])

    def test_rerun_replaces_its_own_file_but_never_a_corrected_one(self):
        from core.projects import ProjectLibrary
        with tempfile.TemporaryDirectory() as td, mock.patch(
                "core.automation_pipeline.ProjectLibrary", lambda: ProjectLibrary(os.path.join(td, "lib"))):
            root = Path(td, "review")
            first = self.export(root)
            self.assertEqual(self.export(root, "[00:01.10] 新對齊"), first)
            self.assertIn("新對齊", first.read_text(encoding="utf-8"))

            doc = json.loads(first.read_text(encoding="utf-8"))
            doc["session"]["lyrics_text"] = "[00:02.00] 人工修正"
            first.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
            second = self.export(root)
            self.assertNotEqual(second, first)
            self.assertIn("人工修正", first.read_text(encoding="utf-8"))
            self.assertEqual(self.export(root), second)

            in_library = Path(td, "lib", "review_歌_2.dsp.json")
            doc = json.loads(in_library.read_text(encoding="utf-8"))
            doc["settings"]["bg_dim"] = 55
            in_library.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
            self.export(root)
            self.assertEqual(json.loads(in_library.read_text(encoding="utf-8"))["settings"]["bg_dim"], 55)

    def test_file_from_an_older_version_is_kept(self):
        from core.projects import ProjectLibrary
        with tempfile.TemporaryDirectory() as td, mock.patch(
                "core.automation_pipeline.ProjectLibrary", lambda: ProjectLibrary(os.path.join(td, "lib"))):
            old = Path(td, "歌_待審.dsp.json")
            old.write_text('{"session": {"lyrics_text": "可能改過"}}', encoding="utf-8")
            self.export(td)
            self.assertIn("可能改過", old.read_text(encoding="utf-8"))


class CliRemotionTests(unittest.TestCase):
    def test_remotion_main_and_short_get_canvas_size(self):
        with tempfile.TemporaryDirectory() as td, \
                mock.patch("core.remotion_bridge.is_remotion_available", return_value=True), \
                mock.patch("core.remotion_bridge.render_mv_with_remotion") as render:
            cfg = cli.build_default_style_cfg()
            cfg["use_remotion_renderer"] = True
            cli.render_single_song_pipeline(
                audio_path=tone(Path(td, "s.wav"), 44100, 4), visual_path="", output_mp4=str(Path(td, "o.mp4")),
                make_short=True, enable_qc=False, style_cfg=cfg, quiet=True)
            sizes = [(c.kwargs["style_cfg"]["width"], c.kwargs["style_cfg"]["height"]) for c in render.call_args_list]
            self.assertEqual(sizes, [(1920, 1080), (1080, 1920)])


class QueueTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PyQt6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from studio_app import DreamerStudioWindow
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.audio = tone(Path(self.dir.name, "song.wav"), 44100, 20)
        self.image = str(Path(self.dir.name, "bg.png"))
        Image.new("RGB", (320, 180)).save(self.image)
        self.win = DreamerStudioWindow(prompt_session=False)
        self.win.save_last_config = self.win.save_session_state = lambda *a, **k: None
        self.win._get_valid_output_dir = lambda **k: self.dir.name
        self.addCleanup(self.release_window)

    def release_window(self):
        from PyQt6 import sip
        self.win.close()
        sip.delete(self.win)

    def queue(self, settings, **session):
        self.win._enqueue_project_doc({"name": "P", "settings": settings, "session": {
            "audio_path": self.audio, "visual_path": self.image, "lyrics_text": "[00:06.00] 嗨", **session}})
        return self.win.batch_queue.jobs[-1]

    def disturb_open_project(self):
        w = self.win
        for box in (w.cb_color_grade, w.cb_color, w.cb_short_fsize, w.cb_bilingual_color):
            box.setCurrentIndex(box.count() - 1)
        for switch in (w.sw_remotion_renderer, w.sw_short_remotion, w.sw_beat_chroma, w.sw_dual_short, w.sw_loudnorm):
            switch.setChecked(not switch.isChecked())
        w.sl_wave_width.setValue(41)
        w.ent_intro_video.setText("other-intro.mp4")
        w.ent_short_brand_right.setText("別的頻道")
        w.ent_short_start.setText("00:03")
        w.short_watermark_offset_x_val = 321
        w.audio_mix_cfg["master_gain_db"] = -9.0
        w.rhythm_data = {"bpm": 200}
        w.audio_duration = 99.0

    def test_open_project_cannot_change_a_queued_one(self):
        from core.config import normalize_config_for_save
        full = normalize_config_for_save(self.win._collect_settings_dict())
        full.update(enable_dual_short=True, color_grade="none", wave_width_pct=90, short_start_str="00:02",
                    short_end_str="00:12", main_trim_start="00:05", main_trim_end="00:15")
        full["audio_mix"] = dict(full["audio_mix"], master_gain_db=-3.0)
        partial = {"font_size": 64, "enable_dual_short": True, "watermark_offset_x": 7}
        for settings in (full, partial):
            before = self.queue(settings)
            self.disturb_open_project()
            after = self.queue(settings)
            for key in ("style_cfg", "start_sec", "end_sec"):
                self.assertEqual(before[key], after[key])
                self.assertEqual(before["short_job"][key], after["short_job"][key])
        self.assertEqual(after["style_cfg"]["watermark_offset_x"], 7)
        self.assertEqual(after["style_cfg"]["font_size"], 64)
        first = self.win.batch_queue.jobs[1]
        self.assertEqual((first["start_sec"], first["end_sec"]), (5, 15))
        self.assertEqual((first["short_job"]["start_sec"], first["short_job"]["end_sec"]), (2, 12))
        self.assertEqual(first["style_cfg"]["wave_width_pct"], 90)
        self.assertEqual(first["style_cfg"]["audio_mix"]["master_gain_db"], -3.0)

    def test_project_config_matches_what_the_studio_would_render(self):
        """Every setting the single export uses must survive the trip through a saved project."""
        from core.config import normalize_config_for_save
        self.disturb_open_project()
        w = self.win
        expected = w._collect_render_style_cfg()
        got = self.queue(normalize_config_for_save(w._collect_settings_dict()), **w._prelude_settings())["style_cfg"]
        song_specific = {"bpm", "total_duration_sec", "storyboard_duration", "storyboard_rhythm"}
        for key in expected.keys() - song_specific:
            self.assertEqual(got.get(key), expected[key], key)

    def test_queue_uses_the_jobs_mix_and_renderer(self):
        job = self.queue({"use_remotion_renderer": True, "enable_dual_short": True, "short_use_remotion": False,
                          "short_start_str": "0", "short_end_str": "10", "audio_mix": {"master_gain_db": -6.0}})
        seen = []

        def record(**kw):
            seen.append((kw["audio_path"], os.path.getsize(kw["audio_path"]), kw["style_cfg"]["prelude_source"]))
            return kw["output_path"]

        with mock.patch("core.remotion_bridge.is_remotion_available", return_value=True), \
                mock.patch("core.remotion_bridge.render_mv_with_remotion", side_effect=record) as remotion, \
                mock.patch("studio.render_mixin.render_mv_video", side_effect=record) as python_engine:
            result = self.win.batch_queue.run_all(self.win._render_queue_mv)
        self.assertEqual((result["done"], result["failed"]), (1, 0), job["error"])
        self.assertEqual((remotion.call_count, python_engine.call_count), (1, 1))
        for path, size, source in seen:
            self.assertNotEqual(path, self.audio)
            self.assertGreater(size, 1000)
            self.assertFalse(os.path.exists(path))
            self.assertEqual(source, self.audio)


if __name__ == "__main__":
    unittest.main()
