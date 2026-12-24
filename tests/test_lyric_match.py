"""Files named after a lyric line go to that line: matching, placing, the window and undo."""

import os
import tempfile
import time
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PyQt6.QtWidgets import QApplication

from core import clip_track as edits
from core.lyric_match import arrange, key, match

SONG = [
    "雨停在最後一班車的窗邊", "海風慢慢穿過空空的月台", "如果你還記得，那個夏天的歌", "就讓遠方的浪聲帶我回來？",
    "一盞燈沿著長長的岸邊走", "如果你還記得，那個夏天的歌", "就讓遠方的浪聲帶我回來？",
    "Don't let me go || 別讓我走", "愛", "99個夜晚", "[!]我愛你",
]


class Matching(unittest.TestCase):
    def where(self, *names, lines=SONG):
        picks, unused = match(names, lines)
        return {i: (p, sure) for i, (p, sure) in picks.items()}, dict(unused)

    def test_exact_names(self):
        for name, places in {
            "雨停在最後一班車的窗邊.mp4": [0],
            "海風慢慢穿過空空的月台 (1).mp4": [1],
            "海風慢慢穿過空空的月台 - 複製.mp4": [1],
            "如果你還記得 那個夏天的歌.mp4": [2, 5],
            "05_一盞燈沿著長長的岸邊走.png": [4],
            "别让我走.mp4": [7],
            "dont let me go.MOV": [7],
            "愛.png": [8],
            "99個夜晚.mp4": [9],
            "我愛你.jpg": [10],
        }.items():
            with self.subTest(name):
                self.assertEqual(self.where(name), ({i: (name, True) for i in places}, {}))

    def test_close_names_ask_for_a_check(self):
        for name, places in {"就讓遠方的浪聲帶我.mp4": [3, 6], "一盞燈沿著長長的岸邊跑.mp4": [4],
                             "雨停在最後一班車的窗邊_v3.mp4": [0]}.items():
            with self.subTest(name):
                self.assertEqual(self.where(name), ({i: (name, False) for i in places}, {}))

    def test_unrelated_names_stay_out(self):
        for name in ("IMG_2041.jpg", "我愛她.mp4", "愛情.mp4", "….png", "final.mp4", "01.png"):
            with self.subTest(name):
                picks, unused = self.where(name)
                self.assertEqual((picks, list(unused)), ({}, [name]))

    def test_repeated_line_by_number(self):
        a, b = "如果你還記得那個夏天的歌.mp4", "如果你還記得那個夏天的歌_2.mp4"
        self.assertEqual(self.where(b)[0], {5: (b, True)})
        self.assertEqual(self.where(a, b)[0], {2: (a, True), 5: (b, True)})
        picks, unused = self.where("如果你還記得那個夏天的歌_3.mp4")
        self.assertEqual(picks, {})
        self.assertIn("只出現 2 次", unused["如果你還記得那個夏天的歌_3.mp4"])

    def test_two_files_for_one_line(self):
        picks, unused = self.where("愛.mp4", "愛.png")
        self.assertEqual(picks, {8: ("愛.mp4", False)})
        self.assertIn("愛.mp4", unused["愛.png"])
        picks, unused = self.where("一盞燈沿著長長的岸邊跑.mp4", "一盞燈沿著長長的岸邊走.mp4")
        self.assertEqual(picks, {4: ("一盞燈沿著長長的岸邊走.mp4", True)})
        self.assertEqual(list(unused), ["一盞燈沿著長長的岸邊跑.mp4"])

    def test_half_a_line_that_fits_two(self):
        picks, unused = self.where("如果你還記得.mp4", lines=["如果你還記得那片海", "如果你還記得那首歌"])
        self.assertEqual(picks, {})
        self.assertIn("好幾句", unused["如果你還記得.mp4"])

    def test_mac_names_and_empty_lines(self):
        self.assertEqual(key("Cafe\u0301"), key("CAFÉ!"))
        self.assertEqual(match(["a.png"], ["", "♪ ♪"]), ({}, [("a.png", "跟歌詞都不像")]))

    def test_large_project_is_quick(self):
        lines = [f"第{i}段很長的歌詞內容{chr(0x4E00 + i * 7)}{chr(0x5E00 + i * 3)}" for i in range(120)]
        start = time.perf_counter()
        match([f"生成圖片{i}內容很長的檔名.png" for i in range(300)], lines)
        self.assertLess(time.perf_counter() - start, 5)


def spans(track):
    return [(s["path"], s["start_sec"], s["end_sec"]) for s in track if not s.get("fill")]


class Placing(unittest.TestCase):
    LINES = [(5.0, 9.0, "a"), (10.0, 14.0, "b"), (15.0, 19.0, "c"), (20.0, 24.0, "d")]

    def run_it(self, picks, track=(), duration=40.0, lines=None, **more):
        result, left_out = arrange(list(track), lines or self.LINES, picks, "bg", duration, **more)
        edits.check(result, duration)
        return result, left_out

    def shots(self, *cuts, end=40.0, **more):
        ends = [c[1] for c in cuts[1:]] + [end]
        return [dict(path=p, start_sec=a, end_sec=b, **more) for (p, a), b in zip(cuts, ends)]

    def test_plays_until_the_next_placed_line(self):
        result, out = self.run_it({0: "A", 2: "C"})
        self.assertEqual(spans(result), [("A", 5, 15), ("C", 15, 40)])
        self.assertEqual((result[0]["path"], result[0]["end_sec"], out), ("bg", 5, {}))

    def test_keep_leaves_the_other_lines_alone(self):
        result, _ = self.run_it({0: "A", 2: "C"}, self.shots(("old", 0)), keep=True)
        self.assertEqual(spans(result), [("old", 0, 5), ("A", 5, 10), ("old", 10, 15), ("C", 15, 20), ("old", 20, 40)])

    def test_locked_shots_never_change(self):
        track = self.shots(("x", 0), ("lock", 12), ("y", 18))
        track[1]["locked"] = True
        result, out = self.run_it({0: "A", 2: "C", 3: "D"}, track)
        self.assertIn(track[1], result)
        self.assertEqual(out, {2: "片段已鎖定"})
        self.assertEqual(spans(result), [("x", 0, 5), ("A", 5, 12), ("lock", 12, 18), ("y", 18, 20), ("D", 20, 40)])

    def test_only_inside_the_main_range(self):
        track = edits.isolate_range(self.shots(("x", 0)), 8, 18)
        result, out = self.run_it({0: "A", 1: "B", 3: "D"}, track, floor=8, ceiling=18)
        self.assertEqual(spans(result), [("x", 0, 8), ("A", 8, 10), ("B", 10, 18), ("x", 18, 40)])
        self.assertEqual(out, {3: "主片範圍外"})

    def test_short_leftovers(self):
        result, _ = self.run_it({0: "A"}, lines=[(0.3, 4.0, "a")])
        self.assertEqual(spans(result), [("A", 0, 40)])
        result, _ = self.run_it({0: "A"}, self.shots(("x", 0), ("y", 4.8)))
        self.assertEqual(spans(result), [("x", 0, 5), ("A", 5, 40)])
        result, _ = self.run_it({0: "A"}, self.shots(("x", 0), ("y", 10.2)), keep=True)
        self.assertEqual(spans(result), [("x", 0, 5), ("A", 5, 10.2), ("y", 10.2, 40)])
        track = edits.isolate_range(self.shots(("x", 0)), 4.8, 40)
        self.assertEqual(spans(self.run_it({0: "A"}, track, floor=4.8)[0]), [("x", 0, 4.8), ("A", 4.8, 40)])

    def test_lines_too_close_together(self):
        result, out = self.run_it({0: "A", 1: "B", 2: "C"}, lines=[(5, 6, "a"), (8, 8.2, "b"), (8.2, 9, "c")])
        self.assertEqual((spans(result), out), ([("A", 5, 8.2), ("C", 8.2, 40)], {1: "時間太短"}))

    def test_input_is_untouched(self):
        track = self.shots(("x", 0), ("y", 4.8))
        before = [dict(s) for s in track]
        self.run_it({0: "A", 1: "B"}, track)
        self.assertEqual(track, before)


class Window(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        env = mock.patch.dict(os.environ, DREAMER_CONFIG_DIR=folder.name)
        env.start()
        cls.addClassCleanup(env.stop)
        import studio_app
        cls.paths = {}
        for i, name in enumerate(("第一句歌詞", "副歌唱兩次", "副歌唱兩遍", "IMG_1")):
            cls.paths[name] = os.path.join(folder.name, name + ".png")
            Image.new("RGB", (160, 90), (40 * i, 90, 120)).save(cls.paths[name])
        cls.broken = os.path.join(folder.name, "最後一句歌詞.png")
        with open(cls.broken, "wb") as f:
            f.write(b"not a picture")
        cls.w = w = studio_app.DreamerStudioWindow(prompt_session=False)
        w.save_last_config = w.save_session_state = lambda *a, **k: None
        cls.addClassCleanup(w.deleteLater)

    def setUp(self):
        w = self.w
        w.set_preview_mode("main")
        w.audio_duration = w.timeline._duration = 60.0
        w.txt_lyrics.setPlainText("[00:05.00] 第一句歌詞\n[00:15.00] 副歌，唱兩次！\n[00:25.00] 最後一句歌詞\n[00:35.00] 副歌，唱兩次！")
        w._on_debounced_lyrics_change()
        w.apply_shots([], "x")
        w.media_bin.paths.clear()
        w.media_bin.by_path.clear()
        w.media_bin.listing.clear()
        w.media_bin.add(list(self.paths.values()))
        w.undo_stack.clear()

    def open(self):
        from studio.lyric_match_dialog import LyricMatchDialog
        dialog = LyricMatchDialog(self.w.video_lane)
        self.addCleanup(dialog.deleteLater)
        return dialog

    def placed(self):
        return [(s["start_sec"], os.path.basename(s["path"])) for s in self.w.storyboard_items if not s.get("fill")]

    def test_preview_apply_undo_redo(self):
        w, dialog = self.w, self.open()
        self.assertEqual([r.text(3) for r in dialog.rows], ["已配對", "已配對", "", "已配對"])
        self.assertEqual(dialog.rest.count(), 2)
        self.assertEqual((w.storyboard_items, w.undo_stack.can_undo), ([], False))
        dialog.apply()
        self.assertEqual(dialog.result(), dialog.DialogCode.Accepted)
        done = [(5, "第一句歌詞.png"), (15, "副歌唱兩次.png"), (35, "副歌唱兩次.png")]
        self.assertEqual(self.placed(), done)
        w.perform_undo()
        self.assertEqual((w.storyboard_items, w.undo_stack.can_undo), ([], False))
        w.perform_redo()
        self.assertEqual(self.placed(), done)

    def test_choose_another_file(self):
        dialog = self.open()
        box = dialog.boxes[2]
        box.setCurrentIndex(box.findText("IMG_1.png"))
        box.activated.emit(box.currentIndex())
        dialog.boxes[0].setCurrentIndex(0)
        dialog.boxes[0].activated.emit(0)
        self.assertEqual([r.text(3) for r in dialog.rows], ["", "已配對", "自行指定", "已配對"])
        dialog.rematch()  # Adding files keeps what the user chose.
        dialog.apply()
        self.assertEqual(self.placed(), [(15, "副歌唱兩次.png"), (25, "IMG_1.png"), (35, "副歌唱兩次.png")])

    def test_confirming_a_close_name(self):
        self.w.media_bin.paths.remove(self.paths["副歌唱兩次"])
        dialog = self.open()
        self.assertEqual(dialog.rows[1].text(3), "請確認")
        self.assertIn("2 句請確認", dialog.note.text())
        dialog.boxes[1].activated.emit(dialog.boxes[1].currentIndex())
        self.assertEqual(dialog.rows[1].text(3), "自行指定")

    def test_nothing_to_place(self):
        self.w.media_bin.paths[:] = [self.paths["IMG_1"]]
        dialog = self.open()
        self.assertFalse(dialog.apply_btn.isEnabled())
        self.assertIn("對不上", dialog.note.text())
        self.w.media_bin.paths.clear()
        dialog.rematch()
        self.assertIn("還沒有圖片", dialog.note.text())

    def test_unreadable_file_changes_nothing(self):
        self.w.media_bin.add([self.broken])
        dialog = self.open()
        dialog.apply()
        self.assertIn("最後一句歌詞.png", dialog.note.text())
        self.assertEqual((self.w.storyboard_items, self.w.undo_stack.can_undo), ([], False))

    def test_button_needs_timed_lyrics(self):
        w = self.w
        w.txt_lyrics.setPlainText("沒有時間的歌詞")
        with mock.patch("studio.lyric_match_dialog.LyricMatchDialog") as made:
            w.video_lane.open_lyric_match()
            made.assert_not_called()
            w.txt_lyrics.setPlainText("[00:05.00] 第一句歌詞")
            w.video_lane.open_lyric_match()
            made.return_value.exec.assert_called_once()


if __name__ == "__main__":
    unittest.main()
