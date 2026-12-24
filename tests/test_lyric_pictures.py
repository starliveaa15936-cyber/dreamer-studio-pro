"""A picture for every lyric line: names that find their line again, one budget for all, nothing paid twice."""

import base64
import hashlib
import io
import os
import tempfile
import threading
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image

from core import gen_media as g
from core.lyric_match import line_keys, match

KEY = "AIza" + "Q" * 35
ONE = 0.0561  # Estimate of one 1K picture.
SONG = [
    "雨停在最後一班車的窗邊", "如果你還記得，那個夏天的歌", "就讓遠方的浪聲帶我回來？", "如果你還記得，那個夏天的歌",
    "[!]Don't let me go || 別讓我走", 'What / if: "we" <run>* \\ away', "愛", "CON", "99個夜晚…", "3", "♪ ♪",
    "如果你還記得那片海", "Track_2",
]


def colour(lyric):
    return tuple(hashlib.sha256(lyric.encode()).digest()[:3])


class Google:
    """Stands in for core.gen_media.request. Every lyric gets a picture in a colour of its own."""

    def __init__(self):
        self.sent, self.bodies, self.trouble = [], [], {}
        self.thoughts = 0  # Tokens the model takes to think. The answer says what a picture cost if this is set.
        self.on_connect = lambda: None
        self.go = threading.Event()  # Clear it to hold back the replies.
        self.go.set()

    def __call__(self, url, headers, body=None):
        if body is None:
            self.on_connect()
            return {"name": "found"}
        lyric = body["contents"][0]["parts"][0]["text"].splitlines()[-1]
        self.sent.append(lyric)
        self.bodies.append(body)
        self.go.wait(20)
        if lyric in self.trouble:
            raise self.trouble.pop(lyric)
        data = io.BytesIO()
        Image.new("RGB", (16, 9), colour(lyric)).save(data, "PNG")
        return {"candidates": [{"content": {"parts": [
            {"inlineData": {"data": base64.b64encode(data.getvalue()).decode()}}]}}],
                "usageMetadata": {
            "thoughtsTokenCount": self.thoughts, "candidatesTokenCount": 1120,
            "candidatesTokensDetails": [{"modality": "IMAGE", "tokenCount": 1120}]} if self.thoughts else {}}


class Batch(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.lib = g.Library(self.root)
        self.addCleanup(self.lib.db.close)
        self.google = Google()
        patcher = mock.patch.object(g, "request", self.google)
        patcher.start()
        self.addCleanup(patcher.stop)

    def jobs(self, song=SONG):
        return [g.Job("studio", g.lyric_prompt("水彩", lyric), name=lyric) for _, lyric in g.lyric_lines(song)]

    def draw(self, jobs, limit=99, available=99, **more):
        """Returns {index: (status, detail)} of the last report on every picture."""
        reports = {}
        more.setdefault("report", lambda i, status, detail: reports.update({i: (status, detail)}))
        self.lib.run_all(jobs, limit, available, True, personal_key=KEY, **more)
        return reports

    def test_every_file_finds_its_line_again(self):
        jobs = self.jobs()
        self.assertEqual(len(jobs), len(SONG) - 2)  # One line is sung twice and one has no words.
        for copy in ("", " (2)"):  # The second time these names are taken.
            files = [detail for _, detail in self.draw(jobs).values()]
            self.assertTrue(all(path.endswith(copy + ".png") for path in files), files)
            picks, unused = match(files, SONG)
            self.assertEqual((sorted(picks), unused), ([i for i, text in enumerate(SONG) if line_keys(text)], []))
            for i, (path, sure) in picks.items():
                with self.subTest(SONG[i]), Image.open(path) as image:
                    self.assertTrue(sure)
                    self.assertEqual(image.getpixel((0, 0)), colour(SONG[i].removeprefix("[!]")))
        self.assertTrue((self.root / "雨停在最後一班車的窗邊.png").is_file())
        self.assertNotIn(KEY, "\n".join(self.lib.db.iterdump()))

    def test_very_long_line(self):
        lyric = "".join(chr(0x4E00 + 7 * i) for i in range(400))
        (_, path), = self.draw(self.jobs([lyric])).values()
        self.assertEqual(match([path], ["別的歌詞", lyric])[0], {1: (path, False)})

    def test_too_small_a_budget_sends_nothing(self):
        jobs = self.jobs()
        need = g.credit(jobs)
        self.assertAlmostEqual(need, len(jobs) * (ONE * 1.1 + 0.001), 3)
        for limit, available in ((need - 0.0001, need), (need, need - 0.0001)):
            with self.assertRaises(g.Problem):
                self.draw(jobs, limit, available)
        # Something else is booked while this batch is still connecting.
        self.google.on_connect = lambda: self.lib.reserve(g.Job("studio", "other"), "p", 99, 99)
        with self.assertRaises(g.Problem):
            self.draw(jobs, need, need)
        self.assertEqual((self.google.sent, self.lib.total()), ([], ONE))
        self.google.on_connect = lambda: None
        self.draw(jobs, round(need + ONE, 4), need)
        self.assertEqual(len(self.google.sent), len(jobs))

    def test_dearer_than_estimated(self):
        """The budget holds for what the pictures really cost, and what is left can follow with a new one."""
        jobs = self.jobs()
        need = g.credit(jobs)
        self.google.thoughts = 3360  # A little more than estimated is covered by the margin.
        self.draw(jobs, available=need)
        self.assertEqual((len(self.google.sent), self.lib.total()), (11, round(11 * 0.0588, 4)))
        self.google.thoughts = 9000
        for limit, available in ((99, need), (need, 99)):
            with self.subTest(limit=limit, available=available):
                before = self.lib.total()
                self.google.sent.clear()
                with self.assertRaisesRegex(g.Problem, "5 張沒有送出"):
                    self.draw(jobs, round(before + limit, 4), available)
                self.assertEqual(self.lib.total(), round(before + 6 * 0.1011, 4))
                self.assertEqual({row["status"] for row in self.lib.recent()}, {"完成"})
        self.draw([job for job in jobs if job.name not in self.google.sent])
        self.assertEqual(Counter(self.google.sent), Counter(job.name for job in jobs))

    def test_stop_and_retry_never_pay_twice(self):
        jobs, done = self.jobs(), {}
        self.draw(jobs, stop=lambda: len(done) >= 2,
                  report=lambda i, status, path: status == "完成" and done.update({i: path}))
        self.assertLess(len(done), len(jobs))
        self.assertEqual(len(self.google.sent), len(done))  # What was sent is paid for, so it is collected too.
        self.assertEqual({row["status"] for row in self.lib.recent()}, {"完成"})
        self.assertEqual(self.lib.total(), round(len(done) * ONE, 4))
        self.draw([job for i, job in enumerate(jobs) if i not in done])
        self.assertEqual(Counter(self.google.sent), Counter(job.name for job in jobs))
        self.assertEqual(self.lib.total(), round(len(jobs) * ONE, 4))
        self.draw(jobs, stop=lambda: True)  # Stopped before the first one.
        self.assertEqual(len(self.lib.recent()), len(jobs))

    def test_one_failure_does_not_lose_the_others(self):
        jobs = self.jobs()
        self.google.trouble = {jobs[1].name: g.NotBilled("HTTP 503"), jobs[2].name: g.Problem("lost")}
        reports = self.draw(jobs)
        self.assertEqual((reports.pop(1), reports.pop(2)), (("未計費", "HTTP 503"), ("待核帳", "lost")))
        self.assertEqual({status for status, _ in reports.values()}, {"完成"})
        self.assertEqual(self.lib.total(), round((len(jobs) - 1) * ONE, 4))
        self.assertEqual(len(self.google.sent), len(jobs))  # Nothing is sent again by itself.

    def test_failures_in_a_row_end_the_batch(self):
        jobs = self.jobs()
        self.google.trouble = {job.name: g.PaymentRejected("402") for job in jobs}
        reports = self.draw(jobs)
        self.assertEqual({status for status, _ in reports.values()}, {"付款遭拒"})
        self.assertTrue(g.GIVE_UP <= len(self.google.sent) < g.GIVE_UP + g.AT_ONCE, self.google.sent)
        self.assertEqual((len(self.lib.recent()), self.lib.total()), (len(self.google.sent), 0))

    def test_bookings_of_a_crashed_batch_expire(self):
        self.lib.reserve_all(self.jobs(), "p", 99, 99)
        g.Library(self.root).db.close()
        self.assertEqual(len(self.lib.recent()), len(self.jobs()))
        with self.lib.db:
            self.lib.db.execute("UPDATE jobs SET created='2026-01-01T00:00:00'")
        g.Library(self.root).db.close()
        self.assertEqual(self.lib.recent(), [])

    def test_wrong_batches(self):
        jobs = self.jobs()
        for batch in ([], [jobs[0], g.Job("vertex", "x")], [g.Job("studio", "x", seconds=4)]):
            with self.assertRaises(g.Problem):
                self.draw(batch)
        with self.assertRaises(g.Problem):
            self.lib.run_all(jobs, 99, 99, personal_key=KEY)
        self.assertEqual((self.google.sent, self.lib.recent()), ([], []))


class Window(unittest.TestCase):
    LINES = ["第一句歌詞", "副歌，唱兩次！", "Don't let me go || 別讓我走", "副歌，唱兩次！", "最後一句歌詞"]

    @classmethod
    def setUpClass(cls):
        from PyQt6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(folder.cleanup)
        env = mock.patch.dict(os.environ, DREAMER_CONFIG_DIR=folder.name)
        env.start()
        cls.addClassCleanup(env.stop)
        import studio_app
        cls.w = w = studio_app.DreamerStudioWindow(prompt_session=False)
        w.save_last_config = w.save_session_state = lambda *a, **k: None
        cls.addClassCleanup(w.deleteLater)
        cls.addClassCleanup(w.media_bin.pool.waitForDone)

    def setUp(self):
        from PyQt6.QtWidgets import QMessageBox
        from studio import gen_dialog
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.google = Google()
        for target, name, new in (
            (g, "request", self.google),
            (gen_dialog, "Library", lambda: g.Library(self.root)),
            (gen_dialog, "profile", mock.Mock(side_effect=g.Problem("missing"))),
            (gen_dialog, "QSettings", mock.MagicMock()),
            (gen_dialog, "save_gemini_api_key_secret", mock.Mock()),
            (QMessageBox, "question", mock.Mock(return_value=QMessageBox.StandardButton.Yes)),
        ):
            patcher = mock.patch.object(target, name, new)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.ask, self.no = QMessageBox.question, QMessageBox.StandardButton.No
        self.dialog = gen_dialog
        w = self.w
        w.audio_duration = w.timeline._duration = 60.0
        w.txt_lyrics.setPlainText("\n".join(f"[00:{5 + 10 * i:02}.00] {t}" for i, t in enumerate(self.LINES)))
        w._on_debounced_lyrics_change()
        w.apply_shots([], "x")
        for held in (w.media_bin.paths, w.media_bin.by_path, w.media_bin.listing):
            held.clear()
        w.media_bin.__dict__.pop("lyric_words", None)

    def open(self, amount=1.0):
        window = self.dialog.Generator(self.w.media_bin)
        self.addCleanup(self.shut, window)
        window.show()
        window.key_input.setText(KEY)
        window.kind.setCurrentIndex(2)
        window.available.setValue(amount)
        return window

    def shut(self, window):
        """Runs before the stand-ins are taken away, also after a failure: no thread may find the real folder."""
        if window.worker:
            window.worker.stopped = True
            self.google.go.set()
            window.worker.wait()
        window.deleteLater()

    def wait(self, until):
        from PyQt6.QtTest import QTest
        for _ in range(1000):
            if until():
                return
            QTest.qWait(10)
        self.fail("timeout")

    def draw(self, window):
        window.start()
        self.assertIsNotNone(window.worker, window.status.text())
        self.wait(lambda: window.worker is None)

    def states(self, window):
        return [item.text(2) for _, _, item in window.song.rows]

    def ticked(self, window):
        return [lyric for _, lyric, _ in window.song.chosen()]

    def test_from_lyrics_to_the_timeline(self):
        from studio.lyric_match_dialog import LyricMatchDialog
        window, song = self.open(), list(dict.fromkeys(self.LINES))
        self.assertEqual(self.ticked(window), song)
        photo = str(self.root / "photo.jpg")
        Image.new("RGB", (64, 36), "red").save(photo)
        window.refs.add([photo])
        window.prompt.setPlainText("水彩")
        window.song.tree.setCurrentItem(window.song.rows[2][2])
        window.song.editor.setPlainText("雨夜的車站")
        self.google.trouble = {song[1]: g.NotBilled("HTTP 503")}
        self.google.thoughts = 9000
        self.draw(window)
        self.ask.assert_called_once()
        self.assertIn("4 張圖片，合計約 US$ 0.23", self.ask.call_args.args[2])
        self.assertEqual(sorted(self.google.sent), sorted([song[0], song[1], "雨夜的車站", song[3]]))
        for lyric, body in zip(self.google.sent, self.google.bodies):
            text, picture = body["contents"][0]["parts"]
            self.assertEqual(text["text"].splitlines()[::2], ["水彩", lyric])
            self.assertIn("inlineData", picture)
        self.assertEqual(self.states(window), ["完成", "失敗，未計費", "完成", "完成"])
        self.assertRegex(window.status.text(), "完成 3 張，費用約 US\\$ 0.30.*HTTP 503")
        self.assertEqual(window.available.value(), round(1 - 3 * 0.1011, 3))
        self.assertEqual(self.ticked(window), [song[1]])

        self.draw(window)  # Pressing the button again only sends what is missing.
        self.assertEqual(self.google.sent[4:], [song[1]])
        self.assertEqual(self.states(window), ["完成"] * 4)
        self.assertFalse(window.generate.isEnabled())
        self.assertEqual(window.lib.total(), round(4 * 0.1011, 4))
        window.close()

        again = self.open()
        self.assertEqual((self.states(again), self.ticked(again)), (["已有素材"] * 4, []))
        self.assertEqual(again.song.rows[2][2].text(1), "雨夜的車站")
        again.close()

        placing = LyricMatchDialog(self.w.video_lane)
        self.addCleanup(placing.deleteLater)
        self.assertEqual([row.text(3) for row in placing.rows], ["已配對"] * 5)
        placing.apply()
        self.assertEqual(
            [(s["start_sec"], os.path.basename(s["path"])) for s in self.w.storyboard_items if not s.get("fill")],
            [(5, "第一句歌詞.png"), (15, "副歌，唱兩次！.png"), (25, "Don't let me go  別讓我走.png"),
             (35, "副歌，唱兩次！.png"), (45, "最後一句歌詞.png")])

    def test_nothing_is_sent_without_money_or_a_yes(self):
        from PyQt6.QtCore import Qt
        from PyQt6.QtTest import QTest
        window = self.open(0.1)
        for amount, limit, hint in ((0.1, 1, "本次上限"), (1, 0.1, "本機月預算")):
            window.available.setValue(amount)
            window.limit.setValue(limit)
            window.start()
            self.assertIn(hint, window.status.text())
        self.ask.assert_not_called()
        window.limit.setValue(1)
        self.ask.return_value = self.no
        window.start()
        self.ask.assert_called_once()
        window.song.check(Qt.CheckState.Unchecked)
        QTest.keyClick(window.available, Qt.Key.Key_Return)  # Must not press "select all" or store the key.
        self.dialog.save_gemini_api_key_secret.assert_not_called()
        self.assertEqual((self.ticked(window), window.generate.isEnabled()), ([], False))
        self.assertEqual((window.worker, self.google.sent, window.lib.recent()), (None, [], []))
        window.close()

    def test_a_complaint_ends_when_its_cause_is_changed(self):
        from PyQt6.QtCore import Qt
        window = self.open()
        hint, words = window.status.text(), window.song.editor
        for cause, spoil, mend in (
            ("4000", lambda: words.setPlainText("長" * 4001), lambda: words.setPlainText("雨夜")),
            ("金鑰", window.key_input.clear, lambda: window.key_input.setText(KEY)),
            ("本機月預算", lambda: window.limit.setValue(0.1), lambda: window.limit.setValue(1)),
            ("本次上限", lambda: window.available.setValue(0.1), lambda: window.available.setValue(1)),
            ("本次上限", lambda: window.available.setValue(0.1), lambda: window.song.check(Qt.CheckState.Unchecked)),
        ):
            with self.subTest(cause):
                spoil()
                window.start()
                self.assertIn(cause, window.status.text())
                mend()
                self.assertEqual(window.status.text(), hint)
        window.song.check(Qt.CheckState.Checked)
        window.available.setValue(1)
        self.draw(window)
        result = window.status.text()
        window.available.setValue(2)
        self.assertIn("完成 4 張", result)
        self.assertEqual(window.status.text(), result)  # This is no complaint, so it stays.

        window.kind.setCurrentIndex(0)
        window.prompt.setPlainText("海浪")
        window.start()
        self.assertIn("費用確認", window.status.text())
        window.confirm.setChecked(True)
        self.assertEqual(window.status.text(), window.hint)
        window.close()

    def test_stop(self):
        window = self.open()
        self.google.go.clear()
        window.start()
        self.wait(lambda: len(self.google.sent) == 3)
        window.close()
        self.assertTrue(window.isVisible())  # These three are paid for, so the window waits for them.
        window.stop()
        self.google.go.set()
        self.wait(lambda: window.worker is None)
        self.assertEqual(sorted(self.states(window)), ["完成"] * 3 + ["沒有送出"])
        self.assertEqual((len(self.google.sent), window.lib.total()), (3, round(3 * ONE, 4)))
        self.assertEqual(window.available.value(), round(1 - 3 * ONE, 3))
        self.draw(window)
        self.assertEqual(sorted(self.google.sent), sorted(set(self.LINES)))
        window.close()

    def test_lyrics_without_times(self):
        self.w.txt_lyrics.setPlainText("[Verse]\n還沒對時的歌詞\n還沒對時的歌詞\n第二句")
        self.w._on_debounced_lyrics_change()
        window = self.open()
        self.assertEqual(self.ticked(window), ["還沒對時的歌詞", "第二句"])
        window.close()
        self.w.txt_lyrics.setPlainText("")
        self.w._on_debounced_lyrics_change()
        window = self.open()
        self.assertTrue(window.song.empty.isVisible())
        self.assertFalse(window.generate.isEnabled())
        window.close()


if __name__ == "__main__":
    unittest.main()
