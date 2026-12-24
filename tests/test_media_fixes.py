"""Vocal separation, left trims, HDR colour, every queued short and complete bundles."""

import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PIL import Image

from core import clip_track, hdr, separation
from core.beat_analyzer import sample_storyboard_blend_ex
from tests.test_output_integrity import ffmpeg, tone

SUBTITLES = """[Script Info]
ScriptType: v4.00+

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

WORKER = """
import json, os, sys, time
from pathlib import Path
audio, vocals, rest, model, folder = sys.argv[2:]
Path(folder, "status.json").write_text('{"percent": 40}')
if "fail" in audio:
    Path(folder, "status.json").write_text('{"error": "boom"}'); sys.exit(1)
if "slow" in audio:
    Path(audio + ".pid").write_text(str(os.getpid())); time.sleep(60)
time.sleep(.6)
for path in (vocals, rest):
    Path(path).write_bytes(b"x" * 5000)
"""


def alive(pid):
    import ctypes

    handle = ctypes.windll.kernel32.OpenProcess(0x100000, False, pid)
    if not handle:
        return False
    try:
        # The python.exe of a venv starts a second process, which ends a moment after the first.
        return ctypes.windll.kernel32.WaitForSingleObject(handle, 5000) != 0
    finally:
        ctypes.windll.kernel32.CloseHandle(handle)


class Folder(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)


class SeparationTests(Folder):
    def setUp(self):
        super().setUp()
        worker = self.root / "worker.py"
        worker.write_text(WORKER, "utf-8")
        patch = mock.patch.object(separation, "_command", return_value=[sys.executable, str(worker)])
        patch.start()
        self.addCleanup(patch.stop)

    def stems(self, name, **more):
        from core.audio_io import separate_stems_demucs

        song = self.root / name
        song.write_bytes(b"song")
        return separate_stems_demucs(str(song), cache_root=str(self.root / "cache"), **more)

    def test_result_progress_and_cache(self):
        seen = []
        vocals, rest = self.stems("ok.wav", progress=seen.append)
        self.assertEqual(seen, [40])
        self.assertTrue(os.path.isfile(vocals) and os.path.isfile(rest))
        from core.audio_io import separate_stems_demucs

        def separate_again():
            return separate_stems_demucs(str(self.root / "ok.wav"), cache_root=str(self.root / "cache"))

        with mock.patch.object(separation, "separate", side_effect=AssertionError("must use the cache")):
            self.assertEqual(separate_again(), (vocals, rest))

    def test_cancel_ends_the_process_and_leaves_no_result(self):
        cancel = threading.Event()
        pid = self.root / "slow.wav.pid"

        def stop():
            while not pid.exists():
                time.sleep(.05)
            cancel.set()

        threading.Thread(target=stop, daemon=True).start()
        started = time.monotonic()
        with self.assertRaises(InterruptedError):
            self.stems("slow.wav", cancel_event=cancel)
        self.assertLess(time.monotonic() - started, 15)
        self.assertFalse(alive(int(pid.read_text())))
        self.assertEqual(list(self.root.rglob("*vocals.wav")), [])

    def test_stops_without_progress_but_has_no_total_limit(self):
        with mock.patch.object(separation, "STALLED_SECONDS", 1), self.assertRaisesRegex(RuntimeError, "沒有進展"):
            self.stems("slow.wav")

    def test_error_text_reaches_the_user(self):
        with self.assertRaisesRegex(RuntimeError, "boom"):
            self.stems("fail.wav")

    def test_packaged_program_calls_itself_and_the_studio_does_not_open(self):
        mock.patch.stopall()
        with mock.patch.object(sys, "frozen", True, create=True):
            self.assertEqual(separation._command(), [sys.executable])
        import app

        with mock.patch.object(sys, "argv", ["app", "--separate", "a", "b", "c", "htdemucs", "d"]), \
                mock.patch.object(separation, "main", return_value=7) as main, self.assertRaises(SystemExit) as end:
            app.main()
        self.assertEqual(end.exception.code, 7)
        main.assert_called_once_with(["a", "b", "c", "htdemucs", "d"])


def shot(start, end, path="b.mp4", **more):
    return dict(path=path, start_sec=start, end_sec=end, **more)


class LeftEdgeTests(unittest.TestCase):
    def source(self, track, i, t):
        """Seconds into the file that shot i shows at song time t, as every renderer computes it."""
        schedule = [(s["start_sec"], s["end_sec"], n) for n, s in enumerate(track)]
        a, a0, b, b0, _ = sample_storyboard_blend_ex(schedule, t, shots=track)
        begin = {a: a0, b: b0}[i]
        s = track[i]
        return float(s.get("clip_in") or 0) + (t - begin) * float(s.get("speed") or 1)

    def test_trim_keeps_every_picture_at_its_song_time(self):
        for more in ({}, {"hard_cut": True}, {"speed": 2.0}, {"clip_in": 3.0, "speed": .5}, {"phase": 1.5}):
            for gap in (True, False):
                with self.subTest(more=more, gap=gap):
                    track = [shot(0, 10, "a.mp4", **({"fill": True} if gap else {})), shot(10, 20, **more)]
                    before = self.source(track, 1, 16)
                    after, i = clip_track.adjust_clip(track, 1, 1, 13, roll=not gap)
                    self.assertEqual(after[i]["start_sec"], 13)
                    self.assertAlmostEqual(self.source(after, i, 16), before, places=2)
                    back, i = clip_track.adjust_clip(after, i, i, 10, roll=not gap)
                    self.assertAlmostEqual(self.source(back, i, 16), before, places=2)
                    self.assertAlmostEqual(back[i].get("phase") or 0, more.get("phase", 0), places=2)

    def test_longer_clip_uncovers_what_in_cut_off(self):
        track = [shot(0, 10, "", fill=True), shot(10, 20, clip_in=4.0, speed=2.0, hard_cut=True)]
        after, i = clip_track.adjust_clip(track, 1, 1, 9)
        self.assertEqual((after[i]["clip_in"], after[i].get("phase")), (2.0, None))
        self.assertAlmostEqual(self.source(after, i, 15), self.source(track, 1, 15), places=2)
        after, i = clip_track.adjust_clip(track, 1, 1, 5)  # Only two song seconds exist before In.
        self.assertEqual((after[i]["clip_in"], after[i].get("phase")), (0, None))

    def test_moving_a_clip_and_its_right_edge_leave_the_content_alone(self):
        track = [shot(0, 5, "", fill=True), shot(5, 10, phase=1.0, hard_cut=True), shot(10, 20, "", fill=True)]
        for edge, target in ((None, 12), (2, 8)):
            after, i = clip_track.adjust_clip(track, 1, edge, target)
            self.assertEqual(after[i]["phase"], 1.0)
        after, i = clip_track.adjust_clip(track, 1, None, 6, bounds=(6, 10))
        self.assertEqual(after[i]["phase"], 2.0)

    def test_camera_goes_on_too_and_plain_pictures_stay_clean(self):
        for more, phase in (({"camera": "in"}, 3.0), ({}, None)):
            track = [shot(0, 10, "", fill=True), shot(10, 20, "b.png", hard_cut=True, **more)]
            after, i = clip_track.adjust_clip(track, 1, 1, 13)
            self.assertEqual(after[i].get("phase"), phase)
        track[1].update(path="b.mp4", phase=2.0, camera_phase=4.0)
        after, i = clip_track.adjust_clip(track, 1, 1, 13)
        self.assertEqual((after[i]["phase"], after[i]["camera_phase"]), (5.0, 7.0))


class HdrTests(Folder):
    WANT = [(200, 60, 60), (128, 128, 128), (224, 172, 140), (60, 160, 60)]

    def clip(self, trc, name="hdr.mp4", size="160x90"):
        """Four known colours side by side, as a phone would record them."""
        path = self.root / name
        parts = [("-f", "lavfi", "-i", "color=c=0x%02X%02X%02X:s=%s:r=10:d=1" % (*c, size)) for c in self.WANT]
        ffmpeg(*[x for p in parts for x in p], "-filter_complex",
               "[0][1][2][3]hstack=4,format=gbrp,zscale=pin=709:tin=709:min=gbr:rin=pc:t=linear:npl=203:p=2020:m=gbr,"
               f"format=gbrpf32le,zscale=t={trc}:p=2020:m=2020_ncl:r=tv:npl=203,format=yuv420p10le",
               "-c:v", "libx265", "-x265-params", "log-level=error", "-color_trc", trc, "-color_primaries", "bt2020",
               "-colorspace", "bt2020nc", str(path))
        return path

    def check(self, picture, delta=14):
        h, w = picture.shape[:2]
        for n, want in enumerate(self.WANT):
            got = picture[h // 2, int(w * (n + .5) / 4), :3].astype(int)
            self.assertLessEqual(int(np.abs(got - want).max()), delta, f"{want} became {got}")

    def test_export_preview_proxy_and_quick_burn_show_the_original_colours(self):
        from core import preview_video
        from core.render_engine import convert_hdr_video_to_sdr, probe_media_info
        from lyrics_aligner import fast_preview_clip_ffmpeg

        song = tone(self.root / "song.wav", 44100, 3)
        for trc in ("arib-std-b67", "smpte2084"):
            with self.subTest(trc=trc):
                path = self.clip(trc, trc + ".mp4")
                out = str(self.root / (trc + "_sdr.mp4"))
                self.assertEqual(convert_hdr_video_to_sdr(str(path), out), out)
                self.assertFalse(probe_media_info(out)["is_hdr"])
                self.check(self.frame(out))
                self.check(self.frame(path))
                self.assertEqual(hdr.repair(out), "")
                with mock.patch.object(preview_video, "SHORT_SIDE", 60):
                    store = preview_video.ProxyStore(self.root / "proxies")
                    proxy = store._build(str(path))
                self.assertFalse(probe_media_info(str(proxy))["is_hdr"])
                self.check(self.frame(proxy))
                quick = fast_preview_clip_ffmpeg(song, str(path), SUBTITLES, 0, 1, 640, 90)
                self.addCleanup(os.remove, quick)
                self.check(self.frame(quick))

    def frame(self, path):
        from core.preview_video import _Source

        source = _Source(path, (320, 45), 1)
        try:
            return source.read(.3)
        finally:
            source.close()

    def test_remotion_gets_ordinary_copies_and_removes_them(self):
        from core.remotion_bridge import _without_hdr

        path = str(self.clip("arib-std-b67"))
        cfg, made = {"storyboard_items": [{"path": path, "start_sec": 0}, {"path": "x.png"}],
                     "overlay_items": [{"path": path}], "storyboard_paths": [path]}, []
        original = json.dumps(cfg)
        items = cfg["storyboard_items"]
        with mock.patch.object(tempfile, "tempdir", str(self.root)):
            visual = _without_hdr(cfg, path, made)
        self.assertEqual(made, [visual])
        self.assertEqual([cfg["storyboard_items"][0]["path"], cfg["overlay_items"][0]["path"],
                          cfg["storyboard_paths"][0]], [visual] * 3)
        self.assertEqual(items, json.loads(original)["storyboard_items"])  # The project itself is untouched.
        self.check(self.frame(visual))


class QueueTests(Folder):
    def queue(self, shorts):
        from core.projects import BatchRenderQueue

        queue = BatchRenderQueue()
        queue.add_job(title="歌", audio_path="a", visual_path="v", cd_cover_path="", lyrics_text="", output_path="m.mp4",
                      style_cfg={}, subtitles=[], short_jobs=[
                          dict(visual_path="v", output_path=f"s{n}.mp4", style_cfg={"n": n}, start_sec=n, end_sec=n + 5)
                          for n in range(shorts)])
        return queue

    def test_every_short_is_rendered_and_one_failure_keeps_the_rest(self):
        calls = []

        def render(**kw):
            calls.append((kw["output_path"], kw["prog_range"], kw["start_sec"]))
            if kw["output_path"] == broken:
                raise RuntimeError("壞了")
            return kw["output_path"]

        broken = None
        queue = self.queue(3)
        self.assertEqual(queue.run_all(render)["outputs"], ["m.mp4", "s0.mp4", "s1.mp4", "s2.mp4"])
        ranges = [c[1] for c in calls]
        self.assertEqual((ranges[0], round(ranges[-1][1], 6)), ((0.0, 72.0), 100))
        for a, b in zip(ranges, ranges[1:]):
            self.assertAlmostEqual(a[1], b[0])
        broken, queue = "s1.mp4", self.queue(3)
        result = queue.run_all(render)
        self.assertEqual((result["failed"], result["outputs"]), (1, ["m.mp4", "s0.mp4", "s2.mp4"]))
        self.assertIn("9:16 2/3：壞了", queue.jobs[0]["error"])


class StudioTests(Folder):
    @classmethod
    def setUpClass(cls):
        from PyQt6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from studio_app import DreamerStudioWindow

        super().setUp()
        self.song = tone(self.root / "song.wav", 44100, 20)
        self.image, self.other = str(self.root / "bg.png"), str(self.root / "own.png")
        for path in (self.image, self.other):
            Image.new("RGB", (320, 180)).save(path)
        self.w = w = DreamerStudioWindow(prompt_session=False)
        w.save_last_config = w.save_session_state = lambda *a, **k: None
        w._get_valid_output_dir = lambda **k: str(self.root)
        self.addCleanup(self.release)

    def release(self):
        from PyQt6 import sip

        self.w.close()
        sip.delete(self.w)

    EXTRAS = [{"start": 6, "end": 11, "label": "S2", "visual_path": ""}, {"start": 12, "end": 18, "label": "S3"}]

    def test_queue_takes_all_shorts_from_the_studio_and_from_projects(self):
        w = self.w
        extras = [dict(self.EXTRAS[0]), dict(self.EXTRAS[1], visual_path=self.other)]
        board = [{"path": self.image, "start_sec": 0.0}]
        w._enqueue_project_doc({"name": "P", "settings": {"enable_dual_short": True}, "session": {
            "audio_path": self.song, "visual_path": self.image, "extra_short_clips": extras, "storyboard_items": board}})
        w.ent_audio.setText(self.song)
        w.ent_visual.setText(self.image)
        w.sw_dual_short.setChecked(True)
        w.extra_short_clips = extras
        w.storyboard_items = list(board)
        w._enqueue_current_workspace_job()
        paths = set()
        for job in w.batch_queue.jobs:
            shorts = job["short_jobs"]
            self.assertEqual([(s["start_sec"], s["end_sec"]) for s in shorts[1:]], [(6, 11), (12, 18)])
            self.assertEqual([s["visual_path"] for s in shorts], [self.image, self.image, self.other])
            self.assertEqual([bool(s["style_cfg"]["storyboard_items"]) for s in shorts], [True, True, False])
            paths |= {job["output_path"], *(s["output_path"] for s in shorts)}
        self.assertEqual(len(paths), 8)
        single = w._build_all_short_jobs(w._collect_render_style_cfg(), self.image, str(self.root), "x")
        self.assertEqual([s["start_sec"] for s in single], [s["start_sec"] for s in shorts])
        w.batch_queue.jobs.clear()

    def test_queue_progress_of_the_mix_stays_inside_each_output(self):
        w, seen = self.w, []
        with mock.patch.object(w, "_render_single_mv", return_value="out.mp4"):
            w._render_queue_mv(audio_path=self.song, visual_path=self.image, output_path="out.mp4", prog_range=(72, 82),
                               style_cfg={"audio_mix": {"master_gain_db": -6.0}}, cancel_event=threading.Event(),
                               progress_callback=lambda pct, *_: seen.append(pct))
        self.assertTrue(seen)
        self.assertTrue(all(72 <= pct <= 82 for pct in seen), seen)

    def test_cancel_button_and_song_change_during_separation(self):
        w = self.w
        w.ent_audio.setText(self.song)
        started = threading.Event()

        def separate(path, cancel_event=None, progress=None):
            progress(30)
            started.set()
            if not cancel_event.wait(10):
                raise AssertionError("was not cancelled")
            raise InterruptedError

        with mock.patch("studio_app.separate_stems_demucs", side_effect=separate):
            w.start_separate_stems_action()
            self.assertTrue(started.wait(5))
            self.assertTrue(w.btn_sep_stems.isEnabled())
            self.wait(lambda: "30%" in w.lbl_stems_status.text())
            w.start_separate_stems_action()
            self.wait(lambda: not w._is_separating_stems)
        self.assertIn("分離人聲", w.btn_sep_stems.text())
        self.assertEqual(w.stems_vocals_path, "")

    def wait(self, done):
        until = time.monotonic() + 8
        while not done():
            self.assertLess(time.monotonic(), until)
            self.app.processEvents()
            time.sleep(.02)

    def test_dragging_the_left_edge_keeps_the_picture_with_the_song(self):
        """Through the real mouse handlers, also where the drag creates or removes a transition."""
        from PyQt6.QtCore import QPoint, Qt
        from PyQt6.QtTest import QTest

        w, lane = self.w, self.w.video_lane
        clips = []
        for name in ("a.mp4", "b.mp4"):
            clips.append(str(self.root / name))
            ffmpeg("-f", "lavfi", "-i", "testsrc=s=160x90:r=10:d=12", clips[-1])
        w.start_new_workspace(confirm=False, persist=False)
        w.ent_audio.setText(self.song)
        w.load_audio_cache(self.song)
        w.ent_visual.setText(self.image)
        w.load_visual_cache(self.image)
        w.resize(1500, 900)
        w.show()
        source = LeftEdgeTests().source
        for mode, start, to in ((1, 6, 9), (1, 9, 6), (2, 6, 8.5), (2, 6, 4)):
            with self.subTest(mode=mode, start=start, to=to):
                shots = [shot(0, 6, clips[0], hard_cut=True), shot(start, 18, clips[1], phase=4.0, auto_transition=True)]
                if start > 6:
                    shots.insert(1, shot(6, start, self.image, fill=True, hard_cut=True))
                    shots[2]["hard_cut"] = True
                w.apply_shots(shots, "test")
                lane.mode.setCurrentIndex(mode)
                lane.refresh()
                self.app.processEvents()
                before, i = lane.track(), len(shots) - 1
                x = [QPoint(round(w.timeline._sec_to_x(t)), lane.height() // 2) for t in (start, (start + to) / 2, to)]
                x[0].setX(x[0].x() + 1)
                QTest.mousePress(lane, Qt.MouseButton.LeftButton, pos=x[0])
                for point in x[1:]:
                    QTest.mouseMove(lane, point)
                QTest.mouseRelease(lane, Qt.MouseButton.LeftButton, pos=x[-1])
                after = lane.track()
                j = next(n for n, s in enumerate(after) if s["path"] == clips[1])
                self.assertAlmostEqual(after[j]["start_sec"], to, delta=.2)
                self.assertAlmostEqual(source(after, j, 14), source(before, i, 14), places=2)

    def test_relink_covers_logo_and_ambient_sound(self):
        w = self.w
        w.ent_short_brand_logo.setText("Z:/lost/logo.png")
        w.audio_mix_cfg.update(ambient_preset="custom", ambient_path="Z:/lost/rain.wav")
        self.assertEqual({os.path.basename(p) for p in w.media_bin.missing_paths()} & {"logo.png", "rain.wav"},
                         {"logo.png", "rain.wav"})
        w.media_bin.replace_paths({"Z:/lost/logo.png": self.other, "Z:/lost/rain.wav": self.song})
        self.assertEqual(w.ent_short_brand_logo.text(), self.other)
        self.assertEqual(w.audio_mix_cfg["ambient_path"], self.song)


class BundleTests(Folder):
    def test_bundle_carries_sound_logo_and_short_backgrounds(self):
        from core.projects import export_project_bundle_zip, import_project_bundle_zip

        old = self.root / "old"
        old.mkdir()
        names = ("song.wav", "rain.wav", "logo.png", "short2.png")
        for name in names:
            (old / name).write_bytes(name.encode())
        clips = [{"start": 1, "end": 5, "label": "S2", "visual_path": str(old / "short2.png")}]
        doc = {"name": "P", "session": {"audio_path": str(old / "song.wav"), "extra_short_clips": clips},
               "settings": {"short_brand_logo_path": str(old / "logo.png"), "extra_short_clips": clips,
                            "audio_mix": {"ambient_preset": "custom", "ambient_path": str(old / "rain.wav")}}}
        original = json.dumps(doc)
        self.assertEqual(export_project_bundle_zip(doc, str(self.root / "p.zip"))["asset_count"], 4)
        self.assertEqual(json.dumps(doc), original)
        for name in names:
            (old / name).unlink()
        back = import_project_bundle_zip(str(self.root / "p.zip"), str(self.root / "new"))
        back = back.get("doc", back)
        found = [back["session"]["audio_path"], back["settings"]["audio_mix"]["ambient_path"],
                 back["settings"]["short_brand_logo_path"], back["session"]["extra_short_clips"][0]["visual_path"]]
        self.assertEqual([Path(p).read_bytes().decode() for p in found], list(names))
        self.assertEqual(back["settings"]["extra_short_clips"][0]["visual_path"], found[3])


if __name__ == "__main__":
    unittest.main()
