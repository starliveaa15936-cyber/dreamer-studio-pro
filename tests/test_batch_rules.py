"""What the unattended batch lets through, holds back and tells about."""

import io
import json
import os
import shutil
import subprocess
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

import cli
import lyrics_aligner as la
from core.automation_pipeline import arrange_lyric_pictures, discover_compilation_clips, qc_still_satisfied
from core.projects import ProjectLibrary
from tests.test_batch_pictures import LRC, SONG, Case

TEXT = "\n".join(t for _, _, t in SONG)


def heard(shift=0.0, **kw):
    """What the aligner returns when it hears each line `shift` seconds late."""
    lines = [dict(start=s + shift, end=e + shift - .5, text=t, words=[dict(word=t, start=s + shift, end=e + shift - .5)])
             for s, e, t in SONG]
    return {**dict(lines=lines, unmatched_indices=[], supplemented_indices=[], onset_review_indices=[]), **kw}


class BatchCase(Case):
    def batch(self, result, *flags, demucs=True, fail=False):
        self.renders, self.asked = [], []

        def render(**call):
            if fail:
                raise RuntimeError("disk full")
            self.renders.append(call)
            Path(call["output_path"]).write_bytes(os.urandom(64))
            return call["output_path"]

        def align(**call):
            self.asked.append(call)
            return result

        with mock.patch("lyrics_aligner.align_lyrics", align), mock.patch("cli.render_mv_video", render), \
                mock.patch("cli.is_demucs_installed", return_value=demucs), \
                redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
            code = cli.main(["batch", "--input-dir", str(self.dir / "in"), "--output-dir", str(self.dir / "out"), "--align", *flags])
        self.said, self.errors = out.getvalue(), err.getvalue()
        return code

    def entry(self, name="歌"):
        return json.loads((self.dir / "out/batch_manifest.json").read_text(encoding="utf-8"))["items"][name]

    def reviews(self):
        folder = self.dir / "out/needs_review"
        return sorted(os.listdir(folder)) if folder.is_dir() else []


class LyricsTests(BatchCase):
    def test_lyrics_that_only_an_ai_wrote_wait_for_review(self):
        self.tone("in/歌.wav")
        result = heard(supplemented_indices=[1, 2, 3])
        self.assertEqual(self.batch(result), 1)
        self.assertEqual((self.renders, self.entry()["status"]), ([], "needs_review"))
        self.assertIn("ai_written_lyrics", self.said)
        self.assertEqual(self.batch(result, "--allow-ai-lyrics"), 0)
        self.assertEqual(len(self.renders), 1)
        self.batch(result)  # Finished under the looser rule: checked again.
        self.assertEqual(self.entry()["status"], "needs_review")

    def test_a_single_render_still_takes_them_with_a_warning(self):
        audio = self.tone("歌.wav")
        with mock.patch("lyrics_aligner.align_lyrics", return_value=heard(supplemented_indices=[1])), \
                mock.patch("cli.render_mv_video", lambda **kw: kw["output_path"]):
            res = cli.render_single_song_pipeline(audio_path=audio, visual_path="", output_mp4=str(self.dir / "a.mp4"),
                                                  align=True, quiet=True)
        self.assertEqual(res["status"], "ok")
        self.assertIn("ai_written_lyrics", " ".join(res["qc"]["warnings"]))

    def test_old_ledgers_without_the_count(self):
        def fine(entry, has_lyrics):
            return qc_still_satisfied({"qc": {}, **entry}, enable_qc=True, max_unmatched=0, allow_ai_lyrics=False, has_lyrics=has_lyrics)

        self.assertFalse(fine({"subtitle_count": 4}, False))
        self.assertFalse(fine({"aligned_lrc": "a.lrc"}, False))
        self.assertTrue(fine({"subtitle_count": 0}, False))
        self.assertTrue(fine({"subtitle_count": 4}, True))

    def test_instrumental_is_made_and_named(self):
        self.tone("in/歌/歌.wav")
        self.picture("in/歌/封面.png")
        self.assertEqual(self.batch(heard(lines=[])), 0)
        self.assertEqual(os.path.basename(self.renders[0]["visual_path"]), "封面.png")
        self.assertRegex(self.said, "純音樂出片：歌")

    def test_lyrics_that_were_not_found_are_not_an_instrumental(self):
        self.tone("in/歌.wav")
        self.write("in/歌.txt", TEXT)
        self.assertEqual(self.batch(heard(lines=[])), 1)
        self.assertEqual(self.renders, [])

    def test_says_when_starts_were_not_checked(self):
        self.tone("in/歌.wav")
        self.write("in/歌.txt", TEXT)
        self.assertEqual(self.batch(heard(), demucs=False), 0)
        self.assertRegex(self.said, "沒有檢查起唱時間.*歌")
        self.assertEqual(self.batch(heard(), "--force"), 0)
        self.assertNotIn("沒有檢查起唱時間", self.said)


class LrcTests(BatchCase):
    def setUp(self):
        super().setUp()
        self.tone("in/歌.wav")

    def test_times_of_an_lrc_are_kept_and_lines_end_with_the_voice(self):
        self.write("in/歌.lrc", LRC)
        self.assertEqual(self.batch(heard(.3, onset_review_indices=[1])), 0)
        self.assertEqual([(s, round(e, 2), t) for s, e, t in self.renders[0]["full_subtitles"]],
                         [(2.0, 3.8, SONG[0][2]), (4.0, 5.8, SONG[1][2]), (6.0, 7.8, SONG[2][2])])

    def test_an_lrc_of_another_version_is_held_back(self):
        self.write("in/歌.lrc", LRC)
        self.assertEqual(self.batch(heard(.8)), 1)
        self.assertIn("lrc_times_off", self.said)
        (self.dir / "in/歌.lrc").rename(self.dir / "in/歌.txt")  # What the message advises.
        self.assertEqual(self.batch(heard(.8)), 0)
        self.assertEqual(self.renders[0]["full_subtitles"][0][0], 2.8)

    def test_one_line_far_from_the_voice_is_red(self):
        self.write("in/歌.lrc", LRC)
        result = heard()
        result["lines"][1].update(start=5.8, end=5.95)
        self.assertEqual(self.batch(result), 1)
        self.assertIn("行號：[2]", self.said)

    def test_incomplete_times_are_aligned_as_before(self):
        self.write("in/歌.lrc", f"[00:02.00]{SONG[0][2]}\n{SONG[1][2]}\n{SONG[2][2]}")
        self.assertEqual(self.batch(heard(.3)), 0)
        self.assertEqual(self.renders[0]["full_subtitles"][0][0], 2.3)

    def test_which_files_count_as_timed(self):
        self.assertEqual([r[0] for r in la.timed_lrc_lines("[ti:歌]\n[00:01.00][00:05.00]副歌\n[Chorus]\n[00:03.00]主歌\n[00:07.00]")],
                         [1, 3, 5])
        self.assertEqual(la.timed_lrc_lines("[00:00.00]一\n[00:00.00]二"), [])
        self.assertEqual(la.timed_lrc_lines("只有歌詞"), [])


class FolderTests(BatchCase):
    def test_formats_of_one_song_are_one_song(self):
        for name in ("in/甲/星空.mp3", "in/甲/星空.wav"):
            self.write(name)
        job, = cli.discover_batch_songs(str(self.dir / "in"))
        self.assertEqual((job["title"], Path(job["audio"]).suffix), ("星空", ".wav"))

    def test_skipped_folder_is_in_the_result(self):
        self.tone("in/好歌.wav")
        self.write("in/好歌.txt", TEXT)
        self.tone("in/專輯/一.wav")
        self.tone("in/專輯/二.wav")
        self.assertEqual(self.batch(heard()), 1)
        self.assertRegex(self.said, "沒有製作的資料夾.*專輯")
        self.batch(heard(), "--json")
        self.assertEqual(json.loads(self.said)["skipped_folders"], ["專輯"])

    def test_folder_names_a_song_whose_file_does_not(self):
        for name in ("星空/audio.wav", "海邊/audio.wav", "雨/Track 03.mp3", "甲/主唱版.wav", "乙/主唱版.wav", "丙/1989年.wav"):
            self.write("in/" + name)
        self.picture("in/星空/星空.png")
        self.picture("in/星空/一句.png")
        jobs = {j["title"]: j for j in cli.discover_batch_songs(str(self.dir / "in"))}
        self.assertEqual(set(jobs), {"星空", "海邊", "雨", "甲", "乙", "1989年"})
        self.assertEqual(os.path.basename(jobs["星空"]["visual"]), "星空.png")
        self.assertEqual(self.names(jobs["星空"]["pictures"]), ["一句.png"])


class BackgroundTests(BatchCase):
    def test_the_only_picture_becomes_the_background(self):
        self.tone("in/甲/歌.wav")
        self.write("in/甲/歌.txt", TEXT)
        cover = self.picture("in/甲/封面.png")
        self.assertEqual(self.batch(heard()), 0)
        self.assertEqual(os.path.basename(self.renders[0]["visual_path"]), os.path.basename(cover))
        self.assertIsNone(self.entry()["picture_report"])

    def test_cover_is_preferred_and_a_given_background_stays(self):
        files = [self.picture("1.png"), self.picture("Cover.png"), self.picture("2.png")]
        plan = arrange_lyric_pictures(files, SONG, 10)
        self.assertEqual(plan["background"], files[1])
        self.assertIn("Cover.png", plan["notes"][0])
        given = self.picture("bg.png")
        self.assertEqual(arrange_lyric_pictures(files, SONG, 10, given)["background"], given)
        broken = self.write("封面.png", "no picture")
        self.assertEqual(arrange_lyric_pictures([broken], SONG, 10)["background"], "")

    def test_title_picture_is_also_the_line_with_that_name(self):
        title, other = self.picture("雨停在窗邊.png"), self.picture("星光照亮夜空.png")
        items = arrange_lyric_pictures([other], SONG, 10, title, "雨停在窗邊")["items"]
        self.assertEqual([(s["start_sec"], s["path"]) for s in items], [(0, title), (2, other), (6, title)])
        self.assertEqual(len(arrange_lyric_pictures([other], SONG, 10, title, "雨停")["items"]), 2)
        first = arrange_lyric_pictures([title], SONG, 10, other, "星光照亮夜空")["items"]
        self.assertEqual([(s["start_sec"], s["path"]) for s in first], [(0, other), (6, title)])


class HeldBackTests(BatchCase):
    def setUp(self):
        super().setUp()
        self.tone("in/歌.wav")
        self.write("in/歌.txt", TEXT)

    def again(self, text=TEXT + "\n"):
        self.write("in/歌.txt", text)

    def test_old_video_stays_out_of_a_compilation_until_it_is_replaced(self):
        self.batch(heard())
        video = self.dir / "out/歌_MV.mp4"
        self.assertEqual(discover_compilation_clips(str(self.dir / "out")), [str(video.resolve())])
        self.again()
        self.batch(heard(unmatched_indices=[2]))
        self.assertTrue(video.is_file())
        self.assertEqual(discover_compilation_clips(str(self.dir / "out")), [])
        self.batch(heard(), "--force", fail=True)
        self.assertEqual(discover_compilation_clips(str(self.dir / "out")), [])
        video.write_bytes(b"made in the studio")
        self.batch(heard(unmatched_indices=[2]))
        self.assertEqual(discover_compilation_clips(str(self.dir / "out")), [str(video.resolve())])

    def test_review_files_go_when_the_song_passes(self):
        self.batch(heard(unmatched_indices=[2]), "--register-review")
        self.assertEqual(self.reviews(), ["歌_qc_report.txt", "歌_待審.dsp.json"])
        library = ProjectLibrary()
        project = json.loads((self.dir / "out/needs_review/歌_待審.dsp.json").read_text(encoding="utf-8"))["id"]
        self.addCleanup(library.delete_project, project)
        self.assertIsNotNone(library.load_project(project))
        self.again()
        self.batch(heard(), fail=True)  # An error in between does not lose track of them.
        self.assertEqual(len(self.reviews()), 2)
        self.assertEqual(self.batch(heard()), 0)
        self.assertEqual(self.reviews(), [])
        self.assertIsNone(library.load_project(project))

    def test_a_review_that_someone_edited_is_kept(self):
        self.batch(heard(unmatched_indices=[2]))
        path = self.dir / "out/needs_review/歌_待審.dsp.json"
        doc = json.loads(path.read_text(encoding="utf-8"))
        doc["session"]["lyrics_text"] = "改過"
        path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        self.again()
        self.assertEqual(self.batch(heard()), 0)
        self.assertEqual(len(self.reviews()), 2)


class RedirectedOutputTests(Case):
    """Python writes redirected text as Big5 on a Chinese Windows, which has no emoji. The error mode is its default there."""

    def run_batch(self, encoding, *flags):
        self.tone("in/🎵歌.wav")
        (self.dir / "in/🎵歌.lrc").write_text(LRC, encoding="utf-8")
        raw = io.BytesIO()
        with mock.patch("cli.render_mv_video", self.render), redirect_stderr(io.StringIO()), \
                redirect_stdout(io.TextIOWrapper(raw, encoding=encoding, errors="surrogateescape")) as out:
            code = cli.main(["batch", "--input-dir", str(self.dir / "in"), "--output-dir", str(self.dir / "out"), *flags])
            out.flush()
            return code, raw.getvalue()

    @staticmethod
    def render(**call):
        Path(call["output_path"]).write_bytes(os.urandom(64))
        return call["output_path"]

    def test_json_keeps_every_character(self):
        code, raw = self.run_batch("cp950", "--json")
        self.assertEqual(code, 0)
        self.assertTrue(raw.isascii())  # Reads the same whatever encoding the reader assumes.
        self.assertEqual(json.loads(raw)["results"][0]["title"], "🎵歌")

    def test_json_stays_readable_in_utf8(self):
        code, raw = self.run_batch("utf-8", "--json")
        self.assertEqual(code, 0)
        self.assertIn("🎵歌", raw.decode("utf-8"))
        self.assertEqual(json.loads(raw)["results"][0]["title"], "🎵歌")

    def test_plain_messages_do_not_stop_the_batch(self):
        code, raw = self.run_batch("cp950")
        self.assertEqual(code, 0)
        self.assertIn("? 批次產線結束：完成 1/1", raw.decode("cp950"))

    def test_the_other_commands_too(self):
        found = {"title": "🎵歌", "status": "ok", "main_mp4": "a.mp4", "track_count": 1, "output_path": "a.mp4"}
        (self.dir / "a.txt").write_text("歌詞", encoding="utf-8")
        text, song = str(self.dir / "a.txt"), self.tone("a.wav")
        for args in (["render", "--audio", song, "--out", str(self.dir / "a.mp4")],
                     ["compile", "--inputs", "a.mp4", "--out", str(self.dir / "b.mp4")],
                     ["translate", "--input", text, "--output", str(self.dir / "🎵.txt"), "--model", "m"]):
            with self.subTest(args[0]), mock.patch("cli.render_single_song_pipeline", return_value=found), \
                    mock.patch("cli.compile_mv_collection", return_value=found), \
                    mock.patch("cli.translate_lyrics_text", return_value=("詞", 1)):
                raw = io.BytesIO()
                with redirect_stdout(io.TextIOWrapper(raw, encoding="cp950", errors="surrogateescape")) as out:
                    self.assertEqual(cli.main([*args, "--json"]), 0)
                    out.flush()
                    self.assertIn("🎵", json.dumps(json.loads(raw.getvalue()), ensure_ascii=False))


class LauncherTests(Case):
    @unittest.skipUnless(os.name == "nt", "batch file")
    def test_chinese_text_is_read_right_in_a_fresh_console(self):
        name = "自動批次出片_DreamerStudio.bat"
        copy = self.dir / name
        shutil.copy(Path(cli.__file__).with_name(name), copy)  # Without cli.py beside it, nothing is made.
        hidden = subprocess.STARTUPINFO(dwFlags=subprocess.STARTF_USESHOWWINDOW, wShowWindow=0)
        done = subprocess.run(["cmd", "/c", str(copy)], input=f"{self.dir}\r\n\r\n\r\n\r\nN\r\nY\r\n\r\n".encode(), timeout=60,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              creationflags=subprocess.CREATE_NEW_CONSOLE, startupinfo=hidden)
        text = done.stdout.decode("utf-8", "replace")
        self.assertIn("needs_review 等你確認", text)
        self.assertNotIn("\ufffd", text)
        self.assertNotIn("not recognized", text)
        self.assertNotIn("不是內部", text)
        self.assertEqual(done.returncode, 2)


if __name__ == "__main__":
    unittest.main()
