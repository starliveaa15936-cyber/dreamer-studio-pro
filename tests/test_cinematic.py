import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.cinematic.jobs import OUT, pick_images, scan
from core.cinematic.prelude import frames_before_lyrics


class Cinema(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)

    def touch(self, *files):
        for name in files:
            p = self.root / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.touch()

    def test_op_timing_selection_and_handoff(self):
        from core.cinematic.anime import timeline
        from core.cinematic.prelude import images_for, return_fade_frames
        self.touch(*(f"{i:02}.png" for i in range(25)))
        cfg = {"prelude_dir": str(self.root)}
        self.assertEqual(len(images_for(cfg, "", "")), 20)
        self.assertGreater(return_fade_frames(cfg, 30), 0)
        for style in ("op1", "op2"):
            cfg["prelude_style"] = style
            self.assertEqual(len(images_for(cfg, "", "")), 23)
            self.assertEqual(return_fade_frames(cfg, 30), 0)
        self.assertEqual(timeline(1, 30), [22.0])
        for n, fps in ((12, 24), (90, 30), (784, 30), (1900, 60)):
            clock = timeline(n, fps)
            self.assertEqual(len(clock), n)
            self.assertEqual(clock[-1], 27.14)
            self.assertTrue(any(21.8 <= t <= 24.25 for t in clock))

    def test_batch_op_has_separate_filename_and_cache(self):
        from core.cinematic.jobs import video_name
        from core.cinematic.worker import produce
        self.touch("Song.wav", "Song.lrc", "01.png")
        job = scan(self.root)[0][0]
        def fake_render(paths, title, target, frames, fps, report, *, style, audio):
            self.assertEqual(style, "op2")
            self.assertEqual(audio, str(job.audio))
            self.assertEqual(frames, 180)
            target.write_bytes(b"movie")
            return paths
        with patch("core.cinematic.worker.subtitles_for", return_value=([(7, 8, "歌詞")], [])), \
                patch("core.render_engine.probe_media_info", side_effect=[
                    {"duration": 15, "has_audio": True},
                    {"duration": 6, "has_video": True, "has_audio": False},
                ]), patch("core.cinematic.opener.opener", side_effect=fake_render):
            folder = produce(job, "op2:1.00")
        self.assertTrue((folder / video_name("Song", "op2")).is_file())
        self.assertTrue(job.done("op2:1.00"))
        self.assertFalse(job.done("op1:1.00"))
        self.assertFalse(job.done("1.00"))

    def test_multi_folder_order_and_exclusion(self):
        self.touch(
            "榜首/榜首.mp3",
            "榜首/榜首.lrc",
            "榜首/圖片/10.jpg",
            "榜首/圖片/2.jpeg",
            "榜首/圖片/1.png",
            "B/Test.WAV",
            "B/Test.SRT",
            "B/art.webp",
            f"{OUT}/out.mp3",
        )
        jobs, issues = scan(self.root)
        self.assertFalse(issues)
        self.assertEqual(len(jobs), 2)
        j = next(j for j in jobs if j.name == "榜首")
        self.assertEqual([p.stem for p in j.images], ["1", "2", "10"])
        self.assertNotEqual(j.destination("0.50"), j.destination("1.00"))
        old = j.destination("1.00")
        j.images[0].write_bytes(b"changed")
        self.assertNotEqual(old, j.destination("1.00"))

    def test_shared_folder_requires_matching_assets(self):
        self.touch("A.wav", "B.wav", "A.lrc", "B.txt", "A_圖片/p.png", "cover.png")
        jobs, issues = scan(self.root)
        self.assertEqual([j.name for j in jobs], ["A"])
        self.assertIn("B", issues[0])

    def test_intro_selection(self):
        self.assertEqual(pick_images([1]), [1])
        s = pick_images(range(61))
        self.assertEqual((len(set(s)), s[0], s[-1]), (20, 0, 60))
        self.assertEqual(list(s), sorted(s))

    def test_recommendations_follow_usable_intro(self):
        from core.cinematic.prelude import image_limit, recommended_images

        lyrics = [(0, 1, "  "), (30.32, 34, "第一句")]
        for fps in (24, 30, 60):
            for start, gap, expected in [
                (0, 1, 20),
                (17, 1, 16),
                (17, 5.32, 12),
                (17, 11.32, 4),
                (17, 14, 0),
            ]:
                n = frames_before_lyrics(lyrics, gap, fps, start)
                self.assertEqual(recommended_images(n, fps), expected)
            for frames in range(25 * fps):
                self.assertLessEqual(
                    recommended_images(frames, fps), image_limit(frames, fps)
                )
        self.assertEqual(recommended_images(frames_before_lyrics([])), 0)

    def test_timing(self):
        lyrics = [(18, 20, "夜雨")]
        self.assertEqual(frames_before_lyrics(lyrics), 510)
        self.assertEqual(frames_before_lyrics(lyrics, 0.5, 24, 10), 180)
        self.assertEqual(frames_before_lyrics(lyrics, 1, 30, 17), 0)
        self.assertEqual(frames_before_lyrics(lyrics, 1, 30, 20), 0)
        self.assertEqual(frames_before_lyrics([(3.42, 5, "短")]), 72)
        self.assertEqual(frames_before_lyrics([], 0), 0)
        self.assertEqual(frames_before_lyrics([(0, 2, "直接開唱")]), 0)
        self.assertEqual(frames_before_lyrics([(0, 2, ""), (8.8, 12, "首句")]), 234)

    def test_title_is_reached_before_fade_at_all_lengths(self):
        from core.cinematic.prelude import timing

        for fps in (15, 24, 30, 60):
            for count in (
                1,
                2,
                3,
                4,
                5,
                10,
                15,
                fps,
                2 * fps,
                5 * fps,
                12 * fps,
                30 * fps,
            ):
                clock = timing(count, fps)
                self.assertEqual(len(clock), count)
                self.assertEqual(clock, sorted(clock))
                self.assertTrue(any(11.35 <= t <= 14.24 for t in clock))
                if count >= 4:
                    self.assertTrue(any(t < 8.36 for t in clock))
                    self.assertTrue(any(8.36 <= t < 11.35 for t in clock))
                if count >= 4 * fps:
                    self.assertGreaterEqual(
                        sum(11.35 <= t <= 14.24 for t in clock), int(1.6 * fps)
                    )

    def test_skip_short_no_audio_or_extra_movie(self):
        from core.cinematic.worker import produce

        self.touch("A.wav", "A.lrc", "a.jpg")
        job = scan(self.root)[0][0]
        job.lyrics.write_text("[00:00.50]短歌詞", encoding="utf-8")
        with (
            patch(
                "core.render_engine.probe_media_info",
                return_value={"duration": 30, "has_audio": True},
            ),
            patch("core.cinematic.opener.opener") as render,
        ):
            self.assertIsNone(produce(job, "1.00"))
            render.assert_not_called()
        self.assertFalse(job.destination("1.00").exists())

    def test_txt_uses_aligner(self):
        from core.cinematic.worker import subtitles_for

        self.touch("A.wav", "A.txt", "a.jpg")
        job = scan(self.root)[0][0]
        job.lyrics.write_text("夜雨", encoding="utf-8")
        with patch(
            "lyrics_aligner.align_lyrics",
            return_value={
                "lines": [{"start": 1.0, "end": 3.0, "text": "夜雨", "words": []}]
            },
        ) as align:
            subs, _ = subtitles_for(job, 5.0)
        self.assertEqual(subs[0], (1.0, 3.0, "夜雨"))
        align.assert_called_once()

    def test_timecoded_lyrics_and_bad_timestamps(self):
        from core.cinematic.worker import subtitles_for

        self.touch("A.wav", "A.lrc", "a.jpg")
        job = scan(self.root)[0][0]
        job.lyrics.write_text("[00:01.23]第一句\n[00:09.23]尾句", encoding="utf-8")
        self.assertEqual(subtitles_for(job, 12.0)[0][0][0], 1.23)
        with self.assertRaises(ValueError):
            subtitles_for(job, 5.0)

    def test_atomic_failure_and_skip(self):
        from core.cinematic.worker import produce

        self.touch("A.wav", "A.lrc", "a.jpg")
        job = scan(self.root)[0][0]
        job.lyrics.write_text("[00:07]歌詞", encoding="utf-8")
        with (
            patch(
                "core.render_engine.probe_media_info",
                return_value={"duration": 30, "has_audio": True},
            ),
            patch("core.cinematic.opener.opener", side_effect=RuntimeError("failed")),
            self.assertRaisesRegex(RuntimeError, "failed"),
        ):
            produce(job, "1.00")
        self.assertFalse(job.destination("1.00").exists())
        dest = job.destination("1.00")
        dest.mkdir()
        for name in (
            "A_無聲前奏.mp4",
            "製作紀錄.json",
        ):
            (dest / name).touch()
        self.assertFalse(job.done("1.00"))
        with self.assertRaises(ValueError):
            produce(job, "1.00")
        video = dest / "A_無聲前奏.mp4"
        video.write_bytes(b"video")
        self.assertFalse(job.done("1.00"))
        (dest / "製作紀錄.json").write_text(json.dumps({
            "title": "A", "input_id": job.fingerprint("1.00"),
            "gap_seconds": 1, "video_bytes": 5,
        }), encoding="utf-8")
        self.assertTrue(job.done("1.00"))
        self.assertEqual(produce(job, "1.00"), dest)
        video.write_bytes(b"vid")
        self.assertFalse(job.done("1.00"))

    def test_prepare_respects_explicit_width_height(self):
        from core.cinematic.prelude import prepare

        self.touch("song.mp3", "pics/01.png")
        captured = {}

        def fake_opener(paths, name, out, count, fps, report, cancel, size, **options):
            captured["size"] = size

        with patch("core.cinematic.opener.opener", side_effect=fake_opener):
            prepare(
                {
                    "aspect_ratio": "1:1",
                    "width": 1920,
                    "height": 1080,
                    "fps": 30,
                    "prelude_dir": str(self.root / "pics"),
                    "prelude_gap": 1.0,
                },
                str(self.root / "song.mp3"),
                "",
                "Test",
                [(6.0, 8.0, "第一句")],
                0.0,
                30.0,
                str(self.root),
                lambda *_: None,
                None,
            )
        self.assertEqual(captured["size"], (1920, 1080))

    def test_apply_external_uses_scale2ref_and_reports_stderr(self):
        from core.cinematic.prelude import apply_external

        out_mp4 = self.root / "out.mp4"
        out_mp4.touch()
        captured_cmd = {}

        class FakeProc:
            returncode = 1

            def __init__(self, cmd, **kwargs):
                import io

                captured_cmd["cmd"] = cmd
                self.stderr = io.BytesIO(b"x" * 200_000 + b"\nfake ffmpeg failure")

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def poll(self):
                return 1

        with (
            patch("core.cinematic.prelude.prepare", return_value=(str(self.root / "p.mp4"), 30)),
            patch("subprocess.Popen", FakeProc),
            self.assertRaisesRegex(RuntimeError, "fake ffmpeg failure"),
        ):
            apply_external(
                str(out_mp4),
                {"enable_prelude": True},
                str(self.root / "a.mp3"),
                "",
                "T",
                [(5.0, 7.0, "hi")],
                0.0,
                20.0,
                lambda *_: None,
                None,
            )
        fc_idx = captured_cmd["cmd"].index("-filter_complex") + 1
        self.assertIn("scale2ref", captured_cmd["cmd"][fc_idx])

    def test_worker_records_first_non_empty_lyric(self):
        import json
        from core.cinematic.worker import produce

        self.touch("A.wav", "A.lrc", "a.jpg")
        job = scan(self.root)[0][0]
        job.lyrics.write_text("[00:01.00]   \n[00:07.50]真正第一句", encoding="utf-8")

        def fake_opener(selected, name, out, count, fps, report, **options):
            out.write_bytes(b"video")
            return selected

        with (
            patch(
                "core.render_engine.probe_media_info",
                side_effect=[
                    {"duration": 30.0, "has_audio": True},
                    {"duration": 6.5, "has_video": True, "has_audio": False},
                ],
            ),
            patch("core.cinematic.opener.opener", side_effect=fake_opener),
        ):
            dest = produce(job, "1.00")
        meta = json.loads((dest / "製作紀錄.json").read_text(encoding="utf-8"))
        self.assertAlmostEqual(meta["first_lyric"], 7.5, places=2)

    def test_project_bundle_packs_and_restores_prelude_dir(self):
        from core.projects import export_project_bundle_zip, import_project_bundle_zip

        self.touch("song.mp3", "prelude_pics/01.png", "prelude_pics/02.jpg")
        shared_img = str(self.root / "prelude_pics/01.png")
        doc = {
            "name": "BundleTest",
            "session": {
                "audio_path": str(self.root / "song.mp3"),
                "visual_path": shared_img,
                "prelude_dir": str(self.root / "prelude_pics"),
                "enable_prelude": True,
                "prelude_gap": 1.25,
            },
            "settings": {},
        }
        zip_path = str(self.root / "bundle.zip")
        res = export_project_bundle_zip(doc, zip_path)
        self.assertGreaterEqual(res["asset_count"], 4)
        extract_dir = str(self.root / "extracted")
        restored = import_project_bundle_zip(zip_path, extract_dir)
        restored_dir = Path(restored["session"]["prelude_dir"])
        self.assertTrue(restored_dir.is_dir())
        self.assertEqual(sorted(p.name for p in restored_dir.iterdir()), ["01.png", "02.jpg"])
        self.assertTrue(Path(restored["session"]["visual_path"]).is_file())

    def test_graphics_gl_context_friendly_error(self):
        from core.cinematic.graphics import create_renderer

        with (
            patch("moderngl.create_standalone_context", side_effect=RuntimeError("no gl")),
            self.assertRaisesRegex(RuntimeError, "OpenGL 3.3"),
        ):
            create_renderer([], "測試")

    def test_worker_rename_race_already_done(self):
        from core.cinematic.worker import produce

        self.touch("A.wav", "A.lrc", "a.jpg")
        job = scan(self.root)[0][0]
        job.lyrics.write_text("[00:07.00]歌詞", encoding="utf-8")
        target = job.destination("1.00")

        def fake_opener(selected, name, out, count, fps, report, **options):
            out.write_bytes(b"video")
            return selected

        orig_rename = Path.rename

        def racing_rename(self_path, dst):
            if dst == target:
                target.mkdir(parents=True, exist_ok=True)
                for file in self_path.iterdir():
                    (target / file.name).write_bytes(file.read_bytes())
                raise FileExistsError("already created by sibling")
            return orig_rename(self_path, dst)

        with (
            patch(
                "core.render_engine.probe_media_info",
                side_effect=[
                    {"duration": 30.0, "has_audio": True},
                    {"duration": 6.0, "has_video": True, "has_audio": False},
                    {"duration": 6.0, "has_video": True, "has_audio": False},
                ],
            ),
            patch("core.cinematic.opener.opener", side_effect=fake_opener),
            patch.object(Path, "rename", racing_rename),
        ):
            res = produce(job, "1.00")
        self.assertEqual(res, target)

    def test_probe_media_duration_timeout_returns_zero(self):
        import subprocess
        import lyrics_aligner

        with patch(
            "subprocess.run",
            side_effect=subprocess.TimeoutExpired(cmd=["ffmpeg"], timeout=30),
        ):
            self.assertEqual(lyrics_aligner._probe_media_duration("fake.mp3"), 0.0)

    def test_render_mixin_bg_thread_tracking_and_join(self):
        import threading
        from studio.render_mixin import RenderMixin

        class Dummy(RenderMixin):
            pass

        d = Dummy()
        finished = threading.Event()

        def work():
            finished.wait(0.05)
            finished.set()

        d._start_bg_thread(work, name="test-worker")
        d._join_bg_threads(timeout_sec=2.0)
        self.assertTrue(finished.is_set())
        self.assertEqual(len(d._active_bg_threads), 0)
