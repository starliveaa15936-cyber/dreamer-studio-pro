"""Openings in the colour of their pictures, with rain, snow or sparks in front."""

import colorsys
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PIL import Image

from core.cinematic import palette, weather
from core.cinematic.jobs import Song, look_key, parse_look, parse_mode
from core.cinematic.opener import opener
from core.cinematic.prelude import style_options
from core.video_reader import open_video


def quiet_report(*_):
    pass


class PreludeLookTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def pictures(self, *colours):
        paths = []
        for i, colour in enumerate(colours):
            pixels = np.full((180, 320, 3), 90, np.uint8)
            pixels[:90] = colour
            paths.append(self.root / f"{len(list(self.root.iterdir()))}_{i}.png")
            Image.fromarray(pixels).save(paths[-1])
        return paths

    def test_the_leading_colour_is_found(self):
        for colour in ((20, 70, 220), (20, 180, 60), (200, 30, 160), (230, 30, 20)):
            found = palette.accent(self.pictures(colour, colour))
            want, got = (colorsys.rgb_to_hsv(*c)[0] for c in (colour, found))
            self.assertLess(abs((want - got + .5) % 1 - .5), .03, colour)
            self.assertTrue(all(0 <= c <= 1 for c in found))
        self.assertIsNone(palette.accent(self.pictures((128, 128, 128), (240, 240, 236))))

    def test_faces_do_not_set_the_colour(self):
        found = palette.accent(self.pictures((224, 172, 138), (224, 172, 138), (30, 80, 200)))
        self.assertEqual(int(np.argmax(found)), 2)

    def test_every_colour_carries_light_letters_and_shows_on_black(self):
        for hue in range(0, 360, 5):
            for strength in (.25, .6, 1):
                colour = palette.usable(hue, strength)
                light = np.dot(colour, (.2126, .7152, .0722))
                self.assertTrue(.199 <= light <= .461, (hue, strength, light))
                columns = np.array(palette.tint(colour)).reshape(3, 3)
                np.testing.assert_allclose(columns.sum(axis=0), 1, atol=1e-6)  # Greys stay grey.

    def test_weather_comes_and_goes(self):
        for length in (1, 4, 20):
            self.assertEqual(weather.strength(0, length), 0)
            self.assertEqual(weather.strength(length, length), 0)
            self.assertEqual(weather.strength(length / 2, length), 1)

    def test_batch_modes(self):
        self.assertEqual(look_key(), "")
        mode = "classic" + look_key("picture", "rain") + ":1.00"
        self.assertEqual(parse_mode(mode), ("classic", 1.0))
        self.assertEqual(parse_look(mode), {"colour": "picture", "weather": "rain"})
        for plain in ("1.00", "op1:0.50"):
            self.assertEqual(parse_look(plain), {})
        for wrong in ("op1+hail:1.00", "op1+rain+snow:1.00"):
            with self.assertRaises(ValueError):
                parse_look(wrong)
        image = self.pictures((20, 70, 220))[0]
        song = Song(image, image, (image,))
        self.assertEqual(len({song.fingerprint(m) for m in ("classic:1.00", mode, "classic+rain:1.00")}), 3)

    def test_settings(self):
        plain = style_options({"prelude_style": "op1"}, "a.wav", 0)
        self.assertEqual(plain, style_options({"prelude_style": "op1", "prelude_colour": "style",
                                               "prelude_weather": "none"}, "a.wav", 0))
        for style in ("classic", "op1", "op2", "quiet"):
            cfg = {"prelude_style": style, "prelude_colour": "picture", "prelude_weather": "snow"}
            options = style_options(cfg, "a.wav", 0)
            self.assertEqual((options["colour"], options["weather"]), ("picture", "snow"))

    def frames(self, paths, style, at, **look):
        out = self.root / "out.mp4"
        opener(paths, "夜航", out, 90, 30, quiet_report, None, (320, 180), style, width=320, **look)
        with open_video(str(out), audio=False) as video:
            return [video.get_frame((n + .3) / 30).astype(np.float32) for n in at]

    def test_every_style_takes_the_colour_and_the_weather(self):
        paths = self.pictures((20, 70, 220), (30, 90, 200), (20, 60, 190))
        for style in ("classic", "op1", "op2", "quiet"):
            plain = self.frames(paths, style, (55, 89))
            blue = self.frames(paths, style, (55, 89), colour="picture")
            self.assertGreater(np.abs(blue[0] - plain[0]).mean(), .05 if style == "quiet" else 1, style)
            if style != "quiet":
                gain = (blue[0] - plain[0]).mean(axis=(0, 1))
                self.assertGreater(gain[2], gain[0], style)
            for kind in ("rain", "snow", "sparks") if style == "classic" else ("rain",):
                wet = self.frames(paths, style, (55, 89), weather=kind)
                self.assertGreater(np.abs(wet[0] - plain[0]).mean(), .1, (style, kind))
                self.assertLess(np.abs(wet[1] - plain[1]).mean(), 1, (style, kind))  # Gone before the MV.

    def test_weather_stays_off_the_film_bars(self):
        paths = self.pictures((20, 70, 220), (30, 90, 200))
        for kind in ("rain", "snow", "sparks"):
            wet = self.frames(paths, "op1", (45,), weather=kind)[0]
            self.assertLess(wet[:14].mean(), 2, kind)

    def test_unknown_looks_are_refused(self):
        paths = self.pictures((20, 70, 220))
        for look in ({"colour": "x"}, {"weather": "hail"}):
            with self.assertRaises(ValueError):
                opener(paths, "a", self.root / "a.mp4", 30, 30, quiet_report, **look)

    def test_batch_window_passes_the_look_on(self):
        from PyQt6.QtWidgets import QApplication
        from studio.cinematic_dialog import CinemaDialog
        type(self).app = QApplication.instance() or QApplication([])
        dialog = CinemaDialog()
        self.addCleanup(dialog.close)
        dialog.path.setText(str(self.root))
        with mock.patch.object(dialog, "poll"):
            dialog.start()
            self.assertEqual(dialog.key, "1.00")  # Finished songs are still recognised.
            dialog.busy(False)
            dialog.colour_box.setCurrentIndex(dialog.colour_box.findData("picture"))
            dialog.weather_box.setCurrentIndex(dialog.weather_box.findData("snow"))
            dialog.start()
        self.assertEqual(dialog.key, "classic+picture+snow:1.00")
        self.assertFalse(dialog.weather_box.isEnabled())
        self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
