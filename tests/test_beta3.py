import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


class Beta3(unittest.TestCase):
    def test_srt_anchor_offsets_and_mismatch(self):
        from lyrics_aligner import anchor_subtitles
        source = {"lines": [{"text": "abc", "start": 1, "end": 5,
                              "words": [{"start": 2, "end": 3}]}]}
        result = anchor_subtitles(source, [(10, 12, "abc")])
        row = result["lines"][0]
        self.assertEqual((row["start"], row["end"]), (10, 12))
        self.assertEqual(row["words"], [{"start": 10.5, "end": 11}])
        self.assertEqual(result["unmatched_indices"], [1])
        self.assertEqual(source["lines"][0]["start"], 1)
        for ref in ([], [(10, 12, "other")], [(5, 5, "abc")]):
            with self.assertRaises(ValueError):
                anchor_subtitles(source, ref)

        # SRT cues with tags, instrumental notes, and numeric lines must not crash
        aligned_cleaned = {
            "lines": [
                {"text": "Hello", "start": 4.0, "end": 6.0, "words": [{"start": 4.5, "end": 5.5}]},
                {"text": "Good night", "start": 10.0, "end": 12.0, "words": [{"start": 10.5, "end": 11.5}]},
            ],
            "unmatched_indices": [],
        }
        srt_cues = [
            (1.0, 3.0, "[Music]"),
            (4.0, 6.0, "[Chorus] Hello"),
            (7.0, 9.0, "1999"),
            (10.0, 12.0, "Good night"),
        ]
        res_tags = anchor_subtitles(aligned_cleaned, srt_cues)
        self.assertEqual([r["text"] for r in res_tags["lines"]], ["[Music]", "[Chorus] Hello", "1999", "Good night"])
        self.assertEqual((res_tags["lines"][0]["start"], res_tags["lines"][0]["end"]), (1.0, 3.0))
        self.assertEqual(res_tags["lines"][1]["words"], [{"start": 4.5, "end": 5.5}])
        self.assertTrue(all(r.get("srt_anchor") for r in res_tags["lines"]))

    def test_prompt_store(self):
        from core.gen_media import Library, Problem
        with tempfile.TemporaryDirectory() as tmp:
            lib = Library(Path(tmp))
            try:
                lib.save_prompt("night", "rain")
                lib.save_prompt("night", "snow")
                with self.assertRaises(Problem):
                    lib.save_prompt("key", "AIza" + "Q" * 35)
                self.assertEqual(lib.prompts(), {"night": "snow"})
                lib.delete_prompt("night")
                self.assertEqual(lib.prompts(), {})
            finally:
                lib.db.close()

    def test_credit_guard_is_atomic_and_checks_identity(self):
        from core import gen_media as g
        with tempfile.TemporaryDirectory() as tmp:
            lib = g.Library(Path(tmp))
            job = g.Job("studio", "sample")
            try:
                with patch.object(g, "profile", return_value={"account": "test", "studio": "mock"}), patch.object(g, "connect") as connect:
                    with self.assertRaises(g.Problem):
                        lib.run(job, 1, job.estimate, True)
                    with self.assertRaises(g.Problem):
                        lib.run(job, 1, 1, True, expected_profile=("changed", "mock"))
                    connect.assert_not_called()
                lib.reserve(job, "mock", 1, 1, expected_total=0)
                with self.assertRaises(g.Problem):
                    lib.reserve(job, "mock", 1, 1, expected_total=0)
                self.assertEqual(len(lib.recent()), 1)
            finally:
                lib.db.close()

    def test_generation_currency_and_prompt_ui(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication, QWidget
        from PyQt6 import sip
        import studio.gen_dialog as dialog
        global _app
        _app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            owner = QWidget()
            lib = dialog.Library(Path(tmp))
            lib.save_prompt("film", "cinematic")
            with patch.object(dialog, "Library", return_value=lib), patch.object(
                dialog, "profile", return_value={"account":"sample", "studio":"test", "vertex":"test2"}
            ):
                w = dialog.Generator(owner)
                try:
                    w.presets.setCurrentIndex(1)
                    w.use_prompt()
                    self.assertEqual(w.prompt.toPlainText(), "cinematic")
                    w.currency.setCurrentIndex(1)
                    w.available.setValue(32)
                    self.assertEqual(w.credit_usd(), 0)
                    w.exchange.setValue(32)
                    self.assertEqual(w.credit_usd(), 1)
                    w.confirm.setChecked(True)
                    w.kind.setCurrentIndex(1)
                    self.assertFalse(w.confirm.isChecked())
                    self.assertGreater(w.spec().seconds, 0)
                finally:
                    w.close()
                    sip.delete(owner)

    def test_relink_ambiguity(self):
        from studio.media_bin import MediaBin
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/"nested").mkdir()
            for name in ("a.jpg", "nested/a.jpg", "nested/b.mp4", "secret.json"):
                (root/name).touch()
            self.assertEqual(MediaBin.match_paths(["old/a.jpg", "old/b.mp4", "secret.json"], tmp),
                             {"old/b.mp4": str(root/"nested/b.mp4")})
            self.assertFalse(MediaBin.match_paths(["old/b.mp4", "other/b.mp4"], tmp))

    def test_recovery_and_batch(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PIL import Image
        from PyQt6.QtWidgets import QApplication
        from PyQt6 import sip
        from studio_app import DreamerStudioWindow
        import studio.project_mixin as pm
        global _app
        _app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp, patch.object(pm, "SESSION_FILE", str(Path(tmp)/"session.json")):
            win = DreamerStudioWindow(prompt_session=False)
            win.save_last_config = win.save_session_state = lambda: None
            try:
                path = str(Path(tmp)/"image.jpg")
                Image.new("RGB", (32, 18)).save(path)
                win.load_session_state({"storyboard_paths": [path, path], "lyrics_text": "beta"})
                win.extra_short_clips = [{"start": 0, "end": 4, "label": "S2", "visual_path": "lost.jpg"}]
                self.assertIn("lost.jpg", win.media_bin.missing_paths())
                win.media_bin.replace_paths({"lost.jpg": path})
                self.assertEqual(win.extra_short_clips[0]["visual_path"], path)
                win.audio_duration = 10
                win.storyboard_schedule = [(0, 5, 0), (5, 10, 1)]
                lane = win.video_lane
                self.assertEqual(lane.drop_span(5.2), [])
                lane.mode.setCurrentIndex(1)
                self.assertEqual(lane.drop_span(5.2), [(5, 10)])
                lane.mode.setCurrentIndex(0)
                lane.selected = {0, 1}
                lane.batch_set("camera", "in")
                self.assertTrue(all(s["camera"] == "in" for s in win.storyboard_items))
                win.perform_undo()
                self.assertFalse(any(s.get("camera") for s in win.storyboard_items))
                win.perform_redo()
                self.assertTrue(all(s["camera"] == "in" for s in win.storyboard_items))
                win._show_steps()
                self.assertGreaterEqual(len(win.step_menu.actions()), 6)
                for i in range(6):
                    win.ent_song_title.setText(str(i))
                    self.assertTrue(win._checkpoint())
                self.assertFalse(win._checkpoint())
                self.assertEqual(len(win._recovery_files()), 5)
                win._recovery_files()[0].write_text("{", encoding="utf8")
                win._prompt_session_enabled = True
                win._prepare_startup_session()
                self.assertEqual(win._pending_recovery["session"]["song_title"], "4")
                self.assertTrue(win._load_checkpoint(win._pending_recovery))
                self.assertEqual(win.ent_song_title.text(), "4")
                self.assertEqual(win.txt_lyrics.toPlainText(), "beta")
            finally:
                win.media_bin.pool.waitForDone()
                win.close()
                sip.delete(win)
