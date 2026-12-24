"""The opening's camera follows the subject of each picture, found or pointed out."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PIL import Image, ImageDraw

from core.cinematic import subject as subjects
from core.cinematic.op_shots import OP1, OP2, TITLE, aimed, title_side
from core.cinematic.prelude import style_options
from core.cinematic.subject import CENTRE, Subject, crop_box, detect, in_crop, marks_from, picture_id, subject_of


def person(x, y, size=(1280, 720), skin=(250, 218, 196), r=80):
    im = Image.new("RGB", size, (60, 95, 130))
    d = ImageDraw.Draw(im)
    X, Y = x * size[0], y * size[1]
    d.rectangle((0, size[1] * .8, size[0], size[1]), fill=(40, 70, 60))
    d.ellipse((X - r * 2.2, Y + r * .9, X + r * 2.2, Y + r * 6), fill=(35, 40, 70))
    d.ellipse((X - r * 1.25, Y - r * 1.4, X + r * 1.25, Y + r * 1.3), fill=(45, 28, 30))
    d.ellipse((X - r * .9, Y - r, X + r * .9, Y + r * 1.1), fill=skin)
    for q in (-.38, .38):
        d.ellipse((X + q * r - r * .14, Y - r * .1, X + q * r + r * .14, Y + r * .2), fill=(20, 15, 25))
    return im


class SubjectTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "圖片"  # OpenCV itself cannot open such a path on Windows.
        self.root.mkdir()

    def save(self, image, name="a.png", **kw):
        path = self.root / name
        image.save(path, **kw)
        return path

    def test_finds_people_of_any_skin_tone(self):
        for colour_only in (False, True):
            for n, skin in enumerate(((250, 218, 196), (224, 172, 130), (141, 90, 60), (92, 58, 40))):
                for x in (.2, .5, .82):
                    path = self.save(person(x, .4, skin=skin), f"{colour_only}{n}{x}.png")
                    with mock.patch.object(subjects, "_known_face", return_value=None) if colour_only \
                            else mock.patch.object(subjects, "SIDE", subjects.SIDE):
                        found = detect(path)
                    self.assertLess(abs(found.x - x), .06, (colour_only, skin, x, found))
                    self.assertLess(abs(found.y - .4), .12, (colour_only, skin, x, found))

    def test_face_model_runs_and_its_absence_is_harmless(self):
        subjects._known_face(np.zeros((360, 640, 3), np.uint8))
        self.assertTrue(hasattr(subjects._detector, "net"))
        with mock.patch.object(subjects, "_detector", type("Empty", (), {})()), \
                mock.patch.object(subjects, "ART", self.root), self.assertLogs("core.cinematic.subject", "WARNING"):
            self.assertLess(abs(detect(self.save(person(.3, .4))).x - .3), .06)

    def test_nothing_to_find(self):
        for n, size in enumerate(((640, 360), (8, 8), (1, 900))):
            self.assertEqual(detect(self.save(Image.new("RGB", size, (9, 40, 90)), f"{n}.png")), CENTRE)

    def test_rotated_photo_is_measured_upright(self):
        exif = Image.Exif()
        exif[274] = 6
        path = self.save(person(.3, .4).transpose(Image.Transpose.ROTATE_90), "r.jpg", exif=exif, quality=95)
        self.assertLess(abs(detect(path).x - .3), .06)

    def test_marks_win_follow_moves_and_survive_bad_data(self):
        path = self.save(person(.2, .4))
        key = picture_id(path)
        self.assertEqual(subject_of(path, {key: [.7, .6]})[:2], (.7, .6))
        self.assertEqual(subject_of(path, {key: [.7, .6]}).trust, 1)
        moved = path.rename(self.root / "b.png")
        self.assertEqual(picture_id(moved), key)
        self.save(person(.8, .4), "b.png")
        self.assertNotEqual(picture_id(moved), key)
        self.assertEqual(marks_from({"a": [.1, .2], "b": [2, 0], "c": "x", "d": None, "e": [.1],
                                     "f": [float("nan"), 0]}), {"a": [.1, .2]})
        self.assertEqual(marks_from([1]), {})

    def test_crop_keeps_the_subject_of_a_tall_picture(self):
        face = Subject(.5, .1, .1, .9)
        left, top, right, bottom = crop_box(900, 1600, face)
        self.assertAlmostEqual((right - left) / (bottom - top), 16 / 9)
        self.assertLess(top, 160)
        self.assertTrue(0 < in_crop(900, 1600, face).y < .6)
        self.assertAlmostEqual(crop_box(900, 1600, CENTRE)[1], (1600 - 900 * 9 / 16) / 2)
        self.assertEqual(crop_box(1920, 1080, face), (0, 0, 1920, 1080))

    def test_every_shot_shows_the_subject_and_stays_in_the_picture(self):
        for shots in (OP1, OP2):
            for x in (.05, .3, .5, .72, .95):
                for y in (.15, .45, .85):
                    for size, trust in ((.1, .95), (.4, .95), (.3, .5), (.22, 1)):
                        who = Subject(x, y, size, trust)
                        side = title_side(who)
                        for shot in shots:
                            for cx, cy, zoom, _ in aimed(shot, who, side)[2:4]:
                                self.assertTrue(0 < zoom <= 1)
                                for centre, full, at in ((cx, 480, x), (cy, 270, y)):
                                    self.assertGreaterEqual(centre / full - zoom / 2, -1e-9)
                                    self.assertLessEqual(centre / full + zoom / 2, 1 + 1e-9)
                                    self.assertLessEqual(abs(at - centre / full), zoom / 2 + 1e-9)

    def test_name_and_subject_take_different_halves(self):
        for y, side in ((.3, 1), (.5, 1), (.75, -1)):
            who = Subject(.5, y, .2, .95)
            self.assertEqual(title_side(who), side)
            last = aimed(OP2[-1], who, side)
            self.assertGreaterEqual(OP2[-1].start, TITLE)
            self.assertLess(side * (y - last.final[1] / 270) / last.final[2], -.05)
        self.assertEqual(title_side(CENTRE), 0)

    def test_settings_reach_the_renderer(self):
        cfg = {"prelude_style": "op1", "prelude_marks": {"k": [.1, .2], "bad": 3}}
        self.assertEqual(style_options(cfg, "a.wav", 0)["marks"], {"k": [.1, .2]})
        self.assertEqual(style_options({}, "a.wav", 0), {"style": "classic", "audio": "a.wav", "start": 0})

    def test_dialog_marks_and_restores(self):
        from PyQt6 import sip
        from PyQt6.QtCore import QPoint, Qt
        from PyQt6.QtTest import QTest
        from PyQt6.QtWidgets import QApplication
        from studio.subject_dialog import SubjectDialog
        app = type(self).app = QApplication.instance() or QApplication([])
        broken = self.root / "c.png"
        broken.write_bytes(b"no picture")
        paths = [self.save(person(.2, .4)), self.save(person(.8, .4), "b.png"), broken]
        given = {}
        dialog = SubjectDialog(None, paths, given)
        self.addCleanup(sip.delete, dialog)
        dialog.show()
        for _ in range(10):
            app.processEvents()
        self.assertIn("自動", dialog.list.item(1).text())
        self.assertIn("無法讀取", dialog.list.item(2).text())
        area = dialog.view.area()
        spot = QPoint(round(area.x() + .75 * area.width()), round(area.y() + .5 * area.height()))
        QTest.mouseClick(dialog.view, Qt.MouseButton.LeftButton, pos=spot)
        mark = dialog.marks[picture_id(paths[0])]
        self.assertLess(abs(mark[0] - .75) + abs(mark[1] - .5), .02)
        QTest.keyClick(dialog.view, Qt.Key.Key_Left)
        self.assertAlmostEqual(dialog.marks[picture_id(paths[0])][0], mark[0] - .01, places=3)
        self.assertIn("手動", dialog.list.item(0).text())
        self.assertEqual(given, {})  # Nothing changes before 「套用」.
        dialog.auto.click()
        self.assertEqual(dialog.marks, {})
        dialog.list.setCurrentRow(2)
        self.assertFalse(dialog.view.isEnabled())
        dialog.reject()


if __name__ == "__main__":
    unittest.main()
