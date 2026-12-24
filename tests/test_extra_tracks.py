"""Overlay track and sound-effect track: exact timing, every engine, storage and editing."""

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PIL import Image

from core import overlay_track
from core.audio_mixer import mix_audio_arrays, write_wav_pcm16
from core.overlay_track import OverlayTrack
from core.render_engine import _build_frame_renderer, _safe_close_clip
from tests.test_output_integrity import ffmpeg

SIZE = (320, 180)
BASE = dict(aspect_ratio="16:9", bg_dim=0, enable_vignette=False, enable_scrim=False, bg_blur=0, bg_motion="static",
            enable_cd=False, enable_wave=False, enable_pb=False, enable_subtitles=False, wave_style="none",
            subtitle_effect="none", enable_glow=False, sub_offset_x=0, sub_offset_y=0, sub_backdrop="none")


def item(path, start=1, end=4, **more):
    return dict(path=str(path), start_sec=start, end_sec=end, **{"scale": 50, **more})


class Files(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.logo = self.root / "logo.png"
        logo = Image.new("RGBA", (40, 40), (0, 0, 0, 0))
        logo.paste((255, 0, 0, 255), (0, 0, 20, 40))
        logo.save(self.logo)
        self.grey = self.root / "grey.png"
        Image.new("RGB", SIZE, (100, 100, 100)).save(self.grey)

    def counter(self, name, *codec, seconds=2, source="black"):
        """Frame n has brightness 20 + 3n in the middle, so a frame can be identified."""
        path = self.root / name
        ffmpeg("-f", "lavfi", "-i",
               f"color=c={source}:s=160x90:r=30:d={seconds},format=rgba,geq=r='20+3*N':g='20+3*N':b='20+3*N':"
               "a='if(lt(X,80),255,0)'", *codec, str(path))
        return path

    def track(self, *items, **more):
        track = OverlayTrack(items, *SIZE, **more)
        self.addCleanup(track.close)
        return track


class LayerTests(Files):
    def test_place_size_fades_and_range(self):
        track = self.track(item(self.logo, x=25, y=-25, scale=25, opacity=80, fade_in=1, fade_out=1))
        self.assertIsNone(track.layer(.99))
        self.assertIsNone(track.layer(4))
        layer = np.asarray(track.layer(2.5))
        ys, xs = np.nonzero(layer[..., 3] > 100)
        # 80 px wide, centre at (240, 45); only the left half is opaque.
        self.assertLessEqual(abs(xs.min() - 200), 1)
        self.assertLessEqual(abs(xs.max() - 239), 1)
        self.assertEqual((ys.min(), ys.max()), (5, 84))
        self.assertEqual(layer[45, 210, 3], 204)
        self.assertAlmostEqual(np.asarray(track.layer(1.5))[45, 210, 3], 102, delta=1)
        self.assertAlmostEqual(np.asarray(track.layer(3.75))[45, 210, 3], 51, delta=1)

    def test_partly_and_fully_outside_the_canvas(self):
        for x in (-150, -50, 50, 150):
            for y in (-150, 50):
                layer = self.track(item(self.logo, x=x, y=y, scale=300)).layer(2)
                self.assertTrue(layer is None or layer.size == SIZE)
        self.assertIsNone(self.track(item(self.logo, x=150, scale=20)).layer(2))

    def test_black_background_becomes_light(self):
        path = self.root / "glow.png"
        Image.new("RGB", (32, 18), (0, 0, 0)).save(path)
        self.assertEqual(self.track(item(path, blend="black", scale=100)).layer(2).getextrema()[3], (0, 0))
        Image.new("RGB", (32, 18), (100, 50, 0)).save(path)
        layer = self.track(item(path, blend="black", scale=100)).layer(2)
        out = Image.alpha_composite(Image.new("RGBA", SIZE, (100, 100, 100, 255)), layer).getpixel((9, 9))
        light = 1 - 100 / 255
        np.testing.assert_allclose(out[:3], (100 + 100 * light, 50 + 100 * light, 100 * light), atol=2)

    def test_transparent_clips_exact_frames_and_loops(self):
        clips = [self.counter("a.webm", "-c:v", "libvpx-vp9", "-pix_fmt", "yuva420p", "-crf", "4", "-b:v", "0"),
                 self.counter("b.webm", "-c:v", "libvpx", "-pix_fmt", "yuva420p", "-crf", "4", "-b:v", "4M", "-auto-alt-ref", "0"),
                 self.counter("c.mov", "-c:v", "prores_ks", "-profile:v", "4444", "-pix_fmt", "yuva444p10le"),
                 self.counter("d.mov", "-c:v", "qtrle")]
        for path in clips:
            track = self.track(item(path, 1, 6, scale=100, clip_in=.5))
            # Forwards, a loop (1.5 s remain after the start point), then backwards.
            for t, frame in ((1, 15), (2, 45), (2.5 - 1 / 30, 59), (2.5, 15), (4.2, 21), (1.2, 21)):
                layer = np.asarray(track.layer(t))
                self.assertGreater(layer[90, 60, 3], 250, path.name)
                self.assertLess(layer[90, 260, 3], 5, path.name)
                self.assertAlmostEqual(int(layer[90, 60, 0]), 20 + 3 * frame, delta=4, msg=f"{path.name} {t}")

    def test_unreadable_files_are_skipped(self):
        broken = self.root / "x.mp4"
        broken.write_bytes(b"no")
        layer = self.track(item(broken), item(self.root / "gone.png"), item(self.logo)).layer(2)
        self.assertIsNotNone(layer)


class ExportTests(Files):
    def frames(self, times, gpu, offset=0.0, **more):
        cfg = dict(BASE, enable_gpu=gpu, **more)
        with mock.patch("core.render_engine.get_canvas_size", return_value=SIZE):
            draw, used = _build_frame_renderer(np.zeros(22050 * 8), 22050, 8, str(self.grey), "", "", [], {}, cfg, 0,
                                               lambda: False, storyboard_time_offset=offset)
        try:
            return [draw(t).astype(int) for t in times]
        finally:
            for clip in used:
                _safe_close_clip(clip)

    def test_cpu_and_gpu_exports_match_the_layer(self):
        clip = self.counter("a.webm", "-c:v", "libvpx-vp9", "-pix_fmt", "yuva420p", "-crf", "4", "-b:v", "0")
        items = [item(clip, 1, 6, scale=100, opacity=70), item(self.logo, 2, 5, x=20)]
        track, times = self.track(*items), (.5, 1, 2.5, 5.5, 6.5)
        for gpu in (False, True):
            for t, got in zip(times, self.frames(times, gpu, overlay_items=items)):
                want = Image.open(self.grey).convert("RGBA")
                layer = track.layer(t)
                if layer:
                    want.alpha_composite(layer)
                self.assertLess(np.abs(got - np.asarray(want.convert("RGB"), int)).mean(), 2, (gpu, t))

    def test_shorts_use_song_time(self):
        (early, shown) = self.frames((0, 1.5), False, offset=20.0, overlay_items=[item(self.logo, 21, 23)])
        self.assertLess(np.abs(early - 100).max(), 3)
        self.assertGreater(shown[90, 100, 0], 240)

    def test_cinema_bars_stay_on_top(self):
        for gpu in (False, True):
            plain, = self.frames((2,), gpu, enable_letterbox=True)
            full, = self.frames((2,), gpu, enable_letterbox=True,
                                overlay_items=[item(self.grey, scale=100), item(self.logo, scale=120)])
            # The bars themselves let about 4 % through.
            np.testing.assert_allclose(full[3], plain[3], atol=12)
            self.assertGreater(full[90, 40, 0], 240)

    def test_remotion_files_reuse_repeated_frames(self):
        clip = self.counter("a.webm", "-c:v", "libvpx-vp9", "-pix_fmt", "yuva420p", "-crf", "4", "-b:v", "0", seconds=1)
        items = [item(clip, 21, 25, scale=100), item(self.logo, 19, 22, fade_out=1)]
        folder = self.root / "job"
        video, still = overlay_track.stage(items, *SIZE, 30, 20.0, 90, str(folder), "job")
        self.assertEqual((video["from"], len(video["order"]), len(video["files"])), (30, 60, 30))
        self.assertEqual(video["order"][:3], video["order"][30:33])
        self.assertEqual((still["from"], len(still["order"]), len(still["files"]), len(still["levels"])), (0, 60, 1, 60))
        self.assertEqual(len(os.listdir(folder)), 31)
        track = self.track(*items)
        with Image.open(folder / Path(video["files"][video["order"][40]]).name) as saved:
            want = track.picture(0, track.items[0], 20 + 70 / 30)[0]
            self.assertLess(np.abs(np.asarray(saved, int) - np.asarray(want, int)).mean(), 3)
        with self.assertRaises(InterruptedError):
            overlay_track.stage(items, *SIZE, 30, 20.0, 90, str(folder), "job", lambda: True)


class SoundTests(Files):
    def tone(self, name="beep.wav", seconds=1.0, level=.5, sr=48000):
        return write_wav_pcm16(np.full((int(sr * seconds), 2), level, np.float32), sr, str(self.root / name))

    def test_exact_start_length_gain_and_no_change_elsewhere(self):
        sr, song = 48000, np.full((48000 * 4, 2), .1, np.float32)
        kept = song.copy()
        beep = self.tone()
        sfx = [dict(path=beep, start_sec=1.5, end_sec=2.0, gain_db=-6.0206, clip_in=.25)]
        out = mix_audio_arrays(song, sr, dict(sfx=sfx))
        np.testing.assert_array_equal(song, kept)
        a, b = int(1.5 * sr), int(2.0 * sr)
        np.testing.assert_allclose(out[:a], .1, atol=1e-6)
        np.testing.assert_allclose(out[b:], .1, atol=1e-6)
        np.testing.assert_allclose(out[a + 200:b - 200], .35, atol=2e-3)
        self.assertLess(np.abs(np.diff(out[a - 5:b + 5, 0])).max(), .01)  # No click at either end.

    def test_fades_mono_song_end_and_missing_files(self):
        sr, beep = 22050, self.tone(seconds=2)
        sfx = [dict(path=beep, start_sec=0, end_sec=2, fade_in=1, fade_out=1),
               dict(path=beep, start_sec=2.9, end_sec=9), dict(path="gone.wav", start_sec=0, end_sec=1)]
        out = mix_audio_arrays(np.zeros(sr * 3, np.float32), sr, dict(sfx=sfx))
        self.assertEqual(out.shape, (sr * 3,))
        self.assertAlmostEqual(out[sr // 2], .25, delta=.01)
        self.assertAlmostEqual(out[sr * 3 // 2], .25, delta=.01)
        self.assertGreater(out[-200], .4)

    def test_loud_sounds_do_not_clip(self):
        beep = self.tone(level=.9)
        out = mix_audio_arrays(np.full((48000, 2), .9, np.float32), 48000,
                               dict(sfx=[dict(path=beep, start_sec=0, end_sec=1, gain_db=12)]))
        self.assertLess(np.abs(out).max(), 1)


class StudioTests(Files):
    def setUp(self):
        from PyQt6 import sip
        from PyQt6.QtWidgets import QApplication
        from studio_app import DreamerStudioWindow
        super().setUp()
        self.app = QApplication.instance() or QApplication([])
        self.w = w = DreamerStudioWindow(prompt_session=False)
        self.addCleanup(lambda: (w.close(), sip.delete(w)))
        w.save_session_state = w.save_last_config = lambda: None
        w.start_new_workspace(confirm=False, persist=False)
        self.song = write_wav_pcm16(np.full((22050 * 12, 2), .1, np.float32), 22050, str(self.root / "song.wav"))
        w.ent_audio.setText(self.song)
        w.load_audio_cache(self.song)
        w.ent_visual.setText(str(self.grey))
        w.load_visual_cache(str(self.grey))
        self.beep = write_wav_pcm16(np.full((22050, 2), .5, np.float32), 22050, str(self.root / "beep.wav"))
        w.undo_stack.clear()
        w.resize(1500, 900)
        w.show()
        self.app.processEvents()
        self.over, self.sound = w.overlay_lane, w.sound_lane

    def drag(self, lane, t, to, row=0):
        from PyQt6.QtCore import QPoint, Qt
        from PyQt6.QtTest import QTest
        x = lambda s: QPoint(round(w.timeline._sec_to_x(s)), 10 + 19 * row)
        w = self.w
        QTest.mousePress(lane, Qt.MouseButton.LeftButton, pos=x(t))
        for part in (.3, 1):
            QTest.mouseMove(lane, x(t + (to - t) * part))
        QTest.mouseRelease(lane, Qt.MouseButton.LeftButton, pos=x(to))

    def player(self):
        self.w._mix_timer.stop()
        self.w._apply_audio_mix_to_preview()
        return self.w.audio_player._sd_data

    def test_add_move_trim_delete_and_undo(self):
        w = self.w
        self.assertTrue(self.over.add(str(self.logo), 2))
        self.assertIs(w.tab_stack.currentWidget(), w._pages["clip"])
        self.assertIs(w.clip_panels.currentWidget(), self.over.inspector)
        self.drag(self.over, 4, 7)
        a = w.overlay_items[0]
        self.assertAlmostEqual(a["start_sec"], 5, delta=.05)
        self.assertAlmostEqual(a["end_sec"] - a["start_sec"], 5, places=2)
        self.drag(self.over, a["end_sec"], 8)
        self.assertAlmostEqual(w.overlay_items[0]["end_sec"], 8, delta=.05)
        self.drag(self.over, w.overlay_items[0]["start_sec"], 6)
        self.assertAlmostEqual(w.overlay_items[0]["start_sec"], 6, delta=.05)
        self.drag(self.over, 7, 30)  # Never leaves the song.
        self.assertLessEqual(w.overlay_items[0]["end_sec"], 12)
        self.over.add(str(self.logo), 11)
        self.assertEqual(self.over.rows(w.overlay_items), [0, 1])
        self.over.delete()
        self.assertEqual(len(w.overlay_items), 1)
        for _ in range(7):
            w.perform_undo()
        self.assertEqual(w.overlay_items, [])
        w.perform_redo()
        self.assertEqual(len(w.overlay_items), 1)

    def test_sound_trim_keeps_timing_and_stops_at_the_file_end(self):
        w = self.w
        self.sound.add(self.beep, 3)
        self.assertEqual((w.sfx_items[0]["start_sec"], w.sfx_items[0]["end_sec"]), (3, 4))
        self.drag(self.sound, 4, 9)
        self.assertEqual(w.sfx_items[0]["end_sec"], 4)
        self.drag(self.sound, 3, 3.4)
        s = w.sfx_items[0]
        self.assertAlmostEqual(s["clip_in"], s["start_sec"] - 3, places=2)
        self.drag(self.sound, s["start_sec"], 1)
        self.assertEqual((w.sfx_items[0]["start_sec"], w.sfx_items[0]["clip_in"]), (3, 0))
        self.assertFalse(self.sound.add(str(self.logo), 1))
        self.assertFalse(self.over.add(self.beep, 1))

    def test_one_selection_across_the_lanes(self):
        w = self.w
        w.apply_shots([dict(path=str(self.grey), start_sec=0)], "x")
        self.over.add(str(self.logo), 1)
        self.sound.add(self.beep, 1)
        self.assertIsNone(self.over.selected)
        self.drag(w.video_lane, 5, 5)
        self.assertIsNone(self.sound.selected)
        self.assertIs(w.clip_panels.currentWidget(), w.video_lane.inspector)

    def test_panel_edits_reach_picture_and_sound_and_share_one_undo(self):
        w = self.w
        self.over.add(str(self.logo), 1)
        w.preview_time = 3
        boxes = self.over.inspector.boxes
        for value in (45, 60, 100):
            boxes["scale"].setValue(value)
        w.perform_undo()
        self.assertEqual(w.overlay_items[0]["scale"], 40)
        self.sound.add(self.beep, 2)
        np.testing.assert_allclose(self.player()[int(2.5 * w.cached_sr)], .6, atol=.01)
        self.sound.inspector.boxes["gain_db"].setValue(-6)
        np.testing.assert_allclose(self.player()[int(2.5 * w.cached_sr)], .35, atol=.01)
        self.sound.inspector.boxes["clip_in"].setValue(5)  # Beyond the file.
        self.assertEqual(w.sfx_items[0]["clip_in"], 0)
        self.assertEqual(self.sound.inspector.boxes["clip_in"].value(), 0)
        self.sound.delete()
        np.testing.assert_allclose(self.player(), .1, atol=.001)

    def picture(self, t):
        self.w.preview_time = t
        with mock.patch.object(self.w.canvas, "set_frame_pil") as drawn:
            self.w.update_live_preview()
        return np.asarray(drawn.call_args.args[0].convert("RGB"), int)

    def test_preview_matches_in_every_mode(self):
        w = self.w
        for switch in (w.sw_vignette, w.sw_scrim, w.sw_wave, w.sw_cd, w.sw_pb):
            switch.setChecked(False)
        w.sl_dim.setValue(0)
        clip = self.counter("a.webm", "-c:v", "libvpx-vp9", "-pix_fmt", "yuva420p", "-crf", "4", "-b:v", "0")
        self.over.add(str(clip), 2)
        self.over.change(0, dict(fade_in=0, fade_out=0))
        for gpu in (False, True):
            w.sw_gpu.setChecked(gpu)
            before, now = self.picture(1), self.picture(3)
            h, width = now.shape[:2]
            self.assertAlmostEqual(now[h // 2, width // 4, 0], 110, delta=6)  # Frame 30 of the clip.
            np.testing.assert_allclose(now[h // 2, width * 3 // 4], before[h // 2, width * 3 // 4], atol=3)
        w.sw_remotion_renderer.setChecked(True)
        for template in (0, 1):
            w.cb_remotion_template.setCurrentIndex(template)
            # The card is only 8 or 9 levels apart: decoding rounds differently at some preview sizes.
            difference = np.abs(self.picture(3) - self.picture(1)).max(-1) > 4
            left, right = difference[:, :difference.shape[1] // 2 - 4], difference[:, difference.shape[1] // 2 + 4:]
            self.assertGreater(left[left.shape[0] // 3].mean(), .8, template)
            self.assertLess(right[right.shape[0] // 3].mean(), .1, template)

    def test_playback_never_waits_for_the_clip(self):
        clip = self.counter("a.webm", "-c:v", "libvpx-vp9", "-pix_fmt", "yuva420p", "-crf", "4", "-b:v", "0")
        self.over.add(str(clip), 2)
        self.w._close_storyboard_preview_videos()
        with mock.patch.object(type(self.w), "_preview_reads_async", return_value=True):
            self.picture(2.5)
            deadline = time.time() + 5
            while self.w._preview_overlay_layer(3, *SIZE) is None and time.time() < deadline:
                time.sleep(.02)
            self.assertIsNotNone(self.w._preview_overlay_layer(3, *SIZE))

    def test_saved_bundled_relinked_checked_and_exported(self):
        from core.preflight import run_export_preflight
        from core.projects import export_project_bundle_zip, import_project_bundle_zip
        w = self.w
        self.over.add(str(self.logo), 1)
        self.sound.add(self.beep, 2)
        saved = w._build_session_snapshot_dict()
        cfg = w._collect_render_style_cfg()
        self.assertEqual(cfg["overlay_items"], w.overlay_items)
        short = w._build_short_style_cfg(cfg, w._build_short_job_spec(str(self.grey), str(self.root), "t"))
        self.assertEqual(short["overlay_items"], w.overlay_items)
        export_project_bundle_zip({"session": saved}, str(self.root / "b.zip"))
        doc = import_project_bundle_zip(str(self.root / "b.zip"), str(self.root / "out"))
        moved = doc["session"]["overlay_items"][0]["path"], doc["session"]["sfx_items"][0]["path"]
        self.assertTrue(all(os.path.isfile(p) and "out" in p for p in moved))
        w.start_new_workspace(confirm=False, persist=False)
        self.assertEqual((w.overlay_items, w.sfx_items), ([], []))
        w.load_session_state(preloaded=saved)
        self.assertEqual((w.overlay_items, w.sfx_items), (saved["overlay_items"], saved["sfx_items"]))
        self.assertGreater(self.player()[int(2.5 * w.cached_sr)], .5)
        w.load_session_state(preloaded={k: v for k, v in saved.items() if k not in ("overlay_items", "sfx_items")})
        self.assertEqual((w.overlay_items, w.sfx_items), ([], []))  # A project from an older version.
        w.load_session_state(preloaded=saved)

        # The batch queue takes the tracks of the stored project, not those on screen.
        with mock.patch.object(w.batch_queue, "add_job") as add, \
                mock.patch.object(w, "_get_valid_output_dir", return_value=str(self.root)):
            w.apply_items("sfx_items", [], "x")
            w._enqueue_project_doc({"name": "p", "session": saved, "settings": w._collect_settings_dict()})
            queued = add.call_args.kwargs["style_cfg"]
        self.assertEqual((queued["overlay_items"], queued["audio_mix"]["sfx"]), (saved["overlay_items"], saved["sfx_items"]))
        w.load_session_state(preloaded=saved)

        os.remove(self.logo)
        os.remove(self.beep)
        self.assertLessEqual({str(self.logo), self.beep}, set(w.media_bin.missing_paths()))
        report = run_export_preflight(
            audio_path=self.song, visual_path=str(self.grey), audio_duration=12, subtitles_with_ln=[],
            unmatched_lines=set(), style_cfg={}, overlay_items=w.overlay_items, sfx_items=w.sfx_items, fast_burn=True)
        codes = [i.code for i in report.issues]
        self.assertEqual(codes.count("missing_track_item"), 2)
        self.assertIn("fast_burn_without_overlays", codes)
        w.media_bin.replace_paths({str(self.logo): moved[0], self.beep: moved[1]})
        self.assertEqual((w.overlay_items[0]["path"], w.sfx_items[0]["path"]), moved)

    def test_karaoke_version_gets_the_sounds_too(self):
        w = self.w
        self.sound.add(self.beep, 2)
        used = []

        def render(**k):
            from core.audio_io import load_audio_mono_ffmpeg
            used.append((k["audio_path"], load_audio_mono_ffmpeg(k["audio_path"], sr=22050)[0]))
            return k["output_path"]

        job = dict(label="k", visual_path=str(self.grey), output_path="k.mp4", style_cfg={}, start_sec=0, end_sec=None,
                   prog_range=(0, 100), use_ktv_instrumental=True)
        with mock.patch("core.audio_io.separate_instrumental_demucs", return_value=self.song), \
                mock.patch.object(w, "_render_single_mv", side_effect=render), \
                mock.patch.object(w, "_signals") as signals:  # The real one opens a message box.
            w._process_jobs_worker(self.song, "", "t", "", [job])
            signals.renderError.emit.assert_not_called()
        path, sound = used[0]
        self.assertAlmostEqual(sound[int(2.5 * 22050)], .6, delta=.02)
        self.assertFalse(os.path.exists(path))


if __name__ == "__main__":
    unittest.main()
