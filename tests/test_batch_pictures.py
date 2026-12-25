"""The batch places pictures by lyric file name and holds back songs whose vocal starts are unclear."""

import io
import json
import os
import tempfile
import unittest
import wave
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PIL import Image

import cli
from core.section_shots import spread
from core.automation_pipeline import (
    arrange_lyric_pictures, compute_job_fingerprint, evaluate_headless_qc, find_lyric_pictures, qc_still_satisfied,
)

SONG = [(2.0, 4.0, "星光照亮夜空"), (4.0, 6.0, "我們一起往前走"), (6.0, 8.0, "雨停在窗邊")]
LRC = "".join(f"[00:{int(s):02d}.00]{t}\n" for s, _, t in SONG)


class Case(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)

    def picture(self, path, colour="red"):
        path = self.dir / path
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (320, 180), colour).save(path)
        return str(path)

    def write(self, path, text=""):
        path = self.dir / path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return str(path)

    def tone(self, path, seconds=10):
        path = self.dir / path
        path.parent.mkdir(parents=True, exist_ok=True)
        t = np.arange(int(22050 * seconds)) / 22050
        with wave.open(str(path), "wb") as f:
            f.setparams((1, 2, 22050, 0, "NONE", ""))
            f.writeframes((np.sin(2 * np.pi * 330 * t) * 12000).astype(np.int16).tobytes())
        return str(path)

    def names(self, paths):
        return [os.path.basename(p) for p in paths]


class DiscoverTests(Case):
    def test_both_ways_to_keep_a_song(self):
        self.write("甲.mp3")
        self.write("甲.lrc")
        self.picture("甲.png")
        self.picture("甲_圖片/第一句.png")
        self.write("乙/歌.mp3")
        self.write("乙/歌詞檔.txt")
        self.picture("乙/歌.png")
        self.picture("乙/歌_2.png")  # A song whose title is also a line: the second time it is sung.
        self.picture("乙/一句.jpg")
        self.write("乙/歌_MV.mp4")
        self.write("專輯/1.mp3")
        self.write("專輯/2.mp3")
        self.picture("只有圖/a.png")
        with redirect_stderr(io.StringIO()) as err:
            first, second = cli.discover_batch_songs(str(self.dir))
        self.assertIn("專輯", err.getvalue())
        self.assertEqual((first["title"], self.names(first["pictures"])), ("甲", ["第一句.png"]))
        self.assertEqual(os.path.basename(first["visual"]), "甲.png")
        self.assertEqual((second["title"], os.path.basename(second["lyrics"])), ("歌", "歌詞檔.txt"))
        self.assertEqual(os.path.basename(second["visual"]), "歌.png")
        self.assertEqual(sorted(self.names(second["pictures"])), ["一句.jpg", "歌_2.png"])

    def test_the_folder_of_a_song_is_not_another_song(self):
        self.write("甲.mp3")
        self.write("甲/人聲.wav")
        self.picture("甲/一句.png")
        jobs = cli.discover_batch_songs(str(self.dir))
        self.assertEqual([(j["title"], self.names(j["pictures"])) for j in jobs], [("甲", ["一句.png"])])

    def test_loose_files_next_to_many_songs_belong_to_none(self):
        audio = self.write("甲.mp3")
        self.picture("一句.png")
        self.assertEqual(find_lyric_pictures(audio), [])

    def test_fingerprint_follows_the_pictures_and_stays_without_them(self):
        audio, one = self.write("甲.mp3"), self.picture("a.png")
        same = dict(audio_path=audio, lyrics_path="", visual_path="", options_signature={"a": 1})
        plain = compute_job_fingerprint(**same)
        self.assertEqual(plain, compute_job_fingerprint(**same, pictures=[]))
        before = compute_job_fingerprint(**same, pictures=[one])
        self.assertNotEqual(plain, before)
        os.utime(one, (1, 1))
        self.assertNotEqual(before, compute_job_fingerprint(**same, pictures=[one]))


class ArrangeTests(Case):
    def test_each_line_gets_its_picture_and_the_first_one_opens(self):
        files = [self.picture(f"{i}_{text}.png") for i, (_, _, text) in enumerate(SONG, 1)]
        plan = arrange_lyric_pictures(files, SONG, 10)
        self.assertEqual([(s["start_sec"], s["path"]) for s in plan["items"]], [(0.0, files[0]), (4.0, files[1]), (6.0, files[2])])
        self.assertEqual([s["hard_cut"] for s in plan["items"]], [True, False, False])
        self.assertEqual((plan["placed"], plan["notes"], plan["background"]), (3, [], files[0]))

    def test_a_given_background_stays_until_the_first_line(self):
        background, line = self.picture("bg.png"), self.picture("星光照亮夜空.png")
        items = arrange_lyric_pictures([line], SONG, 10, background)["items"]
        self.assertEqual([(s["start_sec"], s["path"], bool(s.get("fill"))) for s in items],
                         [(0, background, True), (2.0, line, False)])

    def test_everything_uncertain_is_written_down(self):
        sure, close = self.picture("星光照亮夜空.png"), self.picture("我們一起向前走.png")
        broken, stray = self.write("雨停在窗邊.png", "not a picture"), self.picture("封面.png")
        plan = arrange_lyric_pictures([sure, close, broken, stray], SONG, 10)
        notes = "\n".join(plan["notes"])
        self.assertEqual(plan["placed"], 2)
        self.assertNotIn(broken, [s["path"] for s in plan["items"]])
        self.assertRegex(notes, "00:04.00「我們一起往前走」用了 我們一起向前走.png.*請確認")
        self.assertIn("沒用到 雨停在窗邊.png：檔案無法讀取", notes)
        self.assertIn("沒用到 封面.png", notes)
        self.assertNotIn("星光", notes)

    def test_numbered_pictures_only_give_a_background(self):
        plan = arrange_lyric_pictures([self.picture("1.png"), self.picture("2.png")], SONG, 10)
        self.assertEqual((plan["items"], self.names([plan["background"]]), plan["placed"]), ([], ["1.png"], 0))
        self.assertIn("用「1.png」當整首的背景", plan["notes"][0])


    def test_numbered_pictures_follow_the_sections(self):
        files = [self.picture(f"{n}.png") for n in range(1, 5)]
        cover = self.picture("封面.png")
        rhythm = dict(beats=[i / 2 for i in range(240)], chorus_ranges=[(40, 60), (90, 110)], section_cuts=[40, 60, 90, 110])
        lines = [(i * 4.0, i * 4.0 + 3, f"第{i}句") for i in range(30)]
        plan = arrange_lyric_pictures([*files, cover], lines, 120, rhythm=lambda: rhythm)
        shots = plan["items"]
        self.assertEqual([s["path"] for s in shots[:4]], files)
        self.assertTrue({0.0, 40.0, 60.0, 90.0, 110.0} <= {s["start_sec"] for s in shots})
        self.assertTrue(all(a["path"] != b["path"] for a, b in zip(shots, shots[1:])))
        self.assertEqual((plan["background"], plan["placed"]), (cover, 0))
        self.assertIn("照歌曲段落輪流放 4 個素材", plan["notes"][0])
        in_chorus = [s["start_sec"] for s in shots if 40 < s["start_sec"] < 60]
        self.assertTrue(in_chorus and all(s["hard_cut"] for s in shots if s["start_sec"] in in_chorus))
        self.assertTrue(all(t % 4 == 0 for t in in_chorus), "changes fall on the starts of lines")

    def test_sections_are_not_used_when_a_name_fits(self):
        files = [self.picture("星光照亮夜空.png"), self.picture("1.png"), self.picture("2.png")]
        plan = arrange_lyric_pictures(files, SONG, 10, rhythm=lambda: self.fail("not needed"))
        self.assertEqual((plan["placed"], len(plan["items"])), (1, 1))
        alone = arrange_lyric_pictures(files[1:2], SONG, 10, rhythm=lambda: self.fail("not needed"))
        self.assertEqual((alone["items"], alone["background"]), ([], files[1]))


class SpreadTests(unittest.TestCase):
    def test_any_song_is_covered_without_gaps(self):
        for duration in (4, 7.3, 36, 183.37, 420):
            for count in (2, 3, 9, 60):
                for cuts in ([], [2, 5, duration / 2, duration - 1], [duration / 3, duration * .6]):
                    rhythm = dict(section_cuts=cuts, chorus_ranges=[(duration / 3, duration * .6)], beats=[])
                    with self.subTest(duration=duration, count=count, cuts=cuts):
                        paths = [f"{i}.png" for i in range(count)]
                        track = spread(paths, duration, rhythm, [1.23, duration / 2 + .1])
                        self.assertEqual((track[0]["start_sec"], track[-1]["end_sec"]), (0, duration))
                        self.assertTrue(all(a["end_sec"] == b["start_sec"] and a["path"] != b["path"] for a, b in zip(track, track[1:])))
                        self.assertTrue(all(s["end_sec"] - s["start_sec"] >= 1.99 for s in track))

    def test_the_first_chorus_comes_back(self):
        rhythm = dict(section_cuts=[30, 50, 80, 100], chorus_ranges=[(30, 50), (80, 100)], beats=[])
        track = spread([f"{i}.png" for i in range(8)], 130, rhythm)
        a, b = ([s["path"] for s in track if lo <= s["start_sec"] < lo + 20] for lo in (30, 80))
        self.assertGreater(len(a), 1)
        self.assertEqual(a, b)


class PipelineTests(Case):
    def setUp(self):
        super().setUp()
        self.audio = self.tone("歌.wav")
        self.lyrics = self.write("歌.lrc", LRC)
        self.words = self.write("歌詞/歌.txt", "\n".join(t for _, _, t in SONG))  # Without times: starts are checked.
        self.files = [self.picture(f"歌_圖片/{t}.png", c) for (_, _, t), c in zip(SONG, ("red", "lime", "blue"))]
        self.renders = []

    def run_song(self, doubts=(), lyrics=None, separate=True, **kw):
        lines = [dict(start=s, end=e, text=t, words=[]) for s, e, t in SONG]
        result = dict(lines=lines, unmatched_indices=[], supplemented_indices=[], onset_review_indices=list(doubts))

        def render(**call):
            self.renders.append(call)
            Path(call["output_path"]).write_bytes(b"mv")
            return call["output_path"]

        self.renders.clear()
        with mock.patch("lyrics_aligner.align_lyrics", return_value=result), mock.patch("cli.render_mv_video", render):
            return cli.render_single_song_pipeline(**{**dict(
                audio_path=self.audio, visual_path="", output_mp4=str(self.dir / "out" / "歌_MV.mp4"),
                lyrics_path=lyrics or self.words, align=True, vocal_separation=separate, pictures=self.files,
                quiet=True), **kw})

    def test_unclear_start_goes_to_review_with_its_pictures(self):
        res = self.run_song(doubts=[2])
        self.assertEqual((res["status"], self.renders), ("needs_review", []))
        self.assertEqual(res["qc"]["onset_doubt_count"], 1)
        report = Path(res["qc_report_path"]).read_text(encoding="utf-8")
        self.assertIn("第 2 行 00:04.00「我們一起往前走」", report)
        self.assertIn("圖片沒動過時，批次會照修好的歌詞重新排", report)
        session = json.loads(Path(res["review_dsp_path"]).read_text(encoding="utf-8"))["session"]
        self.assertEqual(session["unmatched_lines"], [2])
        self.assertEqual([s["path"] for s in session["storyboard_items"]], self.files)
        self.assertEqual(session["media_paths"], self.files)

    def test_the_studio_opens_that_review(self):
        from PyQt6 import sip
        from PyQt6.QtWidgets import QApplication
        from studio_app import DreamerStudioWindow

        session = json.loads(Path(self.run_song(doubts=[2])["review_dsp_path"]).read_text(encoding="utf-8"))["session"]
        self.app = QApplication.instance() or QApplication([])
        win = DreamerStudioWindow(prompt_session=False)
        win.save_session_state = win.save_last_config = lambda: None

        def release():
            win.media_bin.pool.waitForDone()
            win.close()
            sip.delete(win)

        self.addCleanup(release)
        win.load_session_state(session)
        self.assertEqual([(s["start_sec"], s["path"]) for s in win.video_lane.track()], list(zip((0, 4, 6), self.files)))
        self.assertEqual(win.unmatched_lines, {2})
        self.assertTrue(set(self.files) <= set(win.media_bin.paths))

    def test_limit_can_be_loosened(self):
        res = self.run_song(doubts=[2], max_onset_doubts=1)
        self.assertEqual(res["status"], "ok")
        self.assertIn("unclear_vocal_start", " ".join(res["qc"]["warnings"]))

    def test_the_times_of_an_srt_are_not_doubted(self):
        srt = self.write("歌.srt", "".join(
            f"{i}\n00:00:0{int(s)},000 --> 00:00:0{int(e)},000\n{t}\n\n" for i, (s, e, t) in enumerate(SONG, 1)))
        self.assertEqual(self.run_song(doubts=[2], lyrics=srt)["status"], "ok")

    def test_says_when_the_check_could_not_be_made(self):
        self.assertIn("沒有檢查起唱時間", " ".join(self.run_song(separate=False)["qc"]["warnings"]))
        self.assertNotIn("沒有檢查起唱時間", " ".join(self.run_song()["qc"]["warnings"]))

    def test_main_and_short_share_the_pictures_unless_the_short_has_its_own(self):
        res = self.run_song(make_short=True)
        self.assertEqual(res["status"], "ok")
        self.assertIsNone(res["picture_report"])
        main, short = self.renders
        for call in (main, short):
            self.assertEqual([s["path"] for s in call["style_cfg"]["storyboard_items"]], self.files)
            self.assertEqual(os.path.normcase(call["visual_path"]), os.path.normcase(str(Path(self.files[0]).resolve())))
        own = self.picture("直式.png")
        self.run_song(make_short=True, preset_doc={"short_visual_path": own})
        self.assertEqual(len(self.renders[0]["style_cfg"]["storyboard_items"]), 3)
        self.assertEqual(self.renders[1]["style_cfg"]["storyboard_items"], [])

    def test_note_beside_the_video_only_while_there_is_something_to_check(self):
        stray = self.picture("歌_圖片/封面.png")
        res = self.run_song(pictures=[*self.files, stray])
        self.assertIn("封面.png", Path(res["picture_report"]).read_text(encoding="utf-8"))
        self.assertIsNone(self.run_song()["picture_report"])
        self.assertFalse(Path(res["picture_report"]).exists())

    def test_finished_songs_are_checked_again_only_with_a_stricter_limit(self):
        entry = {"qc": {"unmatched_count": 0, "onset_doubt_count": 1}}
        self.assertTrue(qc_still_satisfied(entry, enable_qc=True, max_unmatched=2, max_onset_doubts=1))
        self.assertFalse(qc_still_satisfied(entry, enable_qc=True, max_unmatched=2))
        self.assertTrue(qc_still_satisfied({"qc": {"unmatched_count": 0}}, enable_qc=True, max_unmatched=2))

    def test_one_red_line_stops_the_batch_but_not_a_single_render(self):
        lines = [dict(start=s, end=e, text=t, words=[]) for s, e, t in SONG]
        lines += [dict(start=8, end=9, text="最後一句", words=[])]  # One of four lines stays below the ratio limit.
        result = dict(lines=lines, unmatched_indices=[3], supplemented_indices=[], onset_review_indices=[])

        def render(**call):
            Path(call["output_path"]).write_bytes(b"mv")
            return call["output_path"]

        batch = ["batch", "--input-dir", str(self.dir), "--output-dir", str(self.dir / "out"), "--align", "--json"]
        os.replace(self.words, self.dir / "歌.txt")
        os.remove(self.lyrics)
        single = ["render", "--audio", self.audio, "--lyrics", str(self.dir / "歌.txt"), "--out", str(self.dir / "one.mp4"), "--align", "--json"]
        with mock.patch("lyrics_aligner.align_lyrics", return_value=result), mock.patch("cli.render_mv_video", render), \
                redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main([*batch, "--max-unmatched", "1"]), 0)
            self.assertNotEqual(cli.main(batch), 0)  # The song finished under the looser limit is checked again.
            self.assertEqual(cli.main(single), 0)
        self.assertTrue((self.dir / "out" / "needs_review" / "歌_待審.dsp.json").is_file())

    def test_real_batch_shows_the_picture_of_each_line(self):
        from core.video_reader import open_video

        out = self.dir / "out"
        songs = self.dir / "songs" / "這首歌"
        songs.mkdir(parents=True)
        for path in (self.audio, self.lyrics, *self.files):
            os.replace(path, songs / os.path.basename(path))
        with redirect_stdout(io.StringIO()):
            code = cli.main(["batch", "--input-dir", str(self.dir / "songs"), "--output-dir", str(out), "--fast", "--fps", "10",
                             "--cpu", "--no-parallel", "--no-loudnorm", "--no-subtitles", "--json"])
        self.assertEqual(code, 0)
        with open_video(str(out / "歌_MV.mp4"), audio=False) as clip:
            for second, channel in ((1, 0), (3, 0), (5.5, 1), (7.5, 2), (9.5, 2)):
                frame = clip.get_frame(second)
                corner = frame[: frame.shape[0] // 4, : frame.shape[1] // 4].reshape(-1, 3).mean(axis=0)
                self.assertEqual(int(corner.argmax()), channel, f"{second}s {corner}")


class QcTests(unittest.TestCase):
    def test_no_doubt_no_word_about_it(self):
        with tempfile.NamedTemporaryFile(suffix=".wav") as audio:
            res = evaluate_headless_qc(audio_path=audio.name, visual_path="", audio_duration=10, raw_lyrics=LRC,
                                       subtitles=SONG, unmatched_indices=[], style_cfg={})
        self.assertTrue(res["passed"])
        self.assertEqual(res["onset_doubt_count"], 0)


if __name__ == "__main__":
    unittest.main()
