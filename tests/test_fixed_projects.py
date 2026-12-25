"""A song the batch held back, repaired and saved in the studio, is made from that project on the next run."""

import json
import os
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from PIL import Image

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import cli
from core.automation_pipeline import short_style_cfg_from_preset_dict, studio_settings, style_cfg_from_preset_dict
from core.projects import ProjectLibrary, export_project_bundle_zip
from tests.test_batch_pictures import SONG
from tests.test_batch_rules import TEXT, BatchCase, heard


class FixedCase(BatchCase):
    def setUp(self):
        super().setUp()
        self.library = ProjectLibrary(str(self.dir / "library"))
        for name in ("core.automation_pipeline.ProjectLibrary", "core.review_projects.ProjectLibrary"):
            patch = mock.patch(name, lambda: self.library)
            patch.start()
            self.addCleanup(patch.stop)
        self.audio = self.tone("in/歌.wav", 20)
        self.write("in/歌.txt", TEXT)

    def held(self, *flags, result=None):
        self.assertEqual(self.batch(result or heard(unmatched_indices=[2]), "--register-review", *flags), 1)
        self.assertEqual(self.entry()["status"], "needs_review")

    def again(self, *flags, code=0):
        """Run once more; the aligner would still hold the song back."""
        self.assertEqual(self.batch(heard(unmatched_indices=[2]), "--register-review", *flags), code, self.said + self.errors)

    def studio(self):
        from PyQt6 import sip
        from PyQt6.QtWidgets import QApplication
        from studio_app import DreamerStudioWindow

        self.app = QApplication.instance() or QApplication([])
        win = DreamerStudioWindow(prompt_session=False)
        win.save_session_state = win.save_last_config = lambda *a, **k: None
        win.project_library = self.library

        def release():
            win.media_bin.pool.waitForDone()
            win.close()
            sip.delete(win)

        self.addCleanup(release)
        return win

    def dialog(self, win):
        """The real callbacks of the project library window."""
        with mock.patch("studio.project_mixin.ProjectManagerDialog") as made:
            win.open_project_manager_dialog()
        return made.call_args.kwargs

    def open_review(self, win):
        doc = next(self.library.load_project(p["id"]) for p in self.library.list_projects() if p["name"] == "[待審] 歌")
        self.dialog(win)["on_load_project"](doc)

    def save(self, win, name="歌"):
        return self.dialog(win)["on_save_current"](name)

    def clear_marks(self, win):
        win._apply_unmatched_marks([])
        win._apply_supplemented_marks([])

    def move_line(self, win, line, second):
        rows = win.txt_lyrics.toPlainText().splitlines()
        rows[line - 1] = cli.clock_text(second) + ", " + rows[line - 1].split(", ", 1)[1]
        win.txt_lyrics.setPlainText("\n".join(rows))


class AdoptTests(FixedCase):
    def test_repaired_song_is_made_without_aligning_again(self):
        self.held()
        win = self.studio()
        self.open_review(win)
        self.move_line(win, 2, 4.6)
        self.assertIn("還有 1 句紅字", self.save(win)["note"])
        self.again(code=1)
        self.assertEqual((self.asked, self.renders), ([], []))
        self.assertIn("還有地方沒處理完", self.said)
        self.assertEqual(self.reviews(), ["歌_qc_report.txt", "歌_待審.dsp.json"])  # Not written a second time.

        self.clear_marks(win)
        self.assertIn("直接用這份", self.save(win)["note"])
        self.again("--srt", "--yt-kit")
        self.assertEqual(self.asked, [])
        self.assertEqual([round(s, 2) for s, _, _ in self.renders[0]["full_subtitles"]], [2.0, 4.6, 6.0])
        self.assertIn("修好的專案出片：歌", self.said)
        self.assertIn("00:00:04,600", (self.dir / "out/歌_MV.srt").read_text(encoding="utf-8"))
        self.assertEqual(self.reviews(), [])  # What the batch wrote is gone, what the person saved is not.
        self.assertEqual([p["name"] for p in self.library.list_projects()], ["歌", "歌"])

    def test_finished_song_is_skipped_until_the_project_changes_even_if_it_is_deleted(self):
        self.held()
        win = self.studio()
        self.open_review(win)
        self.clear_marks(win)
        saved = self.save(win)
        self.again()
        self.again()
        self.assertEqual(self.renders, [])
        self.library.delete_project(saved["id"])
        self.again()
        self.assertEqual((self.renders, self.asked), ([], []))
        self.again("--thumb")
        self.assertEqual((self.renders, self.asked), ([], []))  # Only the thumbnail is drawn.
        self.assertTrue(os.path.isfile(self.entry()["thumbnail"]))
        self.move_line(win, 3, 6.5)
        self.save(win)
        self.again("--thumb")
        self.assertEqual(self.renders[0]["full_subtitles"][2][0], 6.5)

    def test_new_content_of_a_file_chosen_in_the_studio(self):
        self.held()
        logo = self.dir / "logo.png"
        Image.new("RGB", (60, 60), "red").save(logo)
        win = self.studio()
        self.open_review(win)
        self.clear_marks(win)
        settings = win._collect_settings_dict()
        win._collect_settings_dict = lambda: {**settings, "watermark_path": str(logo)}
        self.save(win)
        self.again()
        self.assertEqual(self.renders[0]["style_cfg"]["watermark_path"], str(logo))
        self.again()
        self.assertEqual(self.renders, [])
        Image.new("RGB", (90, 90), "blue").save(logo)
        self.again()
        self.assertEqual((len(self.renders), self.asked), (1, []))

    def test_new_lyrics_or_a_new_recording_are_aligned_again(self):
        self.held()
        win = self.studio()
        self.open_review(win)
        self.clear_marks(win)
        self.save(win)
        os.replace(self.dir / "in/歌.txt", self.dir / "in/歌.lrc")  # Another way to read the same words.
        self.batch(heard())
        self.assertEqual(len(self.asked), 1)
        os.replace(self.dir / "in/歌.lrc", self.dir / "in/歌.txt")
        self.again()
        self.assertEqual(self.asked, [])
        self.tone("in/歌.wav", 21)
        self.again(code=1)
        self.assertEqual(len(self.asked), 1)

    def test_only_what_was_changed_in_the_studio_differs_from_the_batch(self):
        flags = ("--fps", "24", "--theme", "solar_gold", "--short")
        self.held(*flags)
        win = self.studio()
        win.sw_watermark.setChecked(True)  # Left from another song.
        win.sl_dim.setValue(70)
        self.open_review(win)
        self.assertEqual((win.sw_watermark.isChecked(), win.sl_dim.value()), (False, 25))
        self.clear_marks(win)
        self.save(win)
        with mock.patch.object(cli, "find_fixed_projects", return_value={}):
            self.batch(heard(), *flags, "--force")
        plain = self.renders
        self.again(*flags, "--force")
        song_only = {"storyboard_paths", "overlay_items", "storyboard_duration", "total_duration_sec", "prelude_source"}
        for got, want in zip(self.renders, plain, strict=True):
            a, b = got["style_cfg"], want["style_cfg"]
            for key in (a.keys() | b.keys()) - song_only - {k for k in a if k.startswith("prelude")}:
                self.assertEqual(a.get(key) or None, b.get(key) or None, key)
            for key in ("visual_path", "start_sec", "end_sec", "cd_cover_path", "song_title"):
                self.assertEqual(got.get(key), want.get(key), key)

        win.sl_dim.setValue(40)
        self.save(win)
        self.again(*flags)
        self.assertEqual([r["style_cfg"]["bg_dim"] for r in self.renders], [40, 40])
        self.assertEqual({r["style_cfg"]["fps"] for r in self.renders}, {24})

    def test_ai_lyrics_wait_until_every_line_was_accepted(self):
        os.remove(self.dir / "in/歌.txt")
        self.held(result=heard(supplemented_indices=[1, 2, 3]))
        win = self.studio()
        self.open_review(win)
        win._apply_supplemented_marks([3])
        self.assertIn("1 句AI 補詞", self.save(win)["note"].replace("句 ", "句"))
        self.again(code=1)
        self.assertIn("ai_lines_unchecked", self.said)
        self.clear_marks(win)
        self.save(win)
        self.again()
        self.assertEqual(len(self.renders), 1)

    def test_can_be_turned_off(self):
        self.held()
        win = self.studio()
        self.open_review(win)
        self.clear_marks(win)
        self.save(win)
        self.again("--ignore-reviews", code=1)
        self.assertEqual(len(self.asked), 1)

    def test_an_open_review_does_not_follow_to_another_song(self):
        self.held()
        win = self.studio()
        self.open_review(win)
        self.clear_marks(win)
        win.ent_audio.setText(self.tone("別首.wav"))
        self.assertEqual(self.save(win)["note"], "")
        self.again(code=1)
        self.assertEqual(len(self.asked), 1)
        win.start_new_workspace(confirm=False)
        self.assertIsNone(win.review)

    def test_survives_closing_the_studio(self):
        self.held()
        win = self.studio()
        self.open_review(win)
        self.clear_marks(win)
        kept = json.loads(json.dumps(win._build_session_snapshot_dict()))
        later = self.studio()
        later.load_session_state(preloaded=kept)
        self.assertIn("直接用這份", self.save(later)["note"])
        self.again()
        self.assertEqual(self.asked, [])


class PictureTests(FixedCase):
    def setUp(self):
        super().setUp()
        self.files = [self.picture(f"in/歌_圖片/{t}.png", c) for (_, _, t), c in zip(SONG, ("red", "lime", "blue"))]

    def shots(self, call=0):
        return [(round(s["start_sec"], 2), os.path.basename(s["path"])) for s in self.renders[call]["style_cfg"]["storyboard_items"]]

    def test_untouched_pictures_follow_the_repaired_times(self):
        self.held("--short")
        win = self.studio()
        self.open_review(win)
        self.move_line(win, 2, 4.8)
        self.clear_marks(win)
        self.save(win)
        self.again("--short")
        names = [os.path.basename(p) for p in self.files]
        self.assertEqual(self.shots(), [(0, names[0]), (4.8, names[1]), (6, names[2])])
        self.assertEqual(self.shots(1), self.shots())

    def test_pictures_arranged_by_hand_stay(self):
        self.held()
        win = self.studio()
        self.open_review(win)
        self.clear_marks(win)
        cuts = [dict(s) for s in win.video_lane.track()]
        cuts[1]["path"] = self.files[0]
        self.assertTrue(win.apply_shots(cuts, "換圖") is not False)
        self.save(win)
        self.again()
        name = os.path.basename(self.files[0])
        self.assertEqual([p for _, p in self.shots()][:2], [name, name])

        os.replace(self.files[2], self.dir / "gone.png")
        self.again(code=1)
        self.assertIn("project_files_missing", self.said)
        self.assertEqual(self.renders, [])


class ContentTests(FixedCase):
    def repaired(self, change):
        self.held("--short")
        win = self.studio()
        self.open_review(win)
        self.clear_marks(win)
        change(win)
        self.save(win)

    def test_trimmed_main_video_has_subtitles_that_start_with_it(self):
        self.repaired(lambda win: win._restore_trim(("00:03.0", "00:12.0", False)))
        self.again("--srt", "--short")
        main, short = self.renders
        self.assertEqual((main["start_sec"], main["end_sec"]), (3, 12))
        self.assertIn("00:00:01,000 -->", (self.dir / "out/歌_MV.srt").read_text(encoding="utf-8"))
        self.assertTrue((self.dir / "out/歌_MV.lrc").read_text(encoding="utf-8").startswith("[00:00.00]"))

    def test_chosen_shorts_replace_the_automatic_ones(self):
        own = self.picture("直式.png")

        def change(win):
            win.ent_short_start.setText("00:01.0")
            win.ent_short_end.setText("00:09.0")
            win.extra_short_clips = [{"start": 10, "end": 18, "label": "S2", "visual_path": own}]

        self.repaired(change)
        self.again("--short")
        self.assertEqual([(r["start_sec"], r["end_sec"]) for r in self.renders[1:]], [(1, 9), (10, 18)])
        self.assertEqual(self.renders[2]["visual_path"], own)

    def test_changed_mix_and_sound_effects_are_heard(self):
        effect = self.tone("in/歌_圖片/音效.wav", 1)

        def change(win):
            win.audio_mix_cfg = dict(win.audio_mix_cfg, master_gain_db=-6.0)
            win.sfx_items = [{"path": effect, "start_sec": 1.0, "end_sec": 2.0}]

        self.repaired(change)
        self.again()
        used = self.renders[0]
        self.assertNotEqual(used["audio_path"], self.audio)
        self.assertFalse(os.path.exists(used["audio_path"]))
        self.assertEqual(os.path.normcase(used["style_cfg"]["prelude_source"]), os.path.normcase(str(Path(self.audio).resolve())))


class SettingsTests(unittest.TestCase):
    def test_exported_settings_give_the_same_picture_back(self):
        preset = {"wave_style": "silk_dual", "bg_dim": 33, "watermark_offset_x_val": 12, "enable_watermark": True,
                  "cd_size_label": "large", "output_fps": "60", "short_enable_cd": False, "short_font_size": 64}
        cfg = style_cfg_from_preset_dict(preset, cli.build_default_style_cfg())
        cfg["wave_color"] = "solar_gold"  # Chosen for this song, not by the preset.
        short = short_style_cfg_from_preset_dict(cfg, preset)
        settings = studio_settings(cfg, short, preset, [(5, 30, "")])
        back = style_cfg_from_preset_dict({"settings": settings}, {})
        for key in cfg.keys() - {"aligned_lines_cache", "fade_sec"}:
            self.assertEqual(back[key], cfg[key], key)
        again = short_style_cfg_from_preset_dict(back, {"settings": settings})
        for key in ("font_size", "enable_cd", "wave_style", "sub_backdrop", "cd_offset_x"):
            self.assertEqual(again[key], short[key], key)
        self.assertEqual((settings["short_start_str"], settings["short_end_str"]), ("00:05.0", "00:30.0"))


class BundleTests(FixedCase):
    def test_a_shared_bundle_holds_no_paths_of_this_computer(self):
        self.held()
        win = self.studio()
        self.open_review(win)
        doc = {"name": "歌", "settings": win._collect_settings_dict(), "session": win._build_session_snapshot_dict()}
        out = str(self.dir / "歌.zip")
        export_project_bundle_zip(doc, out)
        with zipfile.ZipFile(out) as z:
            self.assertNotIn("review", json.loads(z.read("project.dsp.json"))["session"])


if __name__ == "__main__":
    unittest.main()
