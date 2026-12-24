"""One check for each fault confirmed in the audit of December 2026."""

import json
import os
import subprocess
import tempfile
import threading
import time
import unittest
import wave
import zipfile
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import imageio_ffmpeg
import numpy as np
from PIL import Image
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QMessageBox

from core.cinematic import anime, prelude, weather
from core.still import flat, open_still

RED, BLUE = (220, 30, 30), (30, 30, 220)


def sideways_photo(path):
    """Stored lying down, red on the left, with a note to turn it: upright, red is at the top."""
    pixels = np.zeros((90, 160, 3), np.uint8)
    pixels[:, :80], pixels[:, 80:] = RED, BLUE
    note = Image.Exif()
    note[274] = 6
    Image.fromarray(pixels).save(path, exif=note, quality=95)


def see_through(path):
    """Grey in the middle of a transparent picture that hides green underneath."""
    pixels = np.zeros((90, 160, 4), np.uint8)
    pixels[..., 1] = 255
    pixels[30:60, 60:100] = (170, 170, 170, 255)
    Image.fromarray(pixels).save(path)


class Pictures(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.photo, self.clear = str(self.root / "phone.jpg"), str(self.root / "clear.png")
        sideways_photo(self.photo)
        see_through(self.clear)

    def test_a_photo_stands_upright(self):
        picture = open_still(self.photo)
        self.assertEqual(picture.size, (90, 160))
        self.assertGreater(picture.getpixel((45, 10))[0], 200)
        self.assertGreater(picture.getpixel((45, 150))[2], 200)

    def test_transparent_parts_are_black(self):
        picture = open_still(self.clear)
        self.assertEqual((picture.getpixel((2, 2)), picture.getpixel((80, 45))), ((0, 0, 0), (170, 170, 170)))
        half = Image.new("RGBA", (4, 4), (200, 100, 0, 128))
        self.assertEqual(flat(half).getpixel((0, 0)), (100, 50, 0))
        self.assertEqual(open_still(self.photo, 40).mode, "RGB")

    def test_hidden_colour_is_not_taken_as_the_accent(self):
        from core.cinematic.palette import accent
        solid = self.root / "solid.png"
        open_still(self.clear).save(solid)
        self.assertEqual(accent([Path(self.clear)]), accent([solid]))

    def test_the_fast_way_matches(self):
        from lyrics_aligner import _flatten_filters
        self.assertEqual(_flatten_filters(self.photo), [])
        raw = subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-i", self.clear, "-vf",
                              ",".join(_flatten_filters(self.clear) + ["format=rgb24"]), "-f", "rawvideo", "-"],
                             capture_output=True, check=True).stdout
        frame = np.frombuffer(raw, np.uint8).reshape(90, 160, 3)
        self.assertLess(np.abs(frame.astype(int) - np.asarray(open_still(self.clear))).max(), 3)


class Opening(unittest.TestCase):
    def test_the_fill_between_shots_is_not_a_picture_of_the_opening(self):
        with tempfile.TemporaryDirectory() as folder:
            shots = []
            for name in ("background", "shot"):
                shots.append(dict(path=os.path.join(folder, name + ".png"), fill=name == "background"))
                Image.new("RGB", (8, 8)).save(shots[-1]["path"])
            found = prelude.images_for({"storyboard_items": shots}, os.path.join(folder, "song.wav"), "")
            self.assertEqual([p.name for p in found], ["shot.png"])

    def test_messages_name_a_place_that_exists(self):
        for cfg in ({"prelude_dir": "no such folder"}, {}):
            with self.assertRaisesRegex(ValueError, "元素 → 電影前奏"):
                prelude.images_for(cfg, "nowhere/song.wav", "")

    def test_titles_that_cannot_be_drawn_are_refused_early(self):
        for style, good, bad in (("classic", "歌" * 39, "歌" * 45), ("op1", "歌" * 120, "歌" * 121), ("quiet", "歌" * 120, "歌" * 121)):
            prelude.check_title({"prelude_style": style}, good)
            with self.assertRaises(ValueError, msg=style):
                prelude.check_title({"prelude_style": style}, bad)
        prelude.check_title({}, "榜首")

    def test_weather_follows_the_bars_of_the_second_op(self):
        hit = anime.IMPACTS[5]
        self.assertAlmostEqual(weather.bars("op2", hit), .07)
        self.assertAlmostEqual(weather.bars("op2", hit - .02), .052, places=3)
        self.assertEqual(weather.bars("op2", 28), 0)


class Window(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(folder.cleanup)
        cls.root = Path(folder.name)
        env = mock.patch.dict(os.environ, DREAMER_CONFIG_DIR=folder.name)
        env.start()
        cls.addClassCleanup(env.stop)
        cls.audio = str(cls.root / "song.wav")
        with wave.open(cls.audio, "wb") as f:
            f.setnchannels(1)
            f.setsampwidth(2)
            f.setframerate(22050)
            f.writeframes((np.sin(np.arange(22050 * 60) * .06) * 8000).astype(np.int16).tobytes())
        cls.picture, cls.photo = str(cls.root / "plain.png"), str(cls.root / "phone.jpg")
        Image.new("RGB", (320, 180), (90, 120, 150)).save(cls.picture)
        sideways_photo(cls.photo)
        import studio_app
        cls.w = w = studio_app.DreamerStudioWindow(prompt_session=False)
        w.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        w.resize(1366, 768)
        w.show()
        w.ent_output_dir.setText(folder.name)
        cls.addClassCleanup(w.deleteLater)

    def setUp(self):
        w = self.w
        w.ent_audio.setText(self.audio)
        w.load_audio_cache(self.audio)
        w.ent_visual.setText(self.picture)
        w.load_visual_cache(self.picture)
        w.ent_song_title.setText("測試")
        w._restore_trim(("00:00.0", "", False))
        w.set_preview_mode("main")
        w.show_guide(False)
        self.addCleanup(w.export_dialog.hide)
        self.addCleanup(w.sw_prelude.setChecked, False)

    def wait(self, done, seconds=40):
        end = time.monotonic() + seconds
        while not done() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(.01)
        self.assertTrue(done())

    def session(self):
        import studio.project_mixin as project
        file = str(self.root / "session.json")
        patch = mock.patch.object(project, "SESSION_FILE", file)
        patch.start()
        self.addCleanup(patch.stop)
        return file

    def test_reopening_keeps_what_belongs_to_the_song(self):
        w, file = self.w, self.session()
        paths = {}
        for key, field in (("short_visual_path", w.ent_short_visual), ("intro_video_path", w.ent_intro_video),
                           ("outro_video_path", w.ent_outro_video)):
            paths[key] = str(self.root / key)
            field.setText(paths[key])
        w.audio_mix_cfg["curves"]["master"] = [[0, 0], [10, -12]]
        w.save_session_state()
        w.start_new_workspace(confirm=False, persist=False)
        self.assertEqual((w.ent_short_visual.text(), w.ent_intro_video.text(), w.ent_outro_video.text()), ("", "", ""))
        self.assertFalse(w.audio_mix_cfg["curves"].get("master"))
        w.load_session_state(json.loads(Path(file).read_text(encoding="utf8")))
        self.assertEqual(w.audio_mix_cfg["curves"]["master"], [[0, 0], [10, -12]])
        self.assertEqual((w.ent_short_visual.text(), w.ent_intro_video.text(), w.ent_outro_video.text()), tuple(paths.values()))
        self.assertFalse(w._suppress_ui_events)

    def test_filling_in_a_song_stays_quiet(self):
        w = self.w
        w._suppress_ui_events = True
        try:
            w._restore_song_settings({"audio_mix": w.audio_mix_cfg})
            self.assertTrue(w._suppress_ui_events)
        finally:
            w._suppress_ui_events = False

    def test_older_projects_keep_the_values_of_their_settings(self):
        w = self.w
        w.ent_intro_video.setText("from settings.mp4")
        w._restore_song_settings({"audio_path": self.audio})
        self.assertEqual(w.ent_intro_video.text(), "from settings.mp4")
        w.ent_intro_video.clear()

    def test_the_preview_shows_a_photo_upright(self):
        self.w.load_visual_cache(self.photo)
        self.assertEqual(self.w.cached_bg_orig.size, (90, 160))

    def test_the_mv_shows_a_photo_upright(self):
        from core.render_engine import _build_frame_renderer
        cfg = dict(self.w._collect_render_style_cfg(), enable_gpu=False, bg_motion="still", bg_blur=0, bg_dim=0,
                   enable_vignette=False, enable_scrim=False, enable_cd=False, enable_wave=False, enable_pb=False,
                   enable_intro_card=False, storyboard_items=[], storyboard_paths=[])
        made = _build_frame_renderer(np.zeros(44100, np.float32), 22050, 2.0, self.photo, "", "t", [], {}, cfg, 1 / 30,
                                     lambda: False)
        frame = np.asarray((made[0] if isinstance(made, tuple) else made)(1.0))
        middle = frame.shape[1] // 2
        self.assertGreater(int(frame[40, middle, 0]), 180)
        self.assertGreater(int(frame[-40, middle, 2]), 180)

    def test_a_panel_dragged_shut_can_be_brought_back(self):
        w = self.w
        for index, button in ((0, w.btn_show_left), (2, w.btn_show_settings)):
            w.columns.setSizes([308, 740, 304])
            w._sync_panel_buttons()
            self.assertTrue(button.isHidden())
            w.columns.moveSplitter(w.columns.width() if index else 0, index or 1)
            self.assertEqual(w.columns.sizes()[index], 0)
            self.assertFalse(button.isHidden())
            button.click()
            self.assertGreater(w.columns.sizes()[index], 200)
            self.assertTrue(button.isHidden())

    def test_one_canvas_at_a_time_and_it_can_be_cancelled(self):
        w, started = self.w, []

        def slow(cancel_check, output_path, **_):
            started.append(output_path)
            Path(output_path).write_bytes(b"half")
            while not cancel_check():
                time.sleep(.01)
            raise InterruptedError

        with mock.patch("core.render_engine.export_spotify_canvas", slow):
            w._export_spotify_canvas_action()
            w._export_spotify_canvas_action()
            self.wait(lambda: started)
            self.assertTrue(w.is_rendering and not w.export_dialog.canvas.isEnabled())
            w.cancel_render_event.set()
            self.wait(lambda: not w.is_rendering)
        self.assertEqual(len(started), 1)
        self.assertEqual(list(self.root.glob("*canvas*")), [])

    def test_the_export_window_moves_out_of_the_way(self):
        w = self.w
        w.open_export()
        w._execute_preflight_jump("setting", "sl_dim")
        self.assertFalse(w.export_dialog.isVisible())

    def test_fast_burn_makes_only_what_is_chosen(self):
        w = self.w
        w.open_export(advanced=True)
        w.sw_export_main.setChecked(False)
        w.sw_dual_short.setChecked(False)
        self.assertFalse(w.btn_fast_burn.isEnabled())
        w.sw_dual_short.setChecked(True)
        self.addCleanup(w.sw_export_main.setChecked, True)
        self.addCleanup(w.sw_dual_short.setChecked, False)
        self.assertTrue(w.btn_fast_burn.isEnabled())
        w.txt_lyrics.setPlainText("00:01.00, 第一句\n00:03.00, 第二句")
        w.ent_short_start.setText("00:00")
        w.ent_short_end.setText("00:05")
        done = []
        w._signals.renderDone.connect(lambda title, files: done.append((title, files)))
        with mock.patch.object(w, "_run_preflight_and_confirm", return_value="proceed") as check, \
                mock.patch.object(w, "_on_render_done"), \
                mock.patch.object(QMessageBox, "critical") as failed, mock.patch.object(QMessageBox, "information"), \
                mock.patch.object(QMessageBox, "exec", return_value=0), mock.patch("os.startfile", create=True), \
                mock.patch("subprocess.Popen", wraps=subprocess.Popen):
            w.btn_fast_burn.click()
            self.wait(lambda: not w.is_rendering, 60)
        failed.assert_not_called()
        self.assertEqual((check.call_args.kwargs["include_main"], check.call_args.kwargs["include_short"]), (False, True))
        title, files = done[0]
        self.assertEqual((title, len(files)), ("短片極速直壓完成", 1))
        self.assertGreater(os.path.getsize(files[0]), 1000)
        self.assertEqual(list(self.root.glob("測試_fastsub.mp4")), [])

    def drawn(self, name, **state):
        import studio.preview_mixin as preview
        calls, draw = [], getattr(preview, name)

        def spy(*args, **kwargs):
            calls.append(kwargs)
            return draw(*args, **kwargs)

        with mock.patch.object(preview, name, spy):
            for key, value in state.items():
                setattr(self.w, key, value)
            self.w.update_live_preview()
            end = time.monotonic() + .4
            while time.monotonic() < end:
                self.app.processEvents()
                time.sleep(.01)
        return calls

    def test_the_short_preview_shows_the_words_of_the_short(self):
        w = self.w
        w.sw_remotion_renderer.setChecked(False)
        w.sw_short_remotion.setChecked(False)
        w.sw_poster_overlay.setChecked(True)
        self.addCleanup(w.sw_poster_overlay.setChecked, False)
        w.ent_poster_brand_left.setText("主片字")
        w.ent_short_brand_left.setText("短片字")
        w.set_preview_mode("short")
        self.assertEqual(self.drawn("draw_editorial_poster_on_overlay")[-1]["brand_left"], "短片字")
        w.ent_short_brand_left.clear()
        self.assertEqual(w._poster_texts(True)[1], "主片字")

    def test_a_style_moves_the_short_wave_back(self):
        from mv_renderer import BUILT_IN_PRESETS
        w = self.w
        moved = next(k for k, v in BUILT_IN_PRESETS.items() if v.get("short_wave_offset_y_val"))
        plain = next(k for k, v in BUILT_IN_PRESETS.items() if "short_wave_offset_y_val" not in v)
        w.apply_builtin_preset(moved, force_full=True)
        self.assertEqual(w.sl_short_wave_y.value(), w.short_wave_offset_y_val)
        self.assertNotEqual(w.short_wave_offset_y_val, 0)
        w.apply_builtin_preset(plain, force_full=True)
        self.assertEqual((w.sl_short_wave_y.value(), w.short_wave_offset_y_val), (0, 0))

    def test_the_choice_of_short_is_only_there_with_the_shorts(self):
        w = self.w
        w.extra_short_clips = [{"start": 5, "end": 15}, {"start": 20, "end": 30}]
        self.addCleanup(setattr, w, "extra_short_clips", [])
        w.sw_dual_short.setChecked(True)
        self.addCleanup(w.sw_dual_short.setChecked, False)
        w.set_preview_mode("short")
        self.assertFalse(w.cb_mon_short_slot.isHidden())
        w.set_preview_mode("main")
        self.assertTrue(w.cb_mon_short_slot.isHidden())

    def test_only_shorts_ask_to_subscribe(self):
        w = self.w
        w.sw_short_cta.setChecked(True)
        self.addCleanup(w.sw_short_cta.setChecked, False)
        aspect = w.cb_aspect.currentText()
        self.addCleanup(w.cb_aspect.setCurrentText, aspect)
        w.cb_aspect.setCurrentIndex(next(i for i in range(w.cb_aspect.count()) if "9:16" in w.cb_aspect.itemText(i)))
        self.assertEqual(self.drawn("draw_short_cta_on_overlay"), [])
        cfg = w._collect_render_style_cfg()
        self.assertFalse(cfg["enable_short_cta"])
        spec = w._build_short_job_spec(self.picture, str(self.root), "x", suffix="short")
        self.assertTrue(w._build_short_style_cfg(cfg, spec)["enable_short_cta"])
        w.set_preview_mode("short")
        self.assertTrue(self.drawn("draw_short_cta_on_overlay"))

    def test_the_queue_keeps_the_request_out_of_the_mv(self):
        w = self.w
        settings = dict(w._collect_settings_dict(), short_enable_cta=True, enable_dual_short=True)
        settings["aspect_ratio"] = next(w.cb_aspect.itemText(i) for i in range(w.cb_aspect.count())
                                        if "9:16" in w.cb_aspect.itemText(i))
        with mock.patch.object(w.batch_queue, "add_job") as added:
            w._enqueue_project_doc({"name": "P", "settings": settings, "session": w._build_session_snapshot_dict()})
        job = added.call_args.kwargs
        self.assertFalse(job["style_cfg"]["enable_short_cta"])
        self.assertTrue(job["short_jobs"][0]["style_cfg"]["enable_short_cta"])

    def test_the_command_line_keeps_the_request_out_of_the_mv(self):
        import cli
        preset = {"settings": {"short_enable_cta": True}}
        cfg, made = cli.style_cfg_from_preset_dict(preset, cli.build_default_style_cfg(aspect_ratio="9:16")), []

        def render(**kwargs):
            made.append(kwargs["style_cfg"]["enable_short_cta"])
            Path(kwargs["output_path"]).write_bytes(b"video")
            return kwargs["output_path"]

        self.assertTrue(cfg["enable_short_cta"])
        with mock.patch.object(cli, "render_mv_video", side_effect=render):
            cli.render_single_song_pipeline(audio_path=self.audio, visual_path=self.picture, style_cfg=cfg, make_short=True,
                                            preset_doc=preset, output_mp4=str(self.root / "cli.mp4"), quiet=True)
        self.assertEqual(made, [False, True])

    def test_the_preview_counts_from_where_the_mv_starts(self):
        w = self.w
        w.ent_main_trim_start.setText("00:30.0")
        w.ent_main_trim_start.editingFinished.emit()
        self.assertEqual(w._main_clock(30.5), (.5, 30.0))
        w.sw_remotion_renderer.setChecked(False)
        w.sw_intro_card.setChecked(True)
        w.sw_pb.setChecked(True)
        self.assertTrue(self.drawn("draw_intro_title_card_on_overlay", preview_time=30.5))
        shown = self.drawn("draw_progress_bar_on_overlay", preview_time=30.5)[-1]
        self.assertEqual((shown["t"], shown["duration"]), (.5, 30.0))

    def preflight(self):
        import studio.render_mixin as render
        reports = []

        class Dialog:
            class DialogCode:
                Accepted = 1

            def __init__(self, report, **_):
                reports.append(report)

            def exec(self):
                return 0

        with mock.patch.object(render, "PreflightDialog", Dialog):
            self.w._run_preflight_and_confirm(True, False)
        return reports[0]

    def test_the_check_knows_the_length_and_the_title(self):
        w = self.w
        w.ent_main_trim_start.setText("00:15.0")
        w.ent_main_trim_start.editingFinished.emit()
        w.txt_lyrics.setPlainText("00:25.00, 第一句\n00:28.00, 第二句")
        report = self.preflight()
        self.assertIn("45 秒", " ".join(str(v) for v in vars(report).values()))
        w.sw_prelude.setChecked(True)
        w.ent_song_title.setText("歌" * 130)
        self.assertIn(("prelude_title_too_long", "error"), [(i.code, i.severity) for i in self.preflight().issues])

    def test_a_bundle_takes_the_folder_the_opening_found_by_itself(self):
        from core.projects import export_project_bundle_zip, import_project_bundle_zip
        w, folder = self.w, self.root / "圖片"
        folder.mkdir(exist_ok=True)
        Image.new("RGB", (8, 8)).save(folder / "01.png")
        self.addCleanup(lambda: [(folder / "01.png").unlink(), folder.rmdir()])
        w.sw_prelude.setChecked(True)
        w.ent_prelude.clear()
        target = str(self.root / "bundle.zip")
        export_project_bundle_zip({"session": w._build_session_snapshot_dict(), "settings": w._collect_settings_dict()}, target)
        self.assertIn("assets/prelude_dir/01.png", zipfile.ZipFile(target).namelist())
        session = import_project_bundle_zip(target, str(self.root / "moved"))["session"]
        found = prelude.images_for(session, session["audio_path"], session["visual_path"])
        self.assertEqual([p.name for p in found], ["01.png"])

    def test_a_lost_picture_folder_can_be_linked_again(self):
        w, bin_ = self.w, self.w.media_bin
        lost = str(self.root / "gone" / "前奏圖")
        found = self.root / "elsewhere" / "前奏圖"
        found.mkdir(parents=True, exist_ok=True)
        w.sw_prelude.setChecked(True)
        w.ent_prelude.setText(lost)
        self.addCleanup(w.ent_prelude.clear)
        self.assertIn(lost, bin_.missing_paths())
        matches = bin_.match_paths(bin_.missing_paths(), str(self.root / "elsewhere"))
        bin_.replace_paths(matches)
        self.assertEqual(os.path.normpath(w.ent_prelude.text()), str(found))
        w.sw_prelude.setChecked(False)
        w.ent_prelude.setText(lost)
        self.assertNotIn(lost, bin_.missing_paths())

    def test_the_platform_of_the_shorts_is_kept(self):
        from core.config import normalize_config_for_save
        w = self.w
        first, last = w.cb_short_platform.itemText(0), w.cb_short_platform.itemText(w.cb_short_platform.count() - 1)
        w.cb_short_platform.setCurrentText(last)
        kept = json.loads(json.dumps(normalize_config_for_save(w._collect_settings_dict())))
        w.cb_short_platform.setCurrentText(first)
        w._apply_settings_dict(kept)
        self.assertEqual(w.cb_short_platform.currentText(), last)

    def test_closing_waits_for_a_compilation(self):
        w, go = self.w, threading.Event()
        w.open_compilation()
        self.addCleanup(w.compilation_dialog.hide)
        w.compilation_clips = [{"path": self.picture, "title": "a"}]
        self.addCleanup(setattr, w, "compilation_clips", [])
        with mock.patch.object(type(w), "_run_compilation_worker", lambda *_: go.wait(10)):
            w.start_compilation_render_thread()
            self.assertFalse(w._join_bg_threads(0))
            go.set()
            self.assertTrue(w._join_bg_threads(5))
        w._on_worker_finished("render")

    def test_a_damaged_picture_does_not_stop_the_subject_window(self):
        from core.cinematic.subject import picture_id
        from studio.subject_dialog import SubjectDialog
        path = self.root / "damaged.png"
        Image.fromarray(np.random.default_rng(1).integers(0, 255, (300, 400, 3), np.uint8)).save(path)
        data = bytearray(path.read_bytes())
        data[len(data) // 2:len(data) // 2 + 400] = bytes(400)
        path.write_bytes(data)
        dialog = SubjectDialog(self.w, [path, Path(self.picture)], {picture_id(path): [.5, .5]})
        self.addCleanup(dialog.deleteLater)
        dialog.list.setCurrentRow(1)
        dialog.list.setCurrentRow(0)
        self.assertIn("無法讀取", dialog.state.text())

    def test_a_shot_can_be_made_twice(self):
        w = self.w
        lane = w.video_lane
        self.addCleanup(w.apply_shots, [], "清空")
        w.apply_shots([dict(path=self.picture, start_sec=0, end_sec=5), dict(path=self.photo, start_sec=5, end_sec=60)], "測試")
        lane.selected = {0}
        QTest.keyClick(lane, Qt.Key.Key_D, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual([(s["path"], s["start_sec"], s["end_sec"]) for s in lane.track()][:2],
                         [(self.picture, 0, 5), (self.picture, 5, 10)])
        lane.selected = {len(lane.track()) - 1}  # Nothing fits after the last one.
        before = lane.track()
        QTest.keyClick(lane, Qt.Key.Key_D, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(lane.track(), before)


if __name__ == "__main__":
    unittest.main()
