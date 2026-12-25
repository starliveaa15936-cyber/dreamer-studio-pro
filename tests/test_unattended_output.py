"""Unattended exports keep finished files, reject broken ones and never lose a song."""

import io
import json
import os
import tempfile
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PyQt6.QtWidgets import QMessageBox

import cli
import lyrics_aligner
from core.automation_pipeline import PresetError, can_skip_cached_job, clip_mark, discover_compilation_clips
from core.render_engine import render_mv_video, verify_rendered_mp4
from core.safe_output import RenderVerifyError, safe_output, writes_safely
from tests.test_output_integrity import ffmpeg, make_mv, tone

ASS = "[Script Info]\nScriptType: v4.00+\n"


def clip(path, picture="testsrc=s=320x180:r=30", sound="sine=f=440:r=48000", seconds=6):
    ffmpeg("-f", "lavfi", "-i", picture, "-f", "lavfi", "-i", sound, "-t", seconds,
           "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", path)
    return str(path)


class TempDirTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)


class SafeOutputTests(TempDirTest):
    def names(self):
        return sorted(p.name for p in self.dir.iterdir())

    def test_failure_and_cancel_keep_the_old_file(self):
        target = self.dir / "歌_MV.mp4"
        target.write_bytes(b"old")
        for error in (RuntimeError, InterruptedError):
            with self.assertRaises(error), safe_output(str(target)) as out:
                Path(out.path).write_bytes(b"half")
                raise error("stop")
            self.assertEqual(target.read_bytes(), b"old")
            self.assertEqual(self.names(), ["歌_MV.mp4"])

    def test_rejected_render_is_kept_apart_and_out_of_compilations(self):
        target = self.dir / "歌_MV.mp4"
        target.write_bytes(b"old")
        with self.assertRaisesRegex(RenderVerifyError, "未通過驗片"), safe_output(str(target)) as out:
            Path(out.path).write_bytes(b"black")
            raise RenderVerifyError("畫面幾乎全黑")
        self.assertEqual(target.read_bytes(), b"old")
        self.assertEqual((self.dir / "歌_MV_未通過驗片.mp4").read_bytes(), b"black")
        target.unlink()
        self.assertEqual(discover_compilation_clips(str(self.dir)), [])

    def test_locked_target_returns_the_name_really_used(self):
        target = str(self.dir / "a.mp4")
        Path(target).write_bytes(b"old")
        replace = os.replace

        def locked(src, dst):
            if dst == target:
                raise PermissionError("in use")
            replace(src, dst)

        @writes_safely
        def render(output_path):
            Path(output_path).write_bytes(b"new")

        with mock.patch("core.safe_output.os.replace", locked), mock.patch("core.safe_output.time.sleep"):
            final = render(target)
        self.assertNotEqual(final, target)
        self.assertEqual(Path(final).read_bytes(), b"new")
        self.assertEqual(Path(target).read_bytes(), b"old")

    def test_real_renderers_keep_the_old_file_when_cancelled(self):
        image, audio = self.dir / "bg.png", tone(self.dir / "a.wav", 44100)
        Image.new("RGB", (320, 180), (200, 80, 40)).save(image)
        target = self.dir / "out.mp4"
        target.write_bytes(b"old")
        before = self.names()
        cancel = threading.Event()
        cancel.set()
        cfg = cli.build_default_style_cfg(quality_mode="fast", enable_gpu=False)
        with self.assertRaises(InterruptedError):
            render_mv_video(audio, str(image), "", "t", str(target), [], cfg, cancel_event=cancel, enable_parallel=False)
        with self.assertRaises(InterruptedError):
            lyrics_aligner.fast_burn_subtitles_ffmpeg(
                audio, str(image), str(target), ASS, 320, 180, use_gpu=False, cancel_event=cancel)
        self.assertEqual(target.read_bytes(), b"old")
        self.assertEqual(self.names(), before)


class VerifyTests(TempDirTest):
    def rejects(self, path, reason, **kwargs):
        with self.assertRaisesRegex(RenderVerifyError, reason):
            verify_rendered_mp4(path, **{"expected_duration": 6, **kwargs})

    def test_normal_file_passes_and_wrong_length_fails(self):
        path = clip(self.dir / "ok.mp4")
        verify_rendered_mp4(path, 6)
        self.rejects(path, "預期 200", expected_duration=200)

    def test_black_picture_fails_unless_the_background_is_dark(self):
        path = clip(self.dir / "black.mp4", "color=black:s=320x180:r=30")
        bright, dark = self.dir / "bright.png", self.dir / "dark.png"
        Image.new("RGB", (64, 36), (200, 80, 40)).save(bright)
        Image.new("RGB", (64, 36)).save(dark)
        self.rejects(path, "全黑")
        self.rejects(path, "全黑", visual_path=str(bright))
        verify_rendered_mp4(path, 6, visual_path=str(dark))
        verify_rendered_mp4(path, 6, visual_path="")

    def test_long_black_video_is_found_from_keyframes(self):
        self.rejects(clip(self.dir / "long.mp4", "color=black:s=320x180:r=5", seconds=90), "全黑", expected_duration=90)

    def test_dark_scene_with_a_bright_line_is_not_black(self):
        verify_rendered_mp4(clip(self.dir / "line.mp4", "color=black:s=320x180:r=30,drawbox=y=80:h=12:color=white:t=fill"), 6)

    def test_silence_fails_unless_the_song_is_silent(self):
        path = clip(self.dir / "silent.mp4", sound="anullsrc=r=48000")
        quiet = self.dir / "quiet.wav"
        ffmpeg("-f", "lavfi", "-i", "anullsrc=r=44100", "-t", 6, quiet)
        self.rejects(path, "沒有聲音", audio_path=tone(self.dir / "a.wav", 44100, 6))
        verify_rendered_mp4(path, 6, audio_path=str(quiet))

    def test_sound_that_stops_early_fails(self):
        path = self.dir / "short.mp4"
        ffmpeg("-f", "lavfi", "-i", "testsrc=s=320x180:r=30:d=12", "-f", "lavfi", "-i", "sine=f=440:d=4",
               "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", path)
        self.rejects(str(path), "聲音只有", expected_duration=12)

    def test_intro_and_outro_count_towards_the_length(self):
        image, audio = self.dir / "bg.png", tone(self.dir / "a.wav", 44100, 3)
        Image.new("RGB", (320, 180), (200, 80, 40)).save(image)
        cfg = cli.build_default_style_cfg(fps=15, quality_mode="fast", enable_gpu=False)
        cfg["intro_video_path"] = make_mv(self.dir / "intro.mp4", 48000, seconds=4)
        out = render_mv_video(audio, str(image), "", "t", str(self.dir / "out.mp4"), [], cfg, enable_parallel=False)
        self.assertAlmostEqual(verify_rendered_mp4(out, 7)["duration"], 7, delta=.3)


class BatchTests(TempDirTest):
    def setUp(self):
        super().setUp()
        self.songs, self.out = self.dir / "songs", self.dir / "out"
        self.songs.mkdir()
        self.calls = []
        self.subtitles = 1
        self.unmatched = 0

    def song(self, name, lyrics=True):
        (self.songs / name).write_bytes(name.encode())
        if lyrics:
            (self.songs / name).with_suffix(".lrc").write_text("[00:01.00]詞", encoding="utf-8")

    def fake_render(self, **kw):
        self.calls.append(kw)
        main = Path(kw["output_mp4"])
        main.write_bytes(b"mv")
        srt = main.with_suffix(".srt")
        if kw["make_srt"] and self.subtitles:
            srt.write_text("x", encoding="utf-8")
        return {"status": "ok", "title": kw["song_title"], "main_mp4": str(main),
                "srt": str(srt) if srt.exists() else None, "subtitle_count": self.subtitles,
                "qc": {"unmatched_count": self.unmatched} if kw["enable_qc"] else None}

    def batch(self, *flags):
        self.calls.clear()
        with mock.patch("cli.render_single_song_pipeline", self.fake_render), \
                mock.patch("cli.is_demucs_installed", return_value=True), \
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as err:
            code = cli.main(["batch", "--input-dir", str(self.songs), "--output-dir", str(self.out), "--json", *flags])
        self.errors = err.getvalue()
        return code, len(self.calls)

    def ledger(self):
        return json.loads((self.out / "batch_manifest.json").read_text(encoding="utf-8"))

    def test_same_name_songs_both_get_a_file_and_resume(self):
        for name in ("歌.mp3", "歌.wav", "別首.mp3"):
            self.song(name)
        self.assertEqual(self.batch(), (0, 3))
        self.assertEqual({p.name for p in self.out.glob("*.mp4")}, {"歌_MV.mp4", "歌 (wav)_MV.mp4", "別首_MV.mp4"})
        self.assertEqual([c["song_title"] for c in self.calls].count("歌"), 2)
        self.assertEqual(len({c["review_name"] for c in self.calls}), 3)
        self.assertEqual(self.batch(), (0, 0))

    def test_missing_srt_is_made_but_instrumentals_do_not_loop(self):
        self.song("歌.mp3")
        self.assertEqual(self.batch("--align"), (0, 1))
        self.assertEqual(self.batch("--align", "--srt"), (0, 1))
        self.assertEqual(self.batch("--align", "--srt"), (0, 0))
        next(self.out.glob("*.srt")).unlink()
        self.assertEqual(self.batch("--align", "--srt"), (0, 1))
        self.subtitles = 0
        next(self.out.glob("*.srt")).unlink()
        self.assertEqual(self.batch("--align", "--srt"), (0, 1))
        self.assertEqual(self.batch("--align", "--srt"), (0, 0))

    def test_old_ledger_entries_without_a_subtitle_count(self):
        main = self.dir / "a.mp4"
        main.write_bytes(b"x")
        old = {"status": "ok", "fingerprint": "f", "main_mp4": str(main), "main_mark": clip_mark(str(main)), "srt": None}

        def skip(entry, lyrics):
            return can_skip_cached_job(entry, expected_fingerprint="f", require_srt=True, has_lyrics=lyrics)

        self.assertFalse(skip(old, True))
        self.assertTrue(skip(old, False))
        self.assertFalse(skip({**old, "aligned_lrc": "a.lrc"}, False))

    def test_stricter_qc_is_rechecked_and_looser_is_not(self):
        self.song("歌.mp3")
        self.unmatched = 1
        self.batch("--max-unmatched", "2")
        self.assertEqual(self.batch("--max-unmatched", "5")[1], 0)
        self.assertEqual(self.batch()[1], 1)  # By default the batch lets no red line through.
        self.unmatched = 0
        self.batch("--skip-qc", "--force")
        self.assertEqual(self.batch("--skip-qc")[1], 0)
        self.assertEqual(self.batch()[1], 1)

    def test_preset_short_settings_change_the_fingerprint(self):
        self.song("歌.mp3")
        preset = self.dir / "p.json"
        for visual, renders in (("a.png", 1), ("b.png", 1), ("b.png", 0)):
            preset.write_text(json.dumps({"wave_style": "symmetric_neon", "short_visual_path": visual}), encoding="utf-8")
            with mock.patch("cli.can_skip_cached_job", lambda entry, *, expected_fingerprint, **kw:
                            bool(entry) and entry["fingerprint"] == expected_fingerprint):
                self.assertEqual(self.batch("--short", "--preset", str(preset))[1], renders)

    def test_alignment_defaults_match_the_studio(self):
        self.song("歌.mp3")
        self.batch("--align")
        call = self.calls[0]
        self.assertEqual((call["language"], call["whisper_model"], call["vocal_separation"]), ("zh", "large-v3", True))
        self.assertEqual(self.batch("--align", "--language", "ja")[1], 1)
        self.batch("--align", "--no-vocal-sep", "--whisper-model", "small", "--language", "en")
        call = self.calls[0]
        self.assertEqual((call["language"], call["whisper_model"], call["vocal_separation"]), ("en", "small", False))

        preset = self.dir / "p.json"
        preset.write_text(json.dumps({"wave_style": "symmetric_neon", "align_lang": "ko (韓文)",
                                      "align_model": "medium (高精度)", "align_vocal_sep": False}), encoding="utf-8")
        self.batch("--align", "--preset", str(preset))
        call = self.calls[0]
        self.assertEqual((call["language"], call["whisper_model"], call["vocal_separation"]), ("ko", "medium", False))

    def test_missing_demucs_does_not_fail_every_song(self):
        args = cli.build_arg_parser().parse_args(["render", "--audio", "a", "--out", "b", "--align"])
        with mock.patch("cli.is_demucs_installed", return_value=False), redirect_stderr(io.StringIO()) as err:
            self.assertFalse(cli._align_options(args, None)["vocal_separation"])
            self.assertIn("Demucs", err.getvalue())
            args.vocal_sep = True
            self.assertTrue(cli._align_options(args, None)["vocal_separation"])

    def test_songs_finished_by_the_previous_version_are_not_rendered_again(self):
        self.song("歌.mp3")
        flags = ("--align", "--srt")
        self.batch(*flags)
        ledger = self.ledger()
        cfg, _ = cli._build_cli_style_cfg(cli.build_arg_parser().parse_args(
            ["batch", "--input-dir", "x", "--output-dir", "y"]))
        # The signature exactly as commit de60ee6 wrote it.
        old = {"align": True, "detect_missing": False, "vocal_sep": False, "whisper_model": "large-v3-turbo",
               "translate_model": "", "translate_lang": "繁體中文（台灣慣用語）", "bilingual": True,
               "auto_theme": False, "short": False, "shorts_count": 1,
               "style": {k: v for k, v in cfg.items() if k != "aligned_lines_cache"}}
        ledger["items"]["歌"]["fingerprint"] = cli.compute_job_fingerprint(
            audio_path=str((self.songs / "歌.mp3").resolve()), lyrics_path=str((self.songs / "歌.lrc").resolve()),
            visual_path="", options_signature=old)
        del ledger["items"]["歌"]["clip_marks"]
        (self.out / "batch_manifest.json").write_text(json.dumps(ledger, ensure_ascii=False), encoding="utf-8")
        self.assertEqual(self.batch(*flags), (0, 0))
        self.assertEqual(self.batch(*flags, "--language", "ja"), (0, 1))

    def test_bad_preset_stops_before_any_song(self):
        self.song("歌.mp3")
        wrong, broken = self.dir / "wrong.json", self.dir / "broken.json"
        wrong.write_text('{"items": {}}', encoding="utf-8")
        broken.write_text("{", encoding="utf-8")
        for path in (self.dir / "none.json", wrong, broken):
            self.assertEqual(self.batch("--preset", str(path)), (2, 0))
            self.assertIn(path.name, self.errors)
        self.assertFalse(self.out.exists())
        with self.assertRaises(PresetError):
            cli.build_default_style_cfg(preset_path=str(wrong))


class StudioTests(unittest.TestCase):
    def setUp(self):
        from PyQt6 import sip
        from PyQt6.QtWidgets import QApplication
        from studio_app import DreamerStudioWindow
        self.app = QApplication.instance() or QApplication([])
        self.win = DreamerStudioWindow()

        def release():
            self.win.is_rendering = self.win.is_aligning = False
            self.win.close()
            sip.delete(self.win)
        self.addCleanup(release)

    def test_close_asks_only_while_working(self):
        from PyQt6.QtGui import QCloseEvent
        win, button = self.win, QMessageBox.StandardButton
        with mock.patch("studio_app.QMessageBox.question", return_value=button.No) as ask:
            self.assertTrue(win._confirm_close())
            ask.assert_not_called()
            win.is_rendering = True
            event = QCloseEvent()
            win.closeEvent(event)
            self.assertFalse(event.isAccepted())
            self.assertFalse(win.cancel_render_event.is_set())
            ask.return_value = button.Yes
            self.assertTrue(win._confirm_close())
            self.assertTrue(win._confirm_close())
            self.assertEqual(ask.call_count, 2)

    def test_saved_style_is_accepted_and_carries_alignment(self):
        from core.config import normalize_config_for_save
        with tempfile.TemporaryDirectory() as td:
            path = Path(td, "style.json")
            path.write_text(json.dumps(normalize_config_for_save(self.win._collect_settings_dict())), encoding="utf-8")
            args = cli.build_arg_parser().parse_args(
                ["render", "--audio", "a", "--out", "b", "--align", "--preset", f'"{path}"'])
            with mock.patch("cli.is_demucs_installed", return_value=True):
                options = cli._align_options(args, cli._build_cli_style_cfg(args)[1])
                defaults = cli._align_options(cli.build_arg_parser().parse_args(
                    ["render", "--audio", "a", "--out", "b", "--align"]), None)
            self.assertEqual(options["language"], lyrics_lang(self.win))
            self.assertEqual(defaults, factory_alignment(self.win))


def lyrics_lang(win):
    return cli.label_to_key("align_lang", win.cb_align_lang.currentText(), "zh")


def factory_alignment(win):
    saved = win._default_settings
    return {"whisper_model": saved["align_model"], "language": saved["align_lang"],
            "vocal_separation": saved["align_vocal_sep"]}


if __name__ == "__main__":
    unittest.main()
