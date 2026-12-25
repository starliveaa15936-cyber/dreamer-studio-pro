"""The batch that stays on: when it runs again, and what it leaves alone."""

import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

import cli
from core.batch_watch import AlreadyRunning, FolderWatch, only_one, write_summary
from core.projects import ProjectLibrary
from tests.test_batch_rules import TEXT, BatchCase, heard


class FolderWatchTests(BatchCase):
    def setUp(self):
        super().setUp()
        self.tone("in/歌.wav")
        self.folder = FolderWatch(str(self.dir / "in"), str(self.dir / "in/out"))

    def test_waits_until_copying_has_ended(self):
        before = self.folder.state()
        self.assertFalse(self.folder.settled(before))
        self.assertFalse(self.folder.settled(before))
        new = self.dir / "in/新歌.wav"
        new.write_bytes(b"a")
        self.assertFalse(self.folder.settled(before))
        new.write_bytes(b"ab")  # Still growing.
        self.assertFalse(self.folder.settled(before))
        real = open
        with mock.patch("builtins.open", lambda p, *a, **k: (_ for _ in ()).throw(PermissionError()) if p == str(new) else real(p, *a, **k)):
            self.assertFalse(self.folder.settled(before))  # Complete size, but Explorer still holds it.
        self.assertTrue(self.folder.settled(before))

    def test_output_inside_the_folder_does_not_count(self):
        before = self.folder.state()
        (self.dir / "in/out").mkdir()
        (self.dir / "in/out/歌_MV.mp4").write_bytes(b"x")
        self.assertEqual(self.folder.state(), before)

    def test_a_removed_or_changed_file_counts(self):
        before = self.folder.state()
        (self.dir / "in/歌.wav").unlink()
        self.folder.settled(before)
        self.assertTrue(self.folder.settled(before))


class WatchTests(BatchCase):
    def setUp(self):
        super().setUp()
        self.library = ProjectLibrary(str(self.dir / "library"))
        for name in ("core.automation_pipeline", "core.review_projects", "core.batch_watch"):
            patch = mock.patch(f"{name}.ProjectLibrary", lambda: self.library)
            patch.start()
            self.addCleanup(patch.stop)

    def song(self, name):
        self.tone(f"in/{name}.wav", 20 + len(name))
        (self.dir / f"in/{name}.txt").write_text(TEXT, encoding="utf-8")

    def watch(self, result, *steps, flags=()):
        """Run with --watch. Each step happens during one wait; after the last one Ctrl+C is pressed."""
        steps, seen = iter(steps), []

        def sleep(seconds):
            seen.append((len(self.renders), len(self.asked)))
            step = next(steps, None)
            if step is None:
                raise KeyboardInterrupt
            step()

        with mock.patch("cli.time.sleep", sleep):
            self.assertEqual(self.batch(result, "--watch", "5", *flags), 0, self.errors)
        return seen

    def test_new_songs_are_made_and_finished_ones_left_alone(self):
        self.song("一")
        seen = self.watch(heard(), lambda: self.song("二二"), lambda: None, lambda: None)
        self.assertEqual(seen[0], (1, 1))
        self.assertEqual(seen[-1], (2, 2))
        self.assertIn("已停止監控", self.said)

    def test_a_held_song_is_not_aligned_every_round(self):
        self.song("一")
        seen = self.watch(heard(unmatched_indices=[2]), lambda: self.song("二二"), lambda: None, lambda: None)
        self.assertEqual(seen[-1], (0, 2))
        self.assertIn("還在等你處理", self.said)
        self.assertIn("待審 2 首", (self.dir / "out/批次總結.txt").read_text(encoding="utf-8-sig"))

    def test_a_repaired_project_starts_a_round(self):
        import json

        self.song("一")

        def repair():
            path = self.dir / "out/needs_review/一_待審.dsp.json"
            doc = json.loads(path.read_text(encoding="utf-8"))
            doc["session"]["unmatched_lines"] = []
            path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")

        seen = self.watch(heard(unmatched_indices=[2]), repair, lambda: None, lambda: None)
        self.assertEqual(seen[0], (0, 1))
        self.assertEqual(seen[-1], (1, 1))

    def test_a_failure_does_not_end_the_watch(self):
        self.song("一")
        with mock.patch("cli.render_single_song_pipeline", side_effect=RuntimeError("disk full")):
            self.watch(heard(), lambda: self.song("二二"), lambda: None, lambda: None)
        self.assertIn("失敗 2 首", (self.dir / "out/批次總結.txt").read_text(encoding="utf-8-sig"))

    def test_the_compilation_is_only_made_for_something_new(self):
        self.song("一")
        self.song("二二")
        made = []

        def compile_(**kw):
            made.append(len(kw["clip_paths"]))
            Path(kw["output_mp4"]).write_bytes(b"x")
            return {"output_path": kw["output_mp4"]}

        with mock.patch("cli.compile_mv_collection", compile_):
            self.watch(heard(), lambda: Image.new("RGB", (9, 9)).save(self.dir / "in/別的.png"), lambda: None,
                       lambda: self.song("三三三"), lambda: None, lambda: None, flags=["--auto-compile"])
        self.assertEqual(made, [2, 3])

    def test_json_and_a_second_batch_are_refused(self):
        self.song("一")
        self.assertEqual(self.batch(heard(), "--watch", "--json"), 2)
        (self.dir / "out").mkdir()
        holder = subprocess.Popen(
            [sys.executable, "-c", "import sys; sys.path.insert(0, sys.argv[1])\nfrom core.batch_watch import only_one\n"
             "with only_one(sys.argv[2]): print('held', flush=True); sys.stdin.read()", os.getcwd(), str(self.dir / "out")],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        try:
            self.assertEqual(holder.stdout.readline().strip(), b"held")
            if os.name == "nt":
                self.assertEqual(self.batch(heard()), 2)
                self.assertIn("另一個批次", self.errors)
        finally:
            holder.communicate(timeout=20)
        self.assertEqual(self.batch(heard()), 0)


class SummaryTests(BatchCase):
    def test_reasons_come_first(self):
        path = write_summary(str(self.dir), [
            {"title": "好", "status": "ok", "main_mp4": "好_MV.mp4", "onset_checked": False},
            {"title": "等", "status": "needs_review", "qc": {"blocking_reasons": ["紅字 1 句"]}},
            {"title": "壞", "status": "error", "error": "disk full"}], ["三首歌"])
        text = Path(path).read_text(encoding="utf-8-sig")
        self.assertIn("完成 1 首　待審 1 首　失敗 1 首", text)
        order = [text.index(part) for part in ("紅字 1 句", "disk full", "三首歌", "沒有檢查起唱", "好_MV.mp4")]
        self.assertEqual(order, sorted(order))
        self.assertEqual(write_summary(str(self.dir / "none"), []), "")


if __name__ == "__main__":
    unittest.main()
