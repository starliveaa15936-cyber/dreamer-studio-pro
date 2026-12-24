"""The quiet opening: slow dissolves, the name beside the subject, then straight into the MV."""

import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from core.cinematic import quiet
from core.cinematic.prelude import apply_external, dissolves, images_for, return_fade_frames, style_options
from core.cinematic.subject import CENTRE, Subject
from core.video_reader import open_video
from tests.test_output_integrity import ffmpeg
from tests.test_subject import person


class QuietTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def pictures(self, *spots):
        paths = []
        for i, x in enumerate(spots):
            paths.append(self.root / f"{i}.png")
            person(x, .45, r=60).save(paths[-1])
        return paths

    def test_plan_fits_every_length_and_ends_on_the_first_picture(self):
        for seconds in (.03, 1, 5.9, 6, 9, 12, 20, 40, 90):
            for pictures in (1, 2, 5, 20):
                starts, picks = quiet.plan(seconds, pictures)
                self.assertEqual(len(starts), len(picks))
                self.assertEqual((starts[0], picks[-1]), (0, 0))
                self.assertTrue(all(b - a >= 1 for a, b in zip(starts, starts[1:] + [seconds])) or seconds < 6)
                self.assertTrue(all(0 <= p < pictures for p in picks))
                self.assertFalse(pictures > 1 and any(a == b for a, b in zip(picks, picks[1:])), (seconds, picks))
                if seconds >= 6:
                    self.assertGreaterEqual(seconds - starts[-1], 4)

    def test_moves_stay_inside_the_picture_and_on_the_subject(self):
        for x in (.05, .4, .5, .9):
            for y in (.1, .5, .9):
                for size, trust in ((.08, .95), (.5, .95), (.3, .4)):
                    for number in (0, 1):
                        for cx, cy, zoom in quiet.moves(number, Subject(x, y, size, trust)):
                            for centre, at in ((cx, x), (cy, y)):
                                self.assertTrue(zoom / 2 - 1e-9 <= centre <= 1 - zoom / 2 + 1e-9)
                                self.assertLessEqual(abs(centre - at), zoom / 2)

    def test_name_keeps_clear_of_the_face(self):
        for x in (.1, .3, .5, .7, .9):
            for y in (.3, .5, .7):
                who = Subject(x, y, .22, .95)
                left, top, right, bottom = quiet.place(who)
                self.assertTrue(0 < left < right < 1 and 0 < top < bottom < 1)
                aside = left > x + .2 * who.size or right < x - .2 * who.size
                above_or_below = top > y + .5 * who.size or bottom < y - .5 * who.size
                self.assertTrue(aside or above_or_below, (x, y))
        self.assertEqual(quiet.place(CENTRE)[0] + quiet.place(CENTRE)[2], 1)

    def test_names_of_all_kinds_stay_in_their_box(self):
        for name in ("夜", "海邊的最後一班車", "The Last Train by the Sea", "長" * 40, "  "):
            for credit in ("", "演唱 某某　詞曲 某某", "名" * 80):
                for box in ((.45, .28, .94, .76), (.1, .7, .9, .95)):
                    ink, order = quiet.lettering(name, credit, box, 640, 360)
                    rows, columns = np.nonzero(ink[:, :, 0] > 40)
                    self.assertGreater(len(rows), 0)
                    self.assertGreaterEqual(columns.min(), box[0] * 640 - 4, (name, credit))
                    self.assertLessEqual(columns.max(), box[2] * 640 + 4, (name, credit))
                    self.assertGreaterEqual(rows.min(), box[1] * 360 - 6, (name, credit))
                    self.assertLessEqual(rows.max(), box[3] * 360 + 6, (name, credit))
                    self.assertEqual(order.shape, (360, 640, 2))
        with self.assertRaises(ValueError):
            quiet.lettering("長" * 121, "", (.1, .1, .9, .9), 640, 360)

    def test_name_appears_and_is_gone_before_the_mv(self):
        paths = self.pictures(.25, .7)
        frames = {}
        for name in ("夜航", "晨"):
            render, ctx = quiet.create_renderer(paths, name, "", 8, 320)
            frames[name] = [np.frombuffer(render(t), np.uint8).reshape(180, 320, 3).astype(np.float32)
                            for t in (0, 2, 6.4, 8)]
            self.assertEqual(ctx.error, "GL_NO_ERROR")
            ctx.release()
        change = [np.abs(a - b).mean() for a, b in zip(*frames.values())]
        self.assertGreater(change[2], .3)
        for i in (0, 1, 3):
            self.assertLess(change[i], .01)
        self.assertLess(frames["夜航"][0].mean(), 3)  # Comes up from black.
        first = np.asarray(Image.open(paths[0]).resize((320, 180), Image.Resampling.LANCZOS), np.float32)
        middle = np.s_[50:130, 80:240]  # The corners are a little darker.
        self.assertLess(np.abs(frames["夜航"][3][middle] - first[middle]).mean(), 9)

    def test_settings(self):
        cfg = {"prelude_style": "quiet", "prelude_credit": "演唱 某某", "prelude_gap": 1.0}
        self.assertEqual(style_options(cfg, "a.wav", 3), {"style": "quiet", "marks": {}, "credit": "演唱 某某"})
        self.assertTrue(dissolves(cfg))
        self.assertFalse(dissolves({}))
        self.assertEqual(return_fade_frames(cfg, 30), 27)
        self.assertEqual(return_fade_frames(dict(cfg, prelude_gap=0), 30), 0)
        self.pictures(*[.5] * 22)
        self.assertEqual(len(images_for(dict(cfg, prelude_dir=str(self.root)), "", "")), 20)

    def test_external_renderers_dissolve_too(self):
        self.pictures(.3)
        song, out = str(self.root / "a.wav"), str(self.root / "out.mp4")
        ffmpeg("-f", "lavfi", "-i", "sine=220:d=5", song)
        ffmpeg("-f", "lavfi", "-i", "color=c=0x20C040:s=320x180:r=30:d=5", "-i", song, "-pix_fmt", "yuv420p", out)
        cfg = {"enable_prelude": True, "prelude_style": "quiet", "prelude_dir": str(self.root), "fps": 30,
               "width": 320, "height": 180}
        apply_external(out, cfg, song, "", "夜航", [(3, 4, "a")], 0, 5, lambda *_: None, None)
        with open_video(out, audio=False) as video:
            at = [video.get_frame((n + .3) / 30).astype(np.float32) for n in (59, 73, 95)]
        self.assertLess(np.abs(at[2] - (32, 192, 64)).mean(), 6)  # The MV alone.
        self.assertGreater(np.abs(at[0] - at[2]).mean(), 20)
        half = (15 / 28)
        self.assertLess(np.abs(at[1] - (at[0] * (1 - half) + at[2] * half)).mean(), 6)


if __name__ == "__main__":
    unittest.main()
