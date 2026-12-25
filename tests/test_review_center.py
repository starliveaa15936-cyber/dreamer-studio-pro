"""The window that goes through held-back songs, used the way a person would, with the batch before and after it."""

import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from core.review_projects import waiting_songs
from tests.test_batch_rules import TEXT, heard
from tests.test_fixed_projects import FixedCase


class ReviewCenterTests(FixedCase):
    def setUp(self):
        super().setUp()
        self.tone("in/乙.wav", 21)
        self.write("in/乙.txt", TEXT)
        self.assertEqual(self.batch(heard(unmatched_indices=[1], supplemented_indices=[3]), "--register-review", "--allow-ai-lyrics"), 1)
        self.win = self.studio()
        self.played = []
        patch = mock.patch.object(self.win, "_preview_missing_lyric_snippet", lambda a, b: self.played.append((a, b)))
        patch.start()
        self.addCleanup(patch.stop)
        self.win.open_review_center()
        self.center = self.win.review_center
        self.addCleanup(self.center.hide)

    def titles(self):
        return [self.center.table.topLevelItem(i).text(0) for i in range(self.center.table.topLevelItemCount())]

    def shown(self):
        return [self.center.lines.topLevelItem(i).text(0) for i in range(self.center.lines.topLevelItemCount())]

    def press(self, name):
        self.center.buttons[name].click()

    def test_every_song_from_the_list_to_the_video(self):
        self.assertEqual(self.titles(), ["乙", "歌"])
        self.assertIn("1 句 紅字、1 句 AI 補詞", self.center.table.topLevelItem(0).text(1))
        self.assertIn("紅字共 1 句", self.center.table.topLevelItem(0).text(2))
        self.press("open")
        self.assertEqual(self.shown(), ["1", "3"])
        start, end = self.played[-1]  # Starts a little before the line, and ends by itself.
        self.assertAlmostEqual(start, .5, places=1)
        self.assertGreater(end, 3)
        self.press("fine")
        self.assertEqual((self.shown(), self.center.cursor()), (["3"], 3))
        self.press("fine")
        self.assertEqual(self.shown(), [])
        self.assertIn("都確認完了", self.center.info.text())
        self.press("save")
        self.assertEqual(self.titles(), ["歌"])  # The next one is open at once.
        self.assertEqual(self.win.ent_song_title.text(), "歌")
        self.press("fine")
        self.press("fine")
        self.press("save")
        self.assertEqual(self.titles(), [])
        self.assertIn("全部處理完了", self.center.info.text())
        self.assertEqual(self.batch(heard(unmatched_indices=[1]), "--register-review"), 0)
        self.assertEqual((len(self.renders), self.asked), (2, []))
        self.assertEqual(waiting_songs(self.library), [])

    def test_a_song_left_half_done_goes_on_later_in_the_same_project(self):
        self.press("open")
        self.press("fine")
        self.press("save")
        self.assertEqual(self.win.ent_song_title.text(), "歌")
        self.assertEqual(self.titles(), ["乙", "歌"])
        half = waiting_songs(self.library)[0]
        self.assertEqual((half["red"], half["added"], half["own_id"]), (0, 1, half["id"]))
        count = len(self.library.list_projects())
        self.center.open(self.center.songs[0])
        self.assertEqual(self.shown(), ["3"])
        self.press("fine")
        self.press("save")
        self.assertEqual(len(self.library.list_projects()), count)
        self.assertEqual(self.titles(), ["歌"])

    def test_removing_and_undoing(self):
        self.press("open")
        self.press("remove")
        self.assertEqual(self.win.txt_lyrics.toPlainText().count("\n"), 1)
        self.assertEqual(self.shown(), ["2"])
        self.win.perform_undo()
        self.center.refresh_lines()
        self.assertEqual(self.shown(), ["1", "3"])

    def test_another_song_in_the_studio_is_not_touched(self):
        self.press("open")
        self.win.start_new_workspace(confirm=False, keep_style=True, persist=False)
        self.center.refresh_lines()
        self.assertEqual(self.shown(), [])
        self.assertFalse(self.center.buttons["save"].isEnabled())
        count = len(self.library.list_projects())
        self.center.save_and_next()
        self.assertEqual(len(self.library.list_projects()), count)

    def test_a_project_deleted_meanwhile(self):
        self.library.delete_project(self.center.songs[0]["id"])
        with mock.patch("studio.review_center.QMessageBox.warning") as told:
            self.press("open")
        told.assert_called_once()
        self.assertEqual(self.titles(), ["歌"])


if __name__ == "__main__":
    unittest.main()
