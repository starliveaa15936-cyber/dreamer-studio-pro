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
        self.assertTrue(job.done("1.00"))
        self.assertEqual(produce(job, "1.00"), dest)
