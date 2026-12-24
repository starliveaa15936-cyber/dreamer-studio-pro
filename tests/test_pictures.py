"""Pictures of styles and choices (core/thumbs.py, studio/pictures.py) and the first steps of an empty project."""
import os
import subprocess
import sys
import tempfile
import unittest
import wave
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from core import thumbs
from core.shot_effects import CAMERAS
from mv_renderer import BG_MOTION_STYLES, BUILT_IN_PRESETS, STORYBOARD_TRANSITIONS, SUBTITLE_EFFECTS
from studio_app import DreamerStudioWindow


def picture_file(folder, name, color):
    path = os.path.join(folder, name)
    image = Image.new("RGB", (640, 360), color)
    image.paste((255, 255, 255), (60, 40, 200, 140))
    image.save(path)
    return path


class Pictures(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.folder.cleanup)
        cls.red = picture_file(cls.folder.name, "red.png", (200, 40, 40))
        cls.blue = picture_file(cls.folder.name, "blue.png", (40, 40, 200))
        cls.w = DreamerStudioWindow(prompt_session=False)
        cls.addClassCleanup(cls.w.deleteLater)
        cls.addClassCleanup(lambda: cls.w.pictures.pool.waitForDone())
        cls.addClassCleanup(cls.w.pictures.stop)

    def wait(self):
        for _ in range(400):
            QTest.qWait(10)
            if not self.w.pictures.wanted:
                return
        self.fail("pictures were not made")

    def test_a_style_picture_matches_what_applying_the_style_does(self):
        w = self.w
        for keep in (True, False):
            for name, preset in BUILT_IN_PRESETS.items():
                with self.subTest(name, keep=keep):
                    w.sw_preset_keep_layout.setChecked(keep)
                    promised = thumbs.styled(w._collect_settings_dict(), preset, keep)
                    w.apply_builtin_preset(name)
                    got = w._collect_settings_dict()
                    names = [k for k in thumbs.LOOK if "offset" not in k]
                    self.assertEqual({k: promised[k] for k in names}, {k: got[k] for k in names})
                    self.assertEqual(thumbs.look_key(promised), thumbs.look_key(got))
        w.sw_preset_keep_layout.setChecked(True)

    def test_every_choice_has_a_picture_of_its_own(self):
        image = thumbs.picture(self.red)
        groups = [[thumbs.transition_frames(k, image, thumbs.picture(self.blue)) for k in STORYBOARD_TRANSITIONS + ["cut"]],
                  [thumbs.subtitle_frames(k, image) for k in SUBTITLE_EFFECTS],
                  [thumbs.camera_frames(k, image) for k in BG_MOTION_STYLES], [thumbs.camera_frames(k, image) for k in CAMERAS if k]]
        for made in groups:
            self.assertEqual(len({still.tobytes() for still, _ in made}), len(made))
            for still, frames in made:
                self.assertTrue(all(f.size == thumbs.SMALL and f.mode == "RGB" for f in (still, *frames)))
        self.assertGreater(set(thumbs.MOVES), set())
        self.assertEqual(set(thumbs.MOVES), set(BG_MOTION_STYLES))

    def test_unreadable_pictures_fall_back_to_the_backdrop(self):
        broken = os.path.join(self.folder.name, "broken.png")
        with open(broken, "w") as f:
            f.write("no picture")
        self.assertEqual(thumbs.picture(broken).tobytes(), thumbs.picture("").tobytes())
        style = thumbs.styled(self.w._collect_settings_dict(), next(iter(BUILT_IN_PRESETS.values())), True)
        thumbs.style_picture(style, broken, broken, "歌")

    def test_style_cards_follow_the_project_and_are_kept(self):
        w, grid = self.w, self.w.style_grid
        w._on_visual_selected(self.red)
        grid.refresh()
        self.wait()
        before = {n: c.image for n, c in grid.cards.items()}
        self.assertTrue(all(before.values()))
        grid.refresh()
        self.assertFalse(w.pictures.wanted, "unchanged pictures are not made again")
        w._on_visual_selected(self.blue)
        grid.refresh()
        self.wait()
        self.assertTrue(all(c.image is not before[n] for n, c in grid.cards.items()))
        w._on_visual_selected(self.red)
        w.cb_color.setCurrentIndex(0)
        grid.refresh()
        self.assertFalse(w.pictures.wanted, "earlier pictures are remembered")
        self.assertTrue(all(grid.cards[n].image is before[n] for n in before))

    def test_the_style_in_use_is_marked(self):
        w, grid = self.w, self.w.style_grid
        name = list(BUILT_IN_PRESETS)[4]
        w.apply_builtin_preset(name)
        grid.refresh()
        self.assertTrue(grid.cards[name].in_use)
        w.sl_dim.setValue(w.sl_dim.value() + 9)
        grid.refresh()
        self.assertFalse(any(c.in_use for c in grid.cards.values()))
        self.wait()

    def test_menus_get_pictures_when_opened(self):
        w = self.w
        w._on_visual_selected(self.red)
        clip = w.video_lane.inspector
        for combo in (w.cb_storyboard_transition, w.cb_sub_effect, w.cb_bg_motion, clip.transition, clip.camera):
            pictures, value = combo.itemDelegate().pictures, combo.currentIndex()
            pictures.open()
            self.wait()
            self.assertTrue(all(pictures.picture(i, False) for i in range(combo.count())))
            self.assertIsNot(pictures.picture(0, True), pictures.picture(0, False))
            combo.closed.emit()
            self.assertFalse(pictures.timer.isActive())
            self.assertEqual(combo.currentIndex(), value)
            self.assertTrue(all(combo.itemIcon(i).isNull() for i in range(combo.count())), "the closed list stays plain text")

    def test_a_picture_that_is_finished_after_the_window_is_gone(self):
        """An error in the background thread would end the program without a message."""
        code = (
            "import threading\n"
            "from PyQt6 import sip\n"
            "from PyQt6.QtCore import QCoreApplication\n"
            "from PIL import Image\n"
            "from studio.pictures import PictureStore\n"
            "app, started, go = QCoreApplication([]), threading.Event(), threading.Event()\n"
            "store = PictureStore()\n"
            "pool = store.pool\n"
            "pool.setParent(None)\n"
            "store.ask('k', lambda: (started.set(), go.wait(10), Image.new('RGB', (4, 4)))[2])\n"
            "assert started.wait(10)\n"
            "sip.delete(store)\n"
            "go.set()\n"
            "assert pool.waitForDone(10000)\n"
            "print('alive')\n")
        done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60,
                              cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        self.assertIn("alive", done.stdout, done.stderr)

    def test_no_pictures_are_made_during_playback(self):
        w = self.w
        player, w.audio_player.is_playing = w.audio_player, True
        try:
            w.cb_color.setCurrentIndex((w.cb_color.currentIndex() + 1) % w.cb_color.count())
            w.ent_song_title.setText("播放中")
            w.style_grid.refresh()
            self.assertFalse(w.pictures.wanted)
        finally:
            player.is_playing = False


class FirstSteps(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.folder.cleanup)
        cls.pictures = [picture_file(cls.folder.name, f"{i}.png", (i * 60, 90, 40)) for i in range(3)]
        cls.song = os.path.join(cls.folder.name, "song.wav")
        with wave.open(cls.song, "wb") as f:
            f.setparams((1, 2, 8000, 0, "NONE", ""))
            f.writeframes(b"\0\1" * 8000 * 12)
        cls.words = os.path.join(cls.folder.name, "words.txt")
        with open(cls.words, "w", encoding="utf-8") as f:
            f.write("第一句\n第二句")
        cls.w = DreamerStudioWindow(prompt_session=False)
        cls.addClassCleanup(cls.w.deleteLater)
        cls.addClassCleanup(lambda: cls.w.media_bin.pool.waitForDone())

    def setUp(self):
        self.w.start_new_workspace(confirm=False, persist=False)

    def guided(self):
        shown = self.w.guide.isVisibleTo(self.w)
        self.assertNotEqual(shown, self.w.vertical_split.isVisibleTo(self.w))
        self.assertNotEqual(shown, self.w.btn_go_export.isVisibleTo(self.w))
        return shown

    def test_three_steps_lead_to_the_editor(self):
        w, g = self.w, self.w.guide
        self.assertTrue(self.guided())
        self.assertEqual([c.mark.done for c in (g.music, g.picture, g.lyrics)], [False] * 3)
        g.take([self.song])
        self.assertTrue(g.music.mark.done)
        self.assertEqual(g.picture.button.property("variant"), "primary")
        g.take([self.pictures[0]])
        self.assertEqual(w.ent_visual.text(), self.pictures[0])
        self.assertTrue(self.guided())
        self.assertIn("不加歌詞", g.skip.text())
        g.take([self.words])
        self.assertFalse(self.guided())
        self.assertIs(w.left_stack.currentWidget(), w._left_pages["歌詞"])
        self.assertEqual(w.txt_lyrics.toPlainText(), "第一句\n第二句")

    def test_several_pictures_become_shots_in_any_order(self):
        w = self.w
        w.guide.take(self.pictures)
        self.assertEqual([it["path"] for it in w.storyboard_items], self.pictures)
        self.assertIn("3", w.guide.picture.detail.text())
        w.guide.take([self.song])
        self.assertEqual(len(w.storyboard_schedule), 3)
        w.guide.take([self.pictures[1]])
        self.assertEqual((w.storyboard_items, w.ent_visual.text()), ([], self.pictures[1]))

    def test_a_whole_folder_can_be_dropped(self):
        self.w.guide.take([self.folder.name])
        self.assertFalse(self.guided())
        self.assertEqual(len(self.w.storyboard_items), 3)

    def test_pasted_lyrics_can_be_undone(self):
        w = self.w
        with patch("studio.start_guide.QInputDialog.getMultiLineText", return_value=("一\n二\n", True)):
            w.guide.lyrics.button.click()
        self.assertTrue(w.guide.lyrics.mark.done)
        w.perform_undo()
        self.assertFalse(w.guide.lyrics.mark.done)

    def test_other_ways_into_the_editor(self):
        w = self.w
        for go in (w.guide.skip.click, lambda: w._show_left("風格"), lambda: w._switch_tab("music"),
                   lambda: w.reveal(w.ent_audio)):
            w.show_guide(True)
            self.assertTrue(self.guided())
            go()
            self.assertFalse(self.guided())

    def test_only_an_empty_project_is_guided(self):
        w = self.w
        w.load_session_state(dict(audio_path=self.song))  # Without pictures or lyrics it is still somebody's work.
        self.assertFalse(self.guided())
        w.start_new_workspace(confirm=False, persist=False)
        self.assertTrue(self.guided())
        w.load_session_state(dict(media_paths=self.pictures))
        self.assertFalse(self.guided())


if __name__ == "__main__":
    unittest.main()
