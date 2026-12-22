import os
from pathlib import Path
import unittest
import wave

import numpy as np
from PIL import Image

from core.arrangement import arrange, pattern, repeat
from core.clip_track import check
from core.shot_effects import transform


class Arrangements(unittest.TestCase):
    def test_in_out_reverse_freeze_speed_and_crossfade(self):
        from core.render_engine import compute_video_loop_sample

        def sample(t, mode, reverse=False):
            return compute_video_loop_sample(
                t,
                6,
                loop_mode=mode,
                clip_in=1,
                clip_out=5,
                speed=2,
                reverse=reverse,
                fade_sec=0.5,
            )

        self.assertAlmostEqual(sample(2.5, "loop")[0], 2)
        self.assertAlmostEqual(sample(2.5, "loop", True)[0], 3.97)
        self.assertAlmostEqual(sample(3, "pingpong")[0], 2.94)
        self.assertAlmostEqual(sample(9, "freeze")[0], 4.97)
        self.assertAlmostEqual(sample(9, "freeze", True)[0], 1)
        self.assertAlmostEqual(sample(1.875, "crossfade")[2], 0.5)
        self.assertAlmostEqual(sample(1.875, "crossfade", True)[1], 4.72)
        for mode in ["freeze", "crossfade", "loop", "pingpong"]:
            for t in np.arange(0, 10, 0.03):
                a, b, m = sample(t, mode, True)
                self.assertTrue(
                    1 <= a < 5 and (b is None or 1 <= b < 5) and 0 <= m <= 1
                )

    def test_transforms(self):
        img = Image.fromarray(np.arange(10000, dtype=np.uint8).reshape(100, 100))
        arr = np.asarray(img)
        self.assertTrue(
            np.array_equal(
                np.asarray(transform(img, dict(mirror_x=True, mirror_y=True), 0)),
                arr[::-1, ::-1],
            )
        )
        for mode in ["in", "out", "left", "right", "up", "down", "breathe"]:
            shot = dict(camera=mode, zoom=1.1, camera_seconds=4, travel=0.3)
            a, b = transform(img, shot, 0), transform(img, shot, 2)
            self.assertEqual(b.size, img.size)
            self.assertNotEqual(a.tobytes(), b.tobytes())
        self.assertEqual(
            transform(img, dict(camera="still"), 9).tobytes(), img.tobytes()
        )

    def test_single_chorus_source_and_manual_sections(self):
        out = arrange(
            [],
            15,
            ["A", "B"],
            strategy="ordered",
            chorus_paths=["A"],
            choruses=[(5, 10)],
        )
        self.assertEqual([shot["path"] for shot in out], ["B", "A", "B"])
        out = arrange([], 15, ["A", "B"], timing="section", choruses=[(3, 11)])
        self.assertIn(3, [shot["start_sec"] for shot in out])
        self.assertIn(11, [shot["start_sec"] for shot in out])
        varied = arrange([], 120, ["A", "B", "C", "D"], seed=3)
        order = [shot["path"] for shot in varied]
        self.assertGreater(len(set(zip(order, order[1:]))), 4)

    def test_group_range_and_lock(self):
        track = [
            dict(path=p, start_sec=3 * i, end_sec=3 * (i + 1), loop_mode="freeze")
            for i, p in enumerate("ABCDEF")
        ]
        parts = pattern(track, {0, 1})
        out = repeat(track, parts, 6, 17, 18, "X")
        check(out, 18)
        self.assertEqual([s["path"] for s in out], list("ABABABF"))
        self.assertEqual(out[-2]["end_sec"], 17)
        self.assertEqual(out[-2]["loop_mode"], "freeze")
        self.assertEqual(out[2]["group"], out[3]["group"])
        self.assertNotEqual(out[2]["group"], out[4]["group"])
        self.assertEqual(
            [s["path"] for s in repeat(track, parts, 6, 18, 18, "X", 2)], list("ABABAB")
        )
        track[4]["locked"] = True
        with self.assertRaises(ValueError):
            repeat(track, parts, 6, 18, 18, "X")
        with self.assertRaises(ValueError):
            repeat(track, parts, 6, 18, 18, "X", 3)

    def test_smart_interleave_and_reproducibility(self):
        paths = [f"c{i}.mp4" for i in range(10)]
        opts = dict(gap=20, mirror=True, zoom=True, motion=True, speed=True, seed=7)
        out = arrange([], 240, paths, **opts)
        self.assertEqual(out, arrange([], 240, paths, **opts))
        self.assertNotEqual(out, arrange([], 240, paths, **dict(opts, seed=9)))
        check(out, 240)
        self.assertEqual(len(out), 48)
        last = {}
        for shot in out:
            self.assertGreaterEqual(
                shot["start_sec"] - last.get(shot["path"], -100), 20
            )
            last[shot["path"]] = shot["end_sec"]
            self.assertTrue(shot["camera"] and shot["zoom"] > 1 and "speed" in shot)
        self.assertEqual(len(last), 10)
        self.assertTrue(any(x["mirror_x"] for x in out))

    def test_beat_lyrics_chorus_and_protected_spans(self):
        locked = dict(path="X", start_sec=9, end_sec=12, locked=True, clip_in=1.25)
        out = arrange(
            [locked],
            24,
            ["A", "B", "C"],
            chorus_paths=["Z", "Y"],
            choruses=[(12, 20)],
            strategy="ordered",
            beats=[4, 8, 12, 16, 20],
            transition=False,
        )
        check(out, 24)
        self.assertIn(locked, out)
        self.assertEqual(
            [s["path"] for s in out if 12 <= s["start_sec"] < 20], ["Z", "Y"]
        )
        self.assertEqual(out[1]["start_sec"], 4)
        self.assertTrue(out[0]["hard_cut"])
        out = arrange(
            [], 12, ["A", "B"], lyrics=[0, 1, 3, 4, 6, 7, 9], timing="lyrics", every=2
        )
        self.assertEqual([s["start_sec"] for s in out], [0, 3, 6, 9])
        out = arrange([], 12, ["A", "B"], timing="beat", beats=[0, 5, 10])
        self.assertEqual(out[1]["start_sec"], 5)
        out = arrange([], 12, ["A", "B"], strategy="section", sections=[4, 9])
        self.assertEqual([s["start_sec"] for s in out], [0, 4, 9])
        out = arrange([], 20, list("ABCD"), strategy="random", reuse=False)
        self.assertEqual(len(set(s["path"] for s in out)), 4)
        with self.assertRaises(ValueError):
            arrange([], 20, ["A"], avoid=True)
        with self.assertRaises(ValueError):
            arrange([], 20, ["A", "B"], gap=30)


class StudioIntegration(unittest.TestCase):
    def setUp(self):
        import tempfile

        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication
        from studio_app import DreamerStudioWindow

        global _qt
        _qt = QApplication.instance() or QApplication([])
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.w = w = DreamerStudioWindow(prompt_session=False)
        w.save_session_state = w.save_last_config = lambda: None
        w.start_new_workspace(confirm=False, persist=False)
        w.audio_duration = 24
        self.lane = w.video_lane

    def tearDown(self):
        from PyQt6 import sip

        self.w.close()
        sip.delete(self.w)

    def test_preview_apply_group_library_session_and_zip(self):
        from unittest.mock import patch
        from studio.arrange_dialog import ArrangeDialog, RepeatDialog
        from core.projects import export_project_bundle_zip, import_project_bundle_zip
        from PyQt6.QtCore import Qt

        w = self.w
        paths = []
        for color in ("red", "blue", "green", "purple"):
            p = str(self.root / f"{color}.png")
            Image.new("RGB", (120, 80), color).save(p)
            paths.append(p)
        w.media_bin.add(paths)
        dialog = ArrangeDialog(self.lane)
        dialog.chorus.setText("8-16")
        for i in range(4):
            dialog.assets.topLevelItem(i).setCheckState(
                1, Qt.CheckState.Checked if i < 2 else Qt.CheckState.Unchecked
            )
            if i >= 2:
                dialog.assets.topLevelItem(i).setCheckState(2, Qt.CheckState.Checked)
        dialog.preview()
        self.assertTrue(dialog.apply_btn.isEnabled(), dialog.note.text())
        self.assertFalse(w.storyboard_items)
        dialog.seed.setValue(7)
        self.assertFalse(dialog.apply_btn.isEnabled())
        dialog.preview()
        dialog.apply()
        self.assertEqual(len(w.storyboard_items), 6)
        self.assertEqual(set(w.storyboard_paths[2:4]), set(paths[2:]))
        self.lane.selected = {0, 1}
        with patch(
            "studio.video_lane.QInputDialog.getText", return_value=("副歌", True)
        ):
            self.lane.save_group()
        parts = w.media_bin.patterns["副歌"]
        repeat_dialog = RepeatDialog(self.lane, parts)
        repeat_dialog.start.setValue(8)
        repeat_dialog.mode.setCurrentIndex(1)
        repeat_dialog.count.setValue(2)
        repeat_dialog.preview()
        self.assertTrue(repeat_dialog.apply_btn.isEnabled(), repeat_dialog.note.text())
        repeat_dialog.apply()
        self.assertEqual(w.storyboard_paths, w.storyboard_paths[:2] * 3)
        w.perform_undo()
        self.assertEqual(set(w.storyboard_paths[2:4]), set(paths[2:]))
        w.perform_redo()
        snapshot = w._build_session_snapshot_dict()
        bundle = str(self.root / "library.zip")
        export_project_bundle_zip({"session": snapshot}, bundle)
        doc = import_project_bundle_zip(bundle, str(self.root / "unpack"))
        w.load_session_state(doc["session"])
        self.assertTrue(
            all(
                Path(s["path"]).is_file() and "unpack" in s["path"]
                for s in w.media_bin.patterns["副歌"]
            )
        )
        self.assertEqual(w.storyboard_items[2]["group"], w.storyboard_items[3]["group"])

    def test_five_transitions_in_live_canvas_and_export(self):
        from unittest.mock import patch
        from core.render_engine import _build_frame_renderer, _safe_close_clip
        from core.remotion_bridge import _map_transition_style
        from core.config import STORYBOARD_TRANSITION_KEY_TO_LABEL

        w = self.w
        shots = []
        for i, color in enumerate(("red", "blue")):
            path = self.root / f"{i}.jpeg"
            im = Image.new("RGB", (320, 180), color)
            im.paste("yellow", (30, 30, 90, 120))
            im.save(path)
            shots.append(dict(path=str(path), start_sec=4*i, hard_cut=True))
        wav = str(self.root / "test.wav")
        with wave.open(wav, "wb") as f:
            f.setparams((1, 2, 22050, 0, "NONE", ""))
            f.writeframes(bytes(22050 * 2 * 8))
        w.load_session_state(dict(audio_path=wav, visual_path=shots[0]["path"],
                                  storyboard_items=shots))
        self.assertTrue(shots[1]["hard_cut"])
        self.assertFalse(w.storyboard_items[1]["hard_cut"])
        w.btn_preview_transition.click()
        self.assertAlmostEqual(w.preview_time, 3.525)
        for gpu in (False, True):
            w.sw_gpu.setChecked(gpu)
            seen_preview, seen_export = set(), set()
            self.lane.selected = {1}
            self.lane.refresh()
            editor = self.lane.inspector
            w.cb_storyboard_transition.setCurrentIndex(0)
            for key, label in STORYBOARD_TRANSITION_KEY_TO_LABEL.items():
                editor.transition.setCurrentIndex(editor.transition.findData(key))
                editor.apply_btn.click()
                self.assertEqual(w.storyboard_items[1]["transition"], key)
                self.assertNotIn("transition", w.storyboard_items[0])
                with patch.object(w.canvas, "set_frame_pil") as canvas:
                    w.update_live_preview()
                    seen_preview.add(canvas.call_args.args[0].tobytes())
                cfg = w._collect_render_style_cfg()
                self.assertEqual(cfg["storyboard_transition"], "crossfade")
                self.assertEqual(_map_transition_style({"storyboard_transition": label}), key)
                cfg.update(enable_wave=False, enable_cd=False, enable_pb=False,
                           enable_gpu=gpu, particle_style="none", enable_intro_card=False)
                with patch("core.render_engine.get_canvas_size", return_value=(320, 180)):
                    frame, resources = _build_frame_renderer(
                        np.zeros(22050 * 8), 22050, 8, shots[0]["path"], "", "test",
                        [], {}, cfg, 0, lambda: False, storyboard_schedule=w.storyboard_schedule)
                    try:
                        seen_export.add(frame(w.preview_time).tobytes())
                    finally:
                        for resource in resources:
                            _safe_close_clip(resource)
            self.assertEqual(len(seen_preview), 5)
            self.assertEqual(len(seen_export), 5)
        w.cb_storyboard_transition.setCurrentText(label)
        self.lane.selected = {1}
        self.lane.batch_set("hard_cut", True)
        saved = w._build_session_snapshot_dict()
        w.cb_storyboard_transition.setCurrentIndex(0)
        w.load_session_state(saved)
        self.assertEqual(w.cb_storyboard_transition.currentText(), label)
        self.assertTrue(w.storyboard_items[1]["hard_cut"])

    def test_preview_cpu_gpu_remotion_and_mp4(self):
        import cli
        from moviepy import ColorClip, concatenate_videoclips, VideoFileClip
        from core.render_engine import (
            render_mv_video,
            _build_frame_renderer,
            _safe_close_clip,
        )
        from core.remotion_bridge import _stage_storyboard_clips

        w = self.w
        w.audio_duration = 12
        source = str(self.root / "video.mp4")
        sequence = concatenate_videoclips(
            [
                ColorClip((160, 90), color=c, duration=1)
                for c in [(255, 0, 0), (0, 255, 0)]
            ]
        )
        sequence.write_videofile(source, fps=10, logger=None)
        sequence.close()
        settings = [
            ("loop", False),
            ("pingpong", False),
            ("freeze", False),
            ("freeze", True),
        ]
        shots = [
            dict(
                path=source,
                start_sec=i * 3.0,
                loop_mode=mode,
                reverse=rev,
                hard_cut=True,
                zoom=1.1,
                mirror_x=True,
                camera="right",
            )
            for i, (mode, rev) in enumerate(settings)
        ]
        w.apply_shots(shots, "測試")
        self.lane.selected = {0}
        self.lane.refresh()
        editor = self.lane.inspector
        editor.loop.setCurrentIndex(editor.loop.findData("crossfade"))
        editor.fade.setValue(0.4)
        editor.my.setChecked(True)
        editor.apply()
        self.assertTrue(w.storyboard_items[0]["mirror_y"])
        self.assertEqual(w.storyboard_items[0]["loop_mode"], "crossfade")
        seam = np.asarray(
            w._render_preview_background(
                False, 1.8, 320, 180, 0.25, 0, 0.0, (255, 255, 255)
            )
        )
        r, g, b = seam[:, :, :3].mean(axis=(0, 1))
        self.assertLess(abs(r - g), 15)
        self.assertGreater(min(r, g), b + 35)
        self.assertEqual(w.storyboard_items[1]["loop_mode"], "pingpong")
        w.perform_undo()
        self.assertEqual(w.storyboard_items[0]["loop_mode"], "loop")
        cfg = cli.build_default_style_cfg(
            aspect_ratio="16:9",
            fps=5,
            quality_mode="fast",
            enable_gpu=False,
            enable_subtitles=False,
        )
        cfg.update(
            storyboard_items=w.storyboard_items,
            enable_wave=False,
            enable_cd=False,
            enable_pb=False,
            enable_vignette=False,
            enable_scrim=False,
            bg_dim=0,
            bg_motion="static",
            enable_intro_card=False,
        )

        def channel(frame):
            return int(np.argmax(np.asarray(frame)[:, :, :3].mean(axis=(0, 1))))

        points = [(2.4, 0), (5.4, 1), (8.4, 1), (11.4, 0)]
        for t, c in points:
            self.assertEqual(
                channel(
                    w._render_preview_background(
                        False, t, 320, 180, 0.25, 0, 0.0, (255, 255, 255)
                    )
                ),
                c,
            )
        wav = str(self.root / "sound.wav")
        with wave.open(wav, "wb") as f:
            f.setparams((1, 2, 22050, 0, "NONE", ""))
            f.writeframes(bytes(22050 * 2 * 12))
        out = str(self.root / "out.mp4")
        render_mv_video(
            audio_path=wav,
            visual_path=source,
            cd_cover_path="",
            song_title="test",
            output_path=out,
            full_subtitles=[],
            style_cfg=cfg,
            enable_parallel=False,
        )
        with VideoFileClip(out, audio=False) as result:
            for t, c in points:
                self.assertEqual(channel(result.get_frame(t)), c)
        frame, clips = _build_frame_renderer(
            np.zeros(22050 * 12),
            22050,
            12,
            source,
            "",
            "test",
            [],
            {},
            dict(cfg, enable_gpu=True),
            0,
            lambda: False,
            storyboard_schedule=w.storyboard_schedule,
        )
        try:
            for t, c in points:
                self.assertEqual(channel(frame(t)), c)
        finally:
            for clip in clips:
                _safe_close_clip(clip)
        stage = self.root / "job"
        stage.mkdir()
        staged = _stage_storyboard_clips(cfg, stage, "job", 0, 12)
        for i, clip in enumerate(staged):
            self.assertTrue(clip["baked"])
            with VideoFileClip(str(self.root / clip["file"]), audio=False) as vc:
                self.assertEqual(channel(vc.get_frame(2.4)), points[i][1])

    def test_arrange_dialog_rounding_up_duration(self):
        from studio.arrange_dialog import ArrangeDialog

        w = self.w
        a = str(self.root / "a.png")
        b = str(self.root / "b.png")
        c = str(self.root / "c.png")
        Image.new("RGB", (64, 64), (200, 40, 40)).save(a)
        Image.new("RGB", (64, 64), (40, 200, 40)).save(b)
        Image.new("RGB", (64, 64), (40, 40, 200)).save(c)
        w.media_bin.add([a, b, c])
        # audio_duration where round(d, 2) > d (18.13 > 18.126)
        w.audio_duration = 18.126
        w.storyboard_items = []
        w.storyboard_schedule = []

        dlg = ArrangeDialog(self.lane)
        try:
            res = dlg.plan()
            self.assertGreater(len(res), 1)
            self.assertTrue(any(s["path"] in (a, b, c) for s in res))
            self.assertFalse(all(s.get("locked") for s in res))
        finally:
            dlg.close()
            dlg.deleteLater()

        # Non-empty track: last clip must not be silently locked as outside
        w.storyboard_items = [
            dict(path=a, start_sec=0.0),
            dict(path=a, start_sec=9.0),
        ]
        w._refresh_storyboard_schedule()
        dlg2 = ArrangeDialog(self.lane)
        try:
            # Uncheck a, check b and c so all unlocked slots should become b or c
            for i in range(dlg2.assets.topLevelItemCount()):
                row = dlg2.assets.topLevelItem(i)
                from PyQt6.QtCore import Qt
                row.setCheckState(
                    1,
                    Qt.CheckState.Checked if row.toolTip(0) in (b, c) else Qt.CheckState.Unchecked,
                )
            res2 = dlg2.plan()
            self.assertGreater(len(res2), 1)
            self.assertIn(res2[-1]["path"], (b, c))
        finally:
            dlg2.close()
            dlg2.deleteLater()
