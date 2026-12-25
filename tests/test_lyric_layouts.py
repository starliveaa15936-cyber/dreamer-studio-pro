"""Lyric layouts that place every character themselves, through the function that preview and video share."""

import json
import unittest

from PIL import Image

import mv_renderer as r
from core.config import SUB_EFFECT_KEY_TO_LABEL, normalize_subtitle_effect_key
from core.lyric_layouts import LAYOUTS, _phrases, _rows

SIZES = ((1920, 1080), (1080, 1920), (1080, 1080), (480, 270))
LINES = ("琥珀酒，盪開了誰的愁", "我踏烈火翩躚，紅裙亂了烽火的煙！一路走到天的盡頭，再也沒有回頭看你一眼", "雨",
         "Don't let me go, I need you tonight || 別讓我走", "時間慢慢流過去 || Time slowly passes by", "Baby 你在哪裡")


def paint(kind, line, t, size=(1920, 1080), dx=0, dy=0, words=None, preview=False, cache=None):
    over = Image.new("RGBA", size)
    fonts = [r.load_font("", max(8, int(px * min(size) / 1080))) for px in (50, 31, 36)]
    box = r.draw_subtitle_on_overlay(over, *size, t, [(1.0, 5.0, line)], words or {}, *fonts, kind, True, (251, 191, 36), dx, dy,
                                     cache=cache, is_live_preview=preview)
    return over, box


def ink(over):
    return sum(over.getchannel("A").histogram()[128:])


class LyricLayoutTests(unittest.TestCase):
    def test_every_line_stays_in_the_picture(self):
        for kind in LAYOUTS:
            for size in SIZES:
                for line in LINES:
                    if kind == "vertical_poem" and line.startswith("Don't"):
                        continue  # Drawn in the ordinary way instead; see below.
                    for shift in (0, 5000, -5000):  # Old projects may hold any offset.
                        with self.subTest(kind, size=size, line=line, shift=shift):
                            over, box = paint(kind, line, 4.5, size, shift, shift)
                            self.assertGreater(ink(over), 20)
                            x1, y1, x2, y2 = box
                            self.assertTrue(x1 >= 0 and y1 >= 0 and x2 <= size[0] and y2 <= size[1], box)

    def test_characters_appear_as_they_are_sung(self):
        for kind in LAYOUTS:
            with self.subTest(kind):
                amounts = [ink(paint(kind, LINES[0], t)[0]) for t in (1.4, 2.2, 3.0, 4.5)]
                self.assertEqual(amounts, sorted(amounts))
                self.assertGreater(amounts[-1], amounts[0] * 2)
                self.assertIsNone(paint(kind, LINES[0], .5)[1])
                self.assertIsNone(paint(kind, LINES[0], 5.5)[1])

    def test_word_times_are_followed(self):
        line = "時間慢慢"
        words = {(1.0, line): [dict(word="時間", start=1.0, end=1.2), dict(word="慢慢", start=4.0, end=4.4)]}
        for kind in LAYOUTS:
            with self.subTest(kind):
                held, whole = (ink(paint(kind, line, t, words=words)[0]) for t in (3.5, 4.7))
                self.assertLess(held, whole * .8)

    def test_the_cache_changes_nothing(self):
        for kind in LAYOUTS:
            cache = r.SubtitleLayerCache()
            for t in (1.5, 2.5, 2.5, 4.5):
                self.assertEqual(paint(kind, LINES[4], t, cache=cache)[0].tobytes(), paint(kind, LINES[4], t)[0].tobytes())

    def test_where_lines_are_divided(self):
        words = lambda row: "".join(u for _, u in row)
        self.assertEqual([words(p) for p in _phrases("琥珀酒，盪開 了")], ["琥珀酒", "盪開", "了"])
        self.assertEqual([[u for _, u in p] for p in _phrases("Don't let me go, stay")], [["Don't", "let", "me", "go"], ["stay"]])
        self.assertTrue(all(len(row) > 1 for row in _rows("一二三四五六七八", 7)))
        text = "琥珀酒，盪開了誰的愁"
        self.assertTrue(all(text[i] == u for row in _rows(text, 5) for i, u in row))

    def test_english_is_not_set_in_columns(self):
        plain, layout = (paint(kind, "Don't let me go tonight", 3.0)[0].tobytes() for kind in ("soft_fade", "vertical_poem"))
        self.assertEqual(plain, layout)

    def test_punctuation_alone_and_preview_without_lyrics(self):
        for kind in LAYOUTS:
            self.assertIsNotNone(paint(kind, "……", 3.0)[1])
            self.assertGreater(ink(paint(kind, LINES[0], 0.0, preview=True)[0]), 100)

    def test_menus_projects_and_styles_know_them(self):
        for key in (*LAYOUTS, "word_highlight"):
            label = SUB_EFFECT_KEY_TO_LABEL[key]
            self.assertIn(label, r.SUBTITLE_EFFECTS)
            self.assertEqual(normalize_subtitle_effect_key(json.loads(json.dumps(label))), key)
            self.assertIn(label, [p["subtitle_effect"] for p in r.BUILT_IN_PRESETS.values()])


if __name__ == "__main__":
    unittest.main()
