# -*- coding: utf-8 -*-
"""
Dreamer Studio Pro — 核心邏輯、渲染管線與工作室 UI 單元測試（純 stdlib unittest）。
所有測試日誌皆強制隔離至獨立暫存目錄，絕不污染專案資料夾內的真實 dreamer.log 或使用者設定檔。
執行方式：python -m unittest discover -s tests -v
"""

import os
import shutil
import tempfile
import unittest
import warnings
import wave
from unittest import mock

# 在匯入任何專案模組之前先指定獨立暫存日誌與設定目錄，確保測試絕不污染專案 dreamer.log / dreamer_config.json / dreamer_session.json！
_TEST_LOG_DIR = tempfile.mkdtemp(prefix="dreamer_test_logs_")
os.environ["DREAMER_LOG_DIR"] = _TEST_LOG_DIR
os.environ["DREAMER_CONFIG_DIR"] = _TEST_LOG_DIR

import numpy as np
from PIL import Image

import lyrics_aligner
import mv_renderer
from core import config as cfg_mod
from core import lyrics_ops
from core import render_engine
from core.logging_utils import get_log_file_path, get_logger, reset_logging, setup_logging


def setUpModule():
    from PyQt6.QtWidgets import QApplication
    global _previous_windows, _test_app
    # Earlier test modules may already have initialized the process-wide logger.
    setup_logging(force=True)
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    _test_app = QApplication.instance() or QApplication([])
    _previous_windows = set(_test_app.topLevelWidgets())


def tearDownModule():
    # Destroy the test module's remaining Qt windows before SIP interpreter shutdown.
    from PyQt6 import sip
    from PyQt6.QtCore import QCoreApplication, QEvent
    from PyQt6.QtWidgets import QDialog, QMainWindow

    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    for window in _test_app.topLevelWidgets():
        if sip.isdeleted(window) or window in _previous_windows:
            continue
        if window.parent() is None and isinstance(window, (QDialog, QMainWindow)):
            sip.delete(window)
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    reset_logging()
    shutil.rmtree(_TEST_LOG_DIR, ignore_errors=True)


class TestLyricsAlignerPureFunctions(unittest.TestCase):
    def test_parse_any_subtitles_formats(self):
        text = (
            "00:01.20, 第一句歌詞\n"
            "00:04.50-00:07.80, 第二句指定長度\n"
            "[00:10.00] 第三句 LRC 格式\n"
        )
        subs = lyrics_aligner.parse_any_subtitles(text)
        self.assertEqual(len(subs), 3)
        self.assertAlmostEqual(subs[0][0], 1.20, places=2)
        self.assertEqual(subs[0][2], "第一句歌詞")
        self.assertAlmostEqual(subs[1][0], 4.50, places=2)
        self.assertAlmostEqual(subs[1][1], 7.80, places=2)
        self.assertEqual(subs[1][2], "第二句指定長度")
        self.assertAlmostEqual(subs[2][0], 10.00, places=2)
        self.assertEqual(subs[2][2], "第三句 LRC 格式")

    def test_parse_srt_format(self):
        srt = (
            "1\n"
            "00:00:02,500 --> 00:00:05,000\n"
            "Hello World\n\n"
            "2\n"
            "00:00:06,000 --> 00:00:09,250\n"
            "第二行\n"
        )
        subs = lyrics_aligner.parse_any_subtitles(srt)
        self.assertEqual(len(subs), 2)
        self.assertAlmostEqual(subs[0][0], 2.5, places=2)
        self.assertAlmostEqual(subs[0][1], 5.0, places=2)
        self.assertEqual(subs[1][2], "第二行")

    def test_shift_lyrics_text_and_clamp_zero(self):
        raw = "00:01.00-00:03.00, 第一句\n00:05.50, 第二句"
        shifted_pos = lyrics_aligner.shift_lyrics_text(raw, 2.5)
        self.assertIn("00:03.50-00:05.50, 第一句", shifted_pos)
        self.assertIn("00:08.00, 第二句", shifted_pos)

        shifted_neg = lyrics_aligner.shift_lyrics_text(raw, -2.0)
        s0, e0 = lyrics_aligner.extract_line_range(shifted_neg.splitlines()[0])
        self.assertAlmostEqual(s0, 0.0, places=2)
        self.assertGreater(e0, s0)

    def test_set_and_extract_line_range(self):
        updated = lyrics_aligner.set_line_range("00:02.00, 測試歌詞", 3.25, 6.75)
        self.assertEqual(updated, "00:03.25-00:06.75, 測試歌詞")
        s, e = lyrics_aligner.extract_line_range(updated)
        self.assertAlmostEqual(s, 3.25, places=2)
        self.assertAlmostEqual(e, 6.75, places=2)

    def test_balanced_ass_wrap_and_english_effect_keys(self):
        short = lyrics_aligner._balanced_ass_wrap("短句測試", max_chars=16)
        self.assertNotIn(r"\N", short)

        long_zh = "這是一段非常長非常長而且需要自動平衡換行的中文測試歌詞"
        wrapped = lyrics_aligner._balanced_ass_wrap(long_zh, max_chars=14)
        self.assertIn(r"\N", wrapped)
        parts = wrapped.split(r"\N")
        self.assertEqual(len(parts), 2)
        self.assertLessEqual(abs(len(parts[0]) - len(parts[1])), 2)

        lines = [
            {
                "start": 1.0,
                "end": 3.0,
                "text": "測試掃光",
                "words": [
                    {"word": "測試", "start": 1.0, "end": 2.0},
                    {"word": "掃光", "start": 2.0, "end": 3.0},
                ],
            },
            {"start": 4.0, "end": 6.0, "text": "下一句預告", "words": []},
        ]
        ass_kara = lyrics_aligner.format_ass(lines, subtitle_effect="karaoke_sweep")
        self.assertIn(r"\kf", ass_kara)
        ass_prev = lyrics_aligner.format_ass(lines, subtitle_effect="rolling_preview")
        self.assertIn("Preview", ass_prev)

    def test_t2s_normalization_and_clean_fallback_table(self):
        raw_tokens = lyrics_aligner._T2S_PAIRS.split()
        keys = [p[0] for p in raw_tokens if len(p) == 2]
        self.assertEqual(len(keys), len(set(keys)), "備援表包含重複繁體鍵值")
        self.assertEqual("滿滿的愛著你乾燥樹幹".translate(lyrics_aligner._T2S_TABLE), "满满的爱着你干燥树干")

        self.assertIsNotNone(lyrics_aligner._OPENCC_T2S)
        norm = lyrics_aligner._normalize_for_match("滿滿的愛著你！乾燥樹幹，嚴格寫作交換。")
        self.assertEqual(norm, "满满的爱着你干燥树干严格写作交换")

    def test_align_lyrics_preserves_root_error_cause(self):
        class _BrokenModel:
            def align(self, *args, **kwargs):
                raise RuntimeError("Simulated OOM during forced align")

            def transcribe(self, *args, **kwargs):
                raise RuntimeError("Simulated OOM during transcribe")

        dummy_audio = np.zeros(16000 * 3, dtype=np.float32)
        with mock.patch.object(lyrics_aligner, "load_audio_16k", return_value=dummy_audio), \
             mock.patch.object(lyrics_aligner, "_load_alignment_model", return_value=_BrokenModel()), \
             mock.patch.object(lyrics_aligner, "_recover_tail_with_asr_anchors", return_value=([], [])):
            with self.assertRaises(RuntimeError) as ctx:
                lyrics_aligner.align_lyrics("fake.mp3", "第一句歌詞\n第二句歌詞")
            self.assertIn("Simulated OOM during forced align", str(ctx.exception))


class TestCoreLyricsOps(unittest.TestCase):
    def test_filename_and_time_helpers(self):
        self.assertEqual(lyrics_ops.clean_filename('A/B:C*?"<>|'), "ABC")
        self.assertEqual(lyrics_ops.clean_filename("   "), "MV_Rendered")
        self.assertAlmostEqual(lyrics_ops.parse_time_str("01:18.3"), 78.3, places=2)
        self.assertAlmostEqual(lyrics_ops.parse_time_str("01:02:03.5"), 3723.5, places=2)
        self.assertEqual(lyrics_ops.format_mmss_short(78.3), "01:18.3")
        self.assertEqual(lyrics_ops.strip_line_timestamp("00:12.34-00:15.67, 你好世界"), "你好世界")
        self.assertEqual(lyrics_ops.strip_line_timestamp("[00:12.34] 你好世界"), "你好世界")

    def test_slice_subtitles_and_words(self):
        subs = [(5.0, 9.0, "前句"), (10.0, 14.0, "中句"), (20.0, 25.0, "後句")]
        wmap = {
            (10.0, "中句"): [
                {"word": "中", "start": 10.2, "end": 11.5},
                {"word": "句", "start": 11.6, "end": 13.8},
            ]
        }
        s_subs, s_wmap = lyrics_ops.slice_subtitles_and_words(subs, wmap, 8.0, 18.0)
        self.assertEqual(len(s_subs), 2)
        self.assertEqual(s_subs[0], (0.0, 1.0, "前句"))
        self.assertEqual(s_subs[1], (2.0, 6.0, "中句"))
        self.assertIn((2.0, "中句"), s_wmap)
        self.assertAlmostEqual(s_wmap[(2.0, "中句")][0]["start"], 2.2, places=2)

    def test_sort_lyrics_preserves_unmatched_marks(self):
        lines = ["00:10.00, 晚句", "00:02.00, 早句", "00:05.00, 中句"]
        new_lines, new_unmatched = lyrics_ops.sort_lyrics_chronologically(lines, {1})
        self.assertEqual(new_lines, ["00:02.00, 早句", "00:05.00, 中句", "00:10.00, 晚句"])
        self.assertEqual(new_unmatched, {3})


class TestCoreConfigAndRendererKeys(unittest.TestCase):
    def test_legacy_chinese_config_migration_and_v2_roundtrip(self):
        legacy_v1 = {
            "aspect_ratio": "16:9 橫式 (1920x1080)",
            "wave_style": "對稱霓虹光柱",
            "wave_color": "賽博藍粉",
            "font_size": "68 (特大)",
            "subtitle_effect": "卡拉OK 逐字掃光",
            "sub_backdrop": "無底框 (純淨柔光)",
            "bg_motion": "呼吸微縮放 (推薦)",
            "cd_size_label": "標準 (200px)",
            "output_fps": "60fps (超順)",
            "quality_mode": "高畫質 (小檔清晰)",
            "align_lang": "自動偵測",
            "cd_offset_x": "-1617px",
            "cd_offset_y": "-764px",
            "sub_offset_x": "0 (預設)",
            "sub_offset_y": "+84px",
        }
        v2 = cfg_mod.normalize_config_for_save(legacy_v1)
        self.assertEqual(v2["schema_version"], 2)
        self.assertEqual(v2["aspect_ratio"], "16:9")
        self.assertEqual(v2["bg_motion"], "breathe")
        self.assertEqual(v2["quality_mode"], "hq")
        self.assertEqual(v2["output_fps"], "60")
        self.assertEqual(v2["font_size"], 68)
        self.assertEqual(v2["cd_offset_x"], -1617)
        self.assertEqual(v2["sub_offset_y"], 84)

        ui_restored = cfg_mod.migrate_config_for_ui(v2)
        self.assertEqual(ui_restored["aspect_ratio"], "16:9 橫式 (1920x1080)")
        self.assertEqual(ui_restored["bg_motion"], "呼吸微縮放 (推薦)")
        self.assertEqual(ui_restored["output_fps"], "60fps (超順)")
        self.assertEqual(ui_restored["cd_offset_x"], "-1617px")
        self.assertEqual(ui_restored["sub_offset_x"], "0 (預設)")
        self.assertEqual(ui_restored["sub_offset_y"], "+84px")

    def test_renderer_accepts_english_keys_with_zero_pillow_deprecation(self):
        self.assertEqual(mv_renderer.get_canvas_size("9:16"), (1080, 1920))
        self.assertEqual(mv_renderer.get_theme_colors("cyber_blue_pink")[0], (34, 211, 238))

        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always", DeprecationWarning)
            bg = mv_renderer.create_default_studio_backdrop(320, 180)
            atmo = mv_renderer.build_atmosphere_overlay(320, 180, bg_dim_pct=20, enable_vignette=True, enable_scrim=True)
            over = mv_renderer.prepare_animated_bg_base(bg, 320, 180, blur_radius=0, overscan=1.12)
            for mk in ("breathe", "beat_pulse", "cinema_pan", "stardust", "static"):
                fr = mv_renderer.render_animated_bg_frame(over, 320, 180, t=1.2, motion_style=mk, atmosphere_overlay=atmo)
                self.assertEqual(fr.size, (320, 180))

            heights = np.full(40, 42.0, dtype=np.float32)
            for wk in ("symmetric_neon", "silk_dual", "circular_cd", "bottom_spectrum", "classic_horizontal"):
                ov = Image.new("RGBA", (320, 180), (0, 0, 0, 0))
                mv_renderer.draw_waveform_on_overlay(
                    ov, 320, 180, heights, wave_style=wk, color_label="cyber_blue_pink",
                    cd_center_x=260, cd_center_y=120, cd_diameter=60, enable_cd=True, wave_cy=120, wave_bot_y=165,
                )

            font = mv_renderer.load_font("", 22)
            for ek in ("soft_fade", "karaoke_sweep", "rolling_preview", "word_pop", "apple_scroll"):
                for bk in ("none", "frosted_pill", "cinema_bar"):
                    ov = Image.new("RGBA", (320, 180), (0, 0, 0, 0))
                    mv_renderer.draw_subtitle_on_overlay(
                        ov, 320, 180, t=1.0, subtitles=[(0.5, 2.5, "英文鍵值測試"), (3.0, 5.0, "下一句")],
                        word_timing_map={}, font_main=font, font_sub=font, font_preview=font,
                        subtitle_effect=ek, enable_glow=True, accent_rgb=(34, 211, 238),
                        sub_offset_x=0, sub_offset_y=0, is_live_preview=False, sub_backdrop=bk,
                    )
            # 額外驗證 9:16 直式 Apple Music 多行平滑滾動歌詞（5 行景深）
            ov_v = Image.new("RGBA", (360, 640), (0, 0, 0, 0))
            bbox_v = mv_renderer.draw_subtitle_on_overlay(
                ov_v, 360, 640, t=4.15,
                subtitles=[
                    (0.0, 2.0, "第一句遠景"),
                    (2.0, 4.0, "第二句上一行"),
                    (4.0, 6.0, "第三句主唱亮白 || English Sub"),
                    (6.0, 8.0, "第四句下一行"),
                    (8.0, 10.0, "第五句遠景"),
                ],
                word_timing_map={}, font_main=font, font_sub=font, font_preview=font,
                subtitle_effect="apple_scroll", enable_glow=True, accent_rgb=(34, 211, 238),
                sub_offset_x=0, sub_offset_y=0, is_live_preview=False, sub_backdrop="none",
            )
            self.assertIsNotNone(bbox_v)

            pillow_deprecations = [w for w in caught if "mode" in str(w.message) and "Pillow" in str(w.message)]
            self.assertEqual(pillow_deprecations, [], f"仍出現 Pillow mode 棄用警告：{pillow_deprecations}")

    def test_clamp_element_offset_keeps_elements_on_screen(self):
        cx, cy = cfg_mod.clamp_element_offset("cd", 1920, 1080, -1617, -764, cd_diameter=200)
        self.assertEqual((cx, cy), (-1617, -764))

        cx2, cy2 = cfg_mod.clamp_element_offset("cd", 1920, 1080, -9999, 9999, cd_diameter=200)
        self.assertGreater(cx2, -1900)
        self.assertLess(cy2, 500)

    def test_default_desktop_and_output_dir_resolution(self):
        real_desktop = cfg_mod.get_default_desktop_dir()
        self.assertTrue(os.path.isdir(real_desktop), f"Default desktop should exist: {real_desktop}")
        self.assertEqual(cfg_mod.resolve_valid_output_dir(""), real_desktop)

        # 若舊版設定指向不存在的 ~/Desktop（例如 Windows OneDrive 桌面），應自動導正至真實桌面
        legacy_desk = os.path.join(os.path.expanduser("~"), "Desktop")
        if not os.path.isdir(legacy_desk):
            self.assertEqual(cfg_mod.resolve_valid_output_dir(legacy_desk, create_if_missing=True), real_desktop)

        with tempfile.TemporaryDirectory() as td:
            nested = os.path.join(td, "custom_mv_out")
            self.assertFalse(os.path.isdir(nested))
            resolved = cfg_mod.resolve_valid_output_dir(nested, create_if_missing=True)
            self.assertEqual(resolved, nested)
            self.assertTrue(os.path.isdir(nested))

            # 驗證 API Key 絕不寫入 dreamer_config.json，且本機機密檔加解密往返一致
            saved_cfg = cfg_mod.normalize_config_for_save({"aspect_ratio": "16:9", "gemini_api_key": "AIzaSySecretTestKey123"})
            self.assertNotIn("gemini_api_key", saved_cfg)
            with mock.patch.dict(os.environ, {"DREAMER_CONFIG_DIR": td}, clear=False):
                self.assertTrue(cfg_mod.save_gemini_api_key_secret("AIzaSySecretTestKey123"))
                sec_file = cfg_mod.get_local_secrets_path()
                with open(sec_file, "r", encoding="utf-8") as sf:
                    raw_sec = sf.read()
                self.assertNotIn("AIzaSySecretTestKey123", raw_sec)
                self.assertEqual(cfg_mod.load_gemini_api_key_secret(), "AIzaSySecretTestKey123")

    def test_atomic_compact_json_and_isolated_test_log_dir(self):
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "session.json")
            payload = {"song_title": "測試歌", "aligned_lines_cache": [{"start": 1.0, "end": 2.0, "text": "Hi"}]}
            self.assertTrue(cfg_mod.save_json_atomic(p, payload, compact=True))
            with open(p, "r", encoding="utf-8") as f:
                raw = f.read()
            self.assertNotIn("\n", raw)
            self.assertEqual(cfg_mod.load_json_safe(p), payload)

            # 確認測試日誌確實寫入暫存隔離資料夾，而非專案根目錄
            log_path = get_log_file_path()
            self.assertTrue(os.path.abspath(log_path).startswith(os.path.abspath(_TEST_LOG_DIR)))
            get_logger("test").info("isolated test log check")
            self.assertTrue(os.path.exists(log_path))


class TestRenderEngineEndToEnd(unittest.TestCase):
    @staticmethod
    def _make_test_assets(td: str, dur_sec: float = 1.5):
        wav_path = os.path.join(td, "tone.wav")
        sr = 22050
        n = int(sr * dur_sec)
        t = np.linspace(0.0, dur_sec, n, endpoint=False)
        sig = (np.sin(2 * np.pi * 440.0 * t) * 0.25 * 32767).astype(np.int16)
        with wave.open(wav_path, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sr)
            wf.writeframes(sig.tobytes())

        img_path = os.path.join(td, "bg.png")
        Image.new("RGB", (320, 180), (24, 36, 72)).save(img_path)
        return wav_path, img_path

    @staticmethod
    def _make_style_cfg():
        return {
            "aspect_ratio": "16:9",
            "wave_style": "symmetric_neon",
            "wave_color": "cyber_blue_pink",
            "font_size": 42,
            "custom_font": "",
            "subtitle_effect": "soft_fade",
            "sub_backdrop": "none",
            "enable_glow": False,
            "enable_gpu": False,
            "enable_cd": True,
            "cd_diameter": 160,
            "enable_wave": True,
            "enable_pb": True,
            "bg_dim": 15,
            "bg_blur": 0,
            "bg_motion": "breathe",
            "enable_vignette": False,
            "enable_scrim": False,
            "cd_offset_x": 0,
            "cd_offset_y": 0,
            "wave_offset_y": 0,
            "pb_offset_x": 0,
            "pb_offset_y": 0,
            "sub_offset_x": 0,
            "sub_offset_y": 0,
            "fps": 10,
            "quality_mode": "fast",
            "aligned_lines_cache": [],
        }

    def test_drain_result_queue_collects_late_results(self):
        import queue
        q = queue.Queue()
        q.put(("ok", 0, "c0.mp4"))
        q.put(("ok", 1, "c1.mp4"))
        results = {}
        done = {0: 0, 1: 0}
        totals = {0: 50, 1: 50}
        render_engine._drain_result_queue(q, results, done, totals)
        self.assertEqual(len(results), 2)
        self.assertEqual(done[0], 50)
        self.assertEqual(done[1], 50)

    def test_single_and_parallel_render_no_temp_mpy_leftover(self):
        with tempfile.TemporaryDirectory() as td:
            wav_path, img_path = self._make_test_assets(td, dur_sec=1.5)
            subs = [(0.1, 1.3, "測試渲染字幕")]
            cfg = self._make_style_cfg()

            out_single = os.path.join(td, "out_single.mp4")
            render_engine.render_mv_video(
                audio_path=wav_path,
                visual_path=img_path,
                cd_cover_path="",
                song_title="SingleSmoke",
                output_path=out_single,
                full_subtitles=subs,
                style_cfg=cfg,
                enable_parallel=False,
            )
            self.assertTrue(os.path.isfile(out_single))
            self.assertGreater(os.path.getsize(out_single), 5000)
            self.assertEqual([fn for fn in os.listdir(td) if "TEMP_MPY" in fn], [])

            out_par = os.path.join(td, "out_parallel.mp4")
            with mock.patch.object(render_engine, "choose_parallel_worker_count", return_value=2):
                render_engine.render_mv_video(
                    audio_path=wav_path,
                    visual_path=img_path,
                    cd_cover_path="",
                    song_title="ParallelSmoke",
                    output_path=out_par,
                    full_subtitles=subs,
                    style_cfg=cfg,
                    enable_parallel=True,
                )
            self.assertTrue(os.path.isfile(out_par))
            self.assertGreater(os.path.getsize(out_par), 5000)
            self.assertEqual([fn for fn in os.listdir(td) if "TEMP_MPY" in fn], [])


class TestStudioWorkspaceUI(unittest.TestCase):
    def test_session_dialog_defaults_and_workspace_reset_and_load_clamp(self):
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        from PyQt6.QtWidgets import QApplication
        import studio_app
        from ui_widgets import SessionChoiceDialog

        app = QApplication.instance() or QApplication([])

        # 1. 已輸出專案預設推薦「開啟全新工作區」，未輸出預設推薦「繼續上次編輯」
        dlg_done = SessionChoiceDialog("Find Me Here", 39, "song.mp3", last_rendered=True, last_rendered_at="2026-11-27 01:00")
        self.assertEqual(dlg_done.result_action, "new")
        self.assertTrue(dlg_done.chk_keep_style.isChecked())

        dlg_wip = SessionChoiceDialog("Draft Song", 12, "draft.mp3", last_rendered=False)
        self.assertEqual(dlg_wip.result_action, "resume")

        # 2. 載入極端手改偏移設定必須自動 clamp 到畫布邊界內；開新專案清空歌曲但保留風格
        win = studio_app.DreamerStudioWindow(prompt_session=False)
        win.save_last_config = lambda: None
        win.save_session_state = lambda: None
        try:
            win._apply_settings_dict({
                "aspect_ratio": "16:9",
                "wave_color": "solar_gold",
                "cd_offset_x": -99999,
                "cd_offset_y": 99999,
                "short_cd_offset_x_val": 99999,
            })
            self.assertGreater(win.cd_offset_x_val, -1900)
            self.assertLess(win.cd_offset_y_val, 500)
            self.assertLess(win.short_cd_offset_x_val, 1080)

            win.ent_song_title.setText("舊歌曲")
            win.txt_lyrics.setPlainText("00:01.00, 舊歌詞")
            win.start_new_workspace(confirm=False, keep_style=True, persist=False)
            self.assertEqual(win.ent_song_title.text(), "")
            self.assertEqual(win.txt_lyrics.toPlainText(), "")
            self.assertEqual(win.aligned_lines_cache, [])
            # 視覺色系仍保留為剛套用的烈陽璀璨金
            self.assertEqual(win.cb_color.currentText(), "烈陽璀璨金")

            # _collect_render_style_cfg 應產出純英文 key
            rcfg = win._collect_render_style_cfg()
            self.assertEqual(rcfg["aspect_ratio"], "16:9")
            self.assertEqual(rcfg["wave_color"], "solar_gold")
            self.assertIn(rcfg["bg_motion"], ("breathe", "beat_pulse", "cinema_pan", "stardust", "static"))
        finally:
            win.close()


class TestV22NewFeatures(unittest.TestCase):
    def test_cuda_vram_decision_and_mx550_guard(self):
        from core.hardware import choose_align_device_and_compute

        # 高顯存 RTX 8GB -> large-v3-turbo 走 cuda + float16
        dev, ct, badge = choose_align_device_and_compute("large-v3-turbo", {"has_cuda": True, "gpu_name": "RTX 4070", "vram_gb": 12.0})
        self.assertEqual((dev, ct), ("cuda", "float16"))
        self.assertIn("GPU CUDA", badge)

        # 低顯存 MX550 2GB -> small 允許 cuda int8，large-v3-turbo 防呆走 cpu int8
        dev_s, ct_s, _ = choose_align_device_and_compute("small", {"has_cuda": True, "gpu_name": "NVIDIA GeForce MX550", "vram_gb": 2.0})
        self.assertEqual((dev_s, ct_s), ("cuda", "int8"))
        dev_l, ct_l, badge_l = choose_align_device_and_compute("large-v3-turbo", {"has_cuda": True, "gpu_name": "NVIDIA GeForce MX550", "vram_gb": 2.0})
        self.assertEqual((dev_l, ct_l), ("cpu", "int8"))
        self.assertIn("防呆", badge_l)

        # 無顯卡 -> cpu int8
        dev_n, ct_n, _ = choose_align_device_and_compute("small", {"has_cuda": False, "gpu_name": "", "vram_gb": 0.0})
        self.assertEqual((dev_n, ct_n), ("cpu", "int8"))

    def test_lrclib_response_parsing(self):
        import io
        import json
        from core.lrclib import search_lrclib

        sample_json = json.dumps([
            {
                "trackName": "Test Song",
                "artistName": "Dreamer",
                "albumName": "Album",
                "duration": 215,
                "syncedLyrics": "[00:05.00] Hello world",
                "plainLyrics": "Hello world",
            }
        ]).encode("utf-8")

        class _FakeResp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        with mock.patch("urllib.request.urlopen", return_value=_FakeResp(sample_json)):
            res = search_lrclib("Test Song")
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["track_name"], "Test Song")
        self.assertTrue(res[0]["has_synced"])

    def test_youtube_thumbnail_generation(self):
        from core.thumbnail import generate_youtube_thumbnail

        with tempfile.TemporaryDirectory() as td:
            bg = os.path.join(td, "cover.png")
            Image.new("RGB", (640, 360), (20, 45, 90)).save(bg)
            out = os.path.join(td, "thumb.jpg")
            generate_youtube_thumbnail(bg, out, song_title="Find Me Here", color_key="cyber_blue_pink")
            self.assertTrue(os.path.isfile(out))
            with Image.open(out) as im:
                self.assertEqual(im.size, (1280, 720))

    def test_beat_chorus_analyzer_and_storyboard_blend(self):
        from core.beat_analyzer import (
            analyze_audio_rhythm,
            plan_storyboard_schedule,
            sample_rhythm_at,
            sample_storyboard_blend,
        )

        # 合成 24 秒 120 BPM（每 0.5 秒一記鼓點）音訊，其中 10~18 秒為高能量副歌段
        sr = 22050
        dur = 24.0
        n = int(sr * dur)
        t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float32)
        y = 0.05 * np.sin(2.0 * np.pi * 220.0 * t)
        # 10~18 秒副歌增幅
        chorus_mask = (t >= 10.0) & (t <= 18.0)
        y[chorus_mask] += 0.35 * np.sin(2.0 * np.pi * 440.0 * t[chorus_mask])
        # 每 0.5 秒加入短促鼓點脈衝
        for bt in np.arange(0.5, dur - 0.5, 0.5):
            idx0 = int(bt * sr)
            idx1 = min(n, idx0 + int(0.04 * sr))
            env = np.exp(-np.linspace(0, 6, idx1 - idx0, dtype=np.float32))
            y[idx0:idx1] += 0.55 * env * np.sin(2.0 * np.pi * 90.0 * np.linspace(0, 0.04, idx1 - idx0, dtype=np.float32))

        rhythm = analyze_audio_rhythm(y, sr=sr, duration=dur)
        self.assertGreaterEqual(rhythm["bpm"], 110.0)
        self.assertLessEqual(rhythm["bpm"], 130.0)
        self.assertGreater(len(rhythm["beats"]), 20)
        self.assertTrue(len(rhythm["chorus_ranges"]) >= 1)

        # 14 秒處應落入副歌段
        _, is_ch = sample_rhythm_at(rhythm, 14.0)
        self.assertTrue(is_ch)

        sched = plan_storyboard_schedule(3, dur, rhythm)
        self.assertGreaterEqual(len(sched), 3)
        # 驗證切換前 0.3 秒處確實回傳平滑過渡 alpha (0 < a < 1)
        cut_t = sched[0][1]
        ia, ib, alpha = sample_storyboard_blend(sched, cut_t - 0.3, crossfade_sec=1.0)
        self.assertIsNotNone(ib)
        self.assertGreater(alpha, 0.0)
        self.assertLess(alpha, 1.0)


        # 驗證手動指定切點 [0.0, 8.0, 16.0] 完全尊重使用者輸入
        sched_manual = plan_storyboard_schedule(3, dur, rhythm, manual_starts=[0.0, 8.0, 16.0])
        self.assertEqual(sched_manual, [(0.0, 8.0, 0), (8.0, 16.0, 1), (16.0, 24.0, 2)])

    def test_cinema_letterbox_intro_card_and_kinetic_chorus_render(self):
        # 驗證寬銀幕黑邊、開場 4 秒標題卡、[! ] 高潮標記解析與副歌 Kinetic 渲染皆正常且零 Pillow 警告
        clean_t, is_tag = mv_renderer._strip_climax_marker("[!] 副歌炸裂高潮句")
        self.assertEqual(clean_t, "副歌炸裂高潮句")
        self.assertTrue(is_tag)

        ov = Image.new("RGBA", (640, 360), (0, 0, 0, 0))
        mv_renderer.draw_cinema_letterbox_on_overlay(ov, 640, 360, accent_rgb=(34, 211, 238))
        # 頂部像素應為電影黑邊 (4, 5, 9, 252)
        self.assertEqual(ov.getpixel((320, 5))[:3], (4, 5, 9))

        f_main = mv_renderer.load_font("", 28)
        f_sub = mv_renderer.load_font("", 16)
        mv_renderer.draw_intro_title_card_on_overlay(ov, 640, 360, t=1.5, song_title="Find Me Here", font_title=f_main, font_sub=f_sub)
        bbox = mv_renderer.draw_subtitle_on_overlay(
            ov, 640, 360, t=1.2,
            subtitles=[(0.5, 3.0, "[!] 副歌高潮爆發")],
            word_timing_map={}, font_main=f_main, font_sub=f_sub, font_preview=f_sub,
            subtitle_effect="soft_fade", enable_glow=False, accent_rgb=(34, 211, 238),
            sub_offset_x=0, sub_offset_y=0, is_chorus=True, beat_pulse=0.85,
        )
        self.assertIsNotNone(bbox)

        # 驗證 7 套主題預設包含寬銀幕電影模式並可正常套用
        self.assertIn("🎥 2.35:1 寬銀幕電影", mv_renderer.BUILT_IN_PRESETS)
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        from PyQt6.QtWidgets import QApplication
        import studio_app
        from ui_widgets import StoryboardEditorDialog

        app = QApplication.instance() or QApplication([])
        win = studio_app.DreamerStudioWindow(prompt_session=False)
        win.save_last_config = lambda: None
        win.save_session_state = lambda: None
        try:
            win.apply_builtin_preset("🎥 2.35:1 寬銀幕電影", force_full=True)
            self.assertTrue(win.sw_letterbox.isChecked())
            self.assertTrue(win.sw_intro_card.isChecked())
            self.assertFalse(win.sw_cd.isChecked())
            dlg = StoryboardEditorDialog(items=[], rhythm_data={"bpm": 122.0, "chorus_ranges": [(42.0, 72.0)]}, duration=180.0, parent=win)
            self.assertEqual(dlg.list_items.count(), 0)
            dlg.close()
        finally:
            win.close()

    def test_cuda_load_ok_but_cublas_runtime_fail_falls_back_to_cpu_and_succeeds(self):
        # 模擬「顯卡載入模型成功，但推論時爆 Library cublas64_12.dll is not found」情境
        class _FakeWord:
            def __init__(self, w, s, e):
                self.word = w
                self.start = s
                self.end = e
                self.probability = 0.9

        class _FakeSeg:
            def __init__(self, s, e, txt):
                self.start = s
                self.end = e
                self.words = [_FakeWord(txt, s, e)]

        class _FakeResult:
            def __init__(self, segs):
                self.segments = segs

        class _BrokenCudaModel:
            def align(self, *args, **kwargs):
                raise RuntimeError("Library cublas64_12.dll is not found or cannot be loaded")

        class _GoodCpuModel:
            def __init__(self):
                self.seen_text = None

            def align(self, audio, text, *args, **kwargs):
                self.seen_text = text
                return _FakeResult([_FakeSeg(0.5, 2.0, "Find me here"), _FakeSeg(2.2, 3.8, "Call me")])

        cpu_mdl = _GoodCpuModel()
        calls = []

        def _fake_load(model_size="small", backend="faster-whisper", progress_callback=None, force_cpu=False):
            calls.append(force_cpu)
            return cpu_mdl if force_cpu else _BrokenCudaModel()

        dummy_audio = np.zeros(16000 * 5, dtype=np.float32)
        orig_disabled = lyrics_aligner._CUDA_DISABLED
        try:
            lyrics_aligner._CUDA_DISABLED = False
            with mock.patch.object(lyrics_aligner, "load_audio_16k", return_value=dummy_audio), \
                 mock.patch.object(lyrics_aligner, "_load_alignment_model", side_effect=_fake_load):
                res = lyrics_aligner.align_lyrics("fake.mp3", "[!] Find me here\n★ Call me", model_size="small")
            self.assertEqual(calls, [False, True])
            self.assertTrue(lyrics_aligner._CUDA_DISABLED)
            self.assertEqual(len(res["lines"]), 2)
            # 確認送進 Whisper 對齊的文字已剝離 [!] 與 ★，同時輸出行仍保留使用者原標記供高潮渲染用
            self.assertEqual(cpu_mdl.seen_text, "Find me here\nCall me")
            self.assertEqual(res["lines"][0]["text"], "[!] Find me here")
        finally:
            lyrics_aligner._CUDA_DISABLED = orig_disabled

    def test_climax_markers_stripped_from_srt_lrc_ass_and_blank_lrc_ends_prev_line(self):
        # 1. 高潮標記絕不外洩到 SRT / LRC / ASS 匯出檔
        items = [
            {"start": 1.0, "end": 3.0, "text": "[!] Find me here || 在這找到我", "words": []},
            {"start": 4.0, "end": 6.0, "text": "★ Call me", "words": []},
        ]
        srt = lyrics_aligner.format_srt(items)
        lrc = lyrics_aligner.format_lrc(items)
        ass = lyrics_aligner.format_ass(items)
        for out in (srt, lrc, ass):
            self.assertNotIn("[!]", out)
            self.assertNotIn("★", out)
            self.assertIn("Find me here", out)
            self.assertIn("Call me", out)

        # 2. LRC 空白時間戳（如 [00:19.00]）必須結束上一句，不讓間奏一直掛著上一句！
        lrc_with_gap = (
            "[00:15.80] 上一句歌詞\n"
            "[00:19.00]\n"
            "[00:22.10] 下一句歌詞\n"
        )
        parsed = lyrics_aligner.parse_any_subtitles(lrc_with_gap)
        self.assertEqual(len(parsed), 2)
        self.assertAlmostEqual(parsed[0][0], 15.80, places=2)
        self.assertAlmostEqual(parsed[0][1], 19.00, places=2)
        self.assertAlmostEqual(parsed[1][0], 22.10, places=2)

    def test_storyboard_video_local_start_and_cut_pruning(self):
        from core.beat_analyzer import plan_storyboard_schedule, sample_storyboard_blend_ex

        # 1. 驗證分鏡影片跨過 10.0s 切換點完全連貫無回跳：
        #    9.05s 淡入起點 (local=0.00s) -> 9.50s (0.45s) -> 9.99s (0.94s) -> 10.00s (0.95s) -> 10.05s (1.00s)
        sched = [(0.0, 10.0, 0), (10.0, 20.0, 1)]
        ia0, sa0, ib0, sb0, a0 = sample_storyboard_blend_ex(sched, 9.05, crossfade_sec=0.95)
        self.assertEqual((ia0, ib0), (0, 1))
        self.assertAlmostEqual(9.05 - sb0, 0.00, places=2)

        ia1, _, ib1, sb1, _ = sample_storyboard_blend_ex(sched, 9.50, crossfade_sec=0.95)
        self.assertEqual((ia1, ib1), (0, 1))
        self.assertAlmostEqual(9.50 - sb1, 0.45, places=2)

        _, _, ib2, sb2, _ = sample_storyboard_blend_ex(sched, 9.99, crossfade_sec=0.95)
        local_before_cut = 9.99 - sb2
        self.assertEqual(ib2, 1)
        self.assertAlmostEqual(local_before_cut, 0.94, places=2)

        ia3, sa3, ib3, _, _ = sample_storyboard_blend_ex(sched, 10.00, crossfade_sec=0.95)
        local_at_cut = 10.00 - sa3
        self.assertEqual(ia3, 1)
        self.assertIsNone(ib3)
        self.assertAlmostEqual(local_at_cut, 0.95, places=2)
        self.assertAlmostEqual(local_at_cut - local_before_cut, 0.01, places=3)

        # 2. 過多切點時必須裁剪至 target_cuts（與註解一致）
        fake_rhythm = {"beats": [], "section_cuts": [10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 70.0, 80.0, 90.0]}
        pruned = plan_storyboard_schedule(2, 100.0, fake_rhythm)
        # 100s / 24s ≈ 4 段 (target_cuts = 3)
        self.assertLessEqual(len(pruned), 5)

    def test_ending_effects_crt_and_vortex_frames_and_sfx(self):
        import wave
        from core.ending_sfx import synthesize_ending_sfx_wav
        from core.config import normalize_ending_effect_key, normalize_config_for_save, migrate_config_for_ui

        # 1. Config 雙向 key/label 正規化
        self.assertEqual(normalize_ending_effect_key("📺 CRT 電視關機 (0.45s)"), "crt_off")
        self.assertEqual(normalize_ending_effect_key("🌀 中心漩渦坍縮 (0.60s)"), "vortex_collapse")
        self.assertEqual(normalize_ending_effect_key("無 (自然淡出)"), "none")
        saved = normalize_config_for_save({"ending_effect": "📺 CRT 電視關機 (0.45s)"})
        self.assertEqual(saved["ending_effect"], "crt_off")
        migrated = migrate_config_for_ui(saved)
        self.assertEqual(migrated["ending_effect"], "📺 CRT 電視關機 (0.45s)")

        # 2. 視覺幀驗證：CRT 三階段 (壓扁色差 -> 柔邊電子束 -> 中心餘暉光點 -> 純黑)
        frame = np.full((360, 640, 3), 140, dtype=np.uint8)
        frame[:180, :320] = (200, 80, 60)
        frame[180:, 320:] = (60, 120, 210)

        before = mv_renderer.apply_ending_effect_to_frame(frame, t=9.0, effect_start=9.55, ending_effect="crt_off")
        self.assertTrue(np.array_equal(before, frame))

        # CRT Phase 1 (dt=0.16s): 上下純黑、中間壓扁高亮帶
        crt_p1 = mv_renderer.apply_ending_effect_to_frame(frame, t=9.55 + 0.16, effect_start=9.55, ending_effect="crt_off")
        self.assertEqual(crt_p1.shape, frame.shape)
        self.assertEqual(int(crt_p1[5, 320].max()), 0)
        self.assertEqual(int(crt_p1[-6, 320].max()), 0)
        self.assertGreater(int(crt_p1[180, 320].mean()), 180)

        # CRT Phase 2 (dt=0.32s): 中心高亮電子束、最左右邊緣已收縮成黑
        crt_p2 = mv_renderer.apply_ending_effect_to_frame(frame, t=9.55 + 0.32, effect_start=9.55, ending_effect="crt_off")
        self.assertEqual(int(crt_p2[180, 4].max()), 0)
        self.assertGreater(int(crt_p2[180, 320].max()), 200)

        # CRT Phase 3 (dt=0.41s): 中心餘暉星點仍亮、外圍純黑
        crt_p3 = mv_renderer.apply_ending_effect_to_frame(frame, t=9.55 + 0.41, effect_start=9.55, ending_effect="crt_off")
        self.assertEqual(int(crt_p3[10, 10].max()), 0)
        self.assertGreater(int(crt_p3[180, 320].max()), 80)

        # CRT 結束後 (dt>=0.45s): 純黑 #000000
        crt_end = mv_renderer.apply_ending_effect_to_frame(frame, t=9.55 + 0.46, effect_start=9.55, ending_effect="crt_off")
        self.assertEqual(int(crt_end.max()), 0)

        # Vortex 中段 (dt=0.30s): 邊角被純黑暗角吞噬、中心雙線性漩渦仍高亮
        vtx_mid = mv_renderer.apply_ending_effect_to_frame(frame, t=9.40 + 0.30, effect_start=9.40, ending_effect="vortex_collapse")
        self.assertEqual(int(vtx_mid[2, 2].max()), 0)
        self.assertGreater(int(vtx_mid[180, 320].max()), 40)
        vtx_end = mv_renderer.apply_ending_effect_to_frame(frame, t=9.40 + 0.61, effect_start=9.40, ending_effect="vortex_collapse")
        self.assertEqual(int(vtx_end.max()), 0)

        # 3. 內建合成 SFX WAV 驗證：嚴格對齊畫面時長 (0.45s / 0.60s) 且尾點歸零無爆音
        with tempfile.TemporaryDirectory() as td:
            for fx_key, exp_dur in (("crt_off", 0.45), ("vortex_collapse", 0.60)):
                wav_p = os.path.join(td, f"{fx_key}.wav")
                res_p = synthesize_ending_sfx_wav(fx_key, wav_p)
                self.assertEqual(res_p, wav_p)
                self.assertTrue(os.path.isfile(wav_p))
                with wave.open(wav_p, "rb") as wf:
                    self.assertEqual(wf.getnchannels(), 2)
                    self.assertEqual(wf.getframerate(), 44100)
                    actual_dur = wf.getnframes() / float(wf.getframerate())
                    self.assertAlmostEqual(actual_dur, exp_dur, places=3)
                    raw = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16)
                    self.assertEqual(int(raw[-1]), 0)
                    self.assertEqual(int(raw[-2]), 0)

    def test_render_mv_video_ending_fx_e2e_crt_black_tail_and_vortex_short(self):
        import wave
        from core.render_engine import render_mv_video

        with tempfile.TemporaryDirectory() as td:
            # 產生 2.0 秒 44.1kHz 高響度（模擬 Suno -2dB 大音量母帶）立體聲 WAV 與 640x360 測試背景圖
            sr = 44100
            dur = 2.0
            t = np.linspace(0.0, dur, int(sr * dur), endpoint=False, dtype=np.float32)
            tone = (0.78 * np.sin(2.0 * np.pi * 440.0 * t)).astype(np.float32)
            pcm = (np.clip(np.stack([tone, tone], axis=1), -1.0, 1.0) * 32767.0).astype(np.int16)
            wav_path = os.path.join(td, "song.wav")
            with wave.open(wav_path, "wb") as wf:
                wf.setnchannels(2)
                wf.setsampwidth(2)
                wf.setframerate(sr)
                wf.writeframes(pcm.tobytes())

            bg_path = os.path.join(td, "bg.png")
            Image.new("RGB", (640, 360), (40, 110, 190)).save(bg_path)

            # A. 16:9 + CRT 電視關機 + 內建音效 + 2.5s 黑屏緩衝 -> 總長應約 4.5s，且最後幀為純黑
            out_crt = os.path.join(td, "out_crt.mp4")
            style_crt = {
                "aspect_ratio": "16:9",
                "wave_style": "bottom_spectrum",
                "wave_color": "cyber_blue_pink",
                "font_size": 42,
                "subtitle_effect": "soft_fade",
                "sub_backdrop": "none",
                "enable_glow": False,
                "enable_gpu": False,
                "enable_cd": False,
                "cd_diameter": 200,
                "enable_wave": True,
                "enable_pb": False,
                "custom_font": "",
                "cd_offset_x": 0,
                "cd_offset_y": 0,
                "pb_offset_x": 0,
                "pb_offset_y": 0,
                "sub_offset_x": 0,
                "sub_offset_y": 0,
                "wave_offset_y": 0,
                "bg_dim": 15,
                "bg_blur": 0,
                "bg_motion": "static",
                "enable_vignette": False,
                "enable_scrim": False,
                "fps": 12,
                "quality_mode": "fast",
                "ending_effect": "crt_off",
                "enable_ending_sfx": True,
                "ending_sfx_path": "",
                "enable_end_black_tail": True,
            }
            render_mv_video(
                audio_path=wav_path,
                visual_path=bg_path,
                cd_cover_path="",
                song_title="CRT Test",
                output_path=out_crt,
                full_subtitles=[(0.1, 1.5, "CRT Testing")],
                style_cfg=style_crt,
                enable_parallel=False,
            )
            self.assertTrue(os.path.isfile(out_crt))
            from core.audio_io import load_audio_mono_ffmpeg
            from moviepy import VideoFileClip
            arr_crt, dur_crt = load_audio_mono_ffmpeg(out_crt, sr=44100)
            self.assertGreaterEqual(dur_crt, 4.2)
            self.assertLessEqual(dur_crt, 4.8)
            self.assertLess(float(np.max(np.abs(arr_crt))), 0.995)
            vc = VideoFileClip(out_crt, audio=False)
            try:
                tail_frame = vc.get_frame(4.0)
                self.assertLess(int(tail_frame.max()), 16)
            finally:
                render_engine._safe_close_clip(vc)

            # B. 9:16 短片 + 中心漩渦坍縮 + 即使勾了 enable_end_black_tail 也絕不加 2.5s 黑屏 -> 總長應約 2.0s 且無爆音
            out_vtx = os.path.join(td, "out_vtx_short.mp4")
            style_vtx = dict(style_crt)
            style_vtx["aspect_ratio"] = "9:16"
            style_vtx["ending_effect"] = "vortex_collapse"
            render_mv_video(
                audio_path=wav_path,
                visual_path=bg_path,
                cd_cover_path="",
                song_title="Vortex Short",
                output_path=out_vtx,
                full_subtitles=[(0.1, 1.4, "Vortex Test")],
                style_cfg=style_vtx,
                enable_parallel=False,
            )
            self.assertTrue(os.path.isfile(out_vtx))
            arr_vtx, dur_vtx = load_audio_mono_ffmpeg(out_vtx, sr=44100)
            self.assertGreaterEqual(dur_vtx, 1.8)
            self.assertLessEqual(dur_vtx, 2.3)
            self.assertLess(float(np.max(np.abs(arr_vtx))), 0.995)

    def test_auto_chorus_short_range_preview_10s_and_color_matcher(self):
        from core.beat_analyzer import suggest_preview_10s_range, suggest_short_chorus_range
        from core.color_matcher import suggest_theme_from_image

        # 1. 第一段副歌 42.0~76.0s，每 0.5s 一記重拍 -> 自動挑副歌前 1s (~41.0s) 起算，長度落在 30~45s 且吸附重拍
        beats = [round(i * 0.5, 2) for i in range(360)]
        rhythm = {"bpm": 120.0, "beats": beats, "chorus_ranges": [(42.0, 76.0), (110.0, 145.0)]}
        s_t, e_t = suggest_short_chorus_range(rhythm, duration=180.0)
        self.assertGreaterEqual(s_t, 40.0)
        self.assertLessEqual(s_t, 42.0)
        self.assertGreaterEqual(e_t - s_t, 30.0)
        self.assertLessEqual(e_t - s_t, 45.0)
        # 起終點應落在 0.5s 節拍格上
        self.assertAlmostEqual((s_t * 2) % 1.0, 0.0, places=2)
        self.assertAlmostEqual((e_t * 2) % 1.0, 0.0, places=2)

        # 2. 10 秒副歌精華試看：應落於第一段副歌附近且精準 10 秒
        ps, pe = suggest_preview_10s_range(rhythm, duration=180.0)
        self.assertAlmostEqual(pe - ps, 10.0, places=1)
        self.assertGreaterEqual(ps, 40.5)
        self.assertLessEqual(ps, 43.0)

        # 3. 背景自動取色推薦最搭主題（純金暖圖 -> 烈陽璀璨金；翠綠森林圖 -> 翡翠極光綠；雙色藍粉圖 -> 賽博藍粉；黑白極簡圖 -> 純淨亮白）
        gold_im = Image.new("RGB", (128, 128), (245, 180, 30))
        self.assertEqual(suggest_theme_from_image(gold_im)["theme_label"], "烈陽璀璨金")

        green_im = Image.new("RGB", (128, 128), (30, 195, 130))
        self.assertEqual(suggest_theme_from_image(green_im)["theme_label"], "翡翠極光綠")

        bw_im = Image.new("RGB", (128, 128), (110, 110, 110))
        self.assertEqual(suggest_theme_from_image(bw_im)["theme_label"], "純淨亮白")

        cyber_im = Image.new("RGB", (128, 128), (20, 200, 235))
        cyber_arr = np.array(cyber_im)
        cyber_arr[:, 64:] = (240, 70, 175)
        self.assertEqual(suggest_theme_from_image(Image.fromarray(cyber_arr))["theme_label"], "賽博藍粉")

    def test_preflight_checks_all_warnings_estimates_and_dialog(self):
        from core.preflight import run_export_preflight

        with tempfile.TemporaryDirectory() as td:
            aud = os.path.join(td, "a.mp3")
            vis = os.path.join(td, "v.png")
            with open(aud, "wb") as f:
                f.write(b"0")
            # 很亮的純白背景圖（測試亮背景對比度警告）
            bright_bg = Image.new("RGB", (320, 180), (245, 245, 245))
            bright_bg.save(vis)

            style_cfg = {
                "aspect_ratio": "16:9",
                "sub_backdrop": "none",
                "bg_dim": 0,
                "enable_scrim": False,
                "sub_offset_y": 0,
                "fps": 30,
                "quality_mode": "hq",
                "enable_gpu": False,
                "custom_font": os.path.join(td, "missing_font.ttf"),
                "ending_effect": "crt_off",
            }
            # 故意把 9:16 字幕往下移進底部說明欄 (+420px)、且有紅字、重疊與超時歌詞
            short_cfg = dict(style_cfg)
            short_cfg.update({
                "aspect_ratio": "9:16",
                "enable_cd": True,
                "cd_diameter": 200,
                "cd_offset_x": 0,
                "cd_offset_y": 0,
                "sub_offset_x": 0,
                "sub_offset_y": 420,
                "font_size": 56,
            })
            subs_ln = [
                (1.0, 5.0, "第一句", 1),
                (4.2, 8.0, "與上一句重疊", 2),
                (62.0, 66.0, "超過音訊長度", 3),
            ]
            rep = run_export_preflight(
                audio_path=aud,
                visual_path=vis,
                audio_duration=60.0,
                subtitles_with_ln=subs_ln,
                unmatched_lines={2},
                style_cfg=style_cfg,
                include_main=True,
                include_short=True,
                short_range=(10.0, 42.0),
                short_cfg=short_cfg,
                bg_preview_image=bright_bg,
            )
            codes = {it.code for it in rep.issues}
            self.assertFalse(rep.has_errors)
            self.assertIn("missing_optional_file", codes)
            self.assertIn("unmatched_lyrics", codes)
            self.assertIn("lyrics_overlap", codes)
            self.assertIn("lyrics_over_duration", codes)
            self.assertIn("bright_subtitle_bg", codes)
            self.assertIn("shorts_sub_unsafe", codes)
            self.assertGreater(rep.est_time_high_sec, rep.est_time_low_sec)
            self.assertGreater(rep.est_size_high_mb, rep.est_size_low_mb)

            # 每一條警告都必須附有可跳轉動作
            for iss in rep.issues:
                self.assertTrue(bool(iss.jump_action))

            # 驗證 PreflightDialog 可無錯建立並觸發跳轉與 10 秒試看
            os.environ["QT_QPA_PLATFORM"] = "offscreen"
            from PyQt6.QtWidgets import QApplication
            from ui_widgets import PreflightDialog

            app = QApplication.instance() or QApplication([])
            dlg = PreflightDialog(rep, allow_10s_preview=True)
            dlg._trigger_jump("lyric_line", 2)
            self.assertEqual(dlg.result_action, "jump")
            self.assertEqual(dlg.jump_spec, ("lyric_line", 2))
            dlg.close()

            # 驗證單獨輸出 9:16 短片（區間 30~60s）時：
            # 區間外的紅字/重疊/超時歌詞、以及主片 16:9 的無底框亮背景設定皆不應誤報！
            short_clean_cfg = dict(short_cfg)
            short_clean_cfg["sub_backdrop"] = "frosted_pill"
            short_clean_cfg["sub_offset_y"] = 0
            subs_mixed = [
                (2.0, 6.0, "區間外紅字", 1),
                (5.0, 9.0, "區間外重疊", 2),
                (35.0, 40.0, "短片內正常句", 3),
                (41.0, 46.0, "短片內正常句2", 4),
                (125.0, 130.0, "區間外超時", 5),
            ]
            rep_short_only = run_export_preflight(
                audio_path=aud,
                visual_path=vis,
                audio_duration=120.0,
                subtitles_with_ln=subs_mixed,
                unmatched_lines={1, 2},
                style_cfg=style_cfg,
                include_main=False,
                include_short=True,
                short_range=(30.0, 60.0),
                short_cfg=short_clean_cfg,
                bg_preview_image=bright_bg,
            )
            short_codes = {it.code for it in rep_short_only.issues}
            self.assertNotIn("unmatched_lyrics", short_codes)
            self.assertNotIn("lyrics_overlap", short_codes)
            self.assertNotIn("lyrics_over_duration", short_codes)
            self.assertNotIn("bright_subtitle_bg", short_codes)
            self.assertNotIn("shorts_sub_unsafe", short_codes)

    def test_short_cta_overlay_styles_timings_config_and_clamping(self):
        # 1. 設定鍵值正規化與往返遷移
        raw = {
            "short_cta_style": "🔴 YouTube 經典紅白",
            "short_cta_timing": "僅在結尾提示 (最後 4 秒)",
        }
        v2 = cfg_mod.normalize_config_for_save(raw)
        self.assertEqual(v2["short_cta_style"], "youtube_red")
        self.assertEqual(v2["short_cta_timing"], "ending")
        restored = cfg_mod.migrate_config_for_ui(v2)
        self.assertEqual(restored["short_cta_style"], "🔴 YouTube 經典紅白")
        self.assertEqual(restored["short_cta_timing"], "僅在結尾提示 (最後 4 秒)")

        # 2. 邊界限制檢查（不可拖出 9:16 畫布外，按讚與訂閱各自獨立）
        for tgt in ("cta_like", "cta_sub"):
            cx_min, cy_min = cfg_mod.clamp_element_offset(tgt, 1080, 1920, -5000, -5000)
            cx_max, cy_max = cfg_mod.clamp_element_offset(tgt, 1080, 1920, 5000, 5000)
            self.assertGreater(cx_max, cx_min)
            self.assertGreater(cy_max, cy_min)

        # 3. 橫式 16:9 不應繪製短片 CTA
        font_cta = mv_renderer.load_font("", 24)
        ov_169 = Image.new("RGBA", (640, 360), (0, 0, 0, 0))
        res_169 = mv_renderer.draw_short_cta_on_overlay(
            ov_169, 640, 360, t=26.0, duration=30.0, font_cta=font_cta,
            cta_style="youtube_red", cta_timing="ending",
        )
        self.assertIsNone(res_169)
        self.assertEqual(int(np.array(ov_169)[:, :, 3].max()), 0)

        # 4. 9:16 結尾 4 秒時機：輸出模式下前段（含倒數第 5 秒）不顯示，最後 4 秒與暫停預覽模式可見並回傳雙點命中框
        ov_early = Image.new("RGBA", (540, 960), (0, 0, 0, 0))
        self.assertIsNone(mv_renderer.draw_short_cta_on_overlay(
            ov_early, 540, 960, t=25.0, duration=30.0, font_cta=font_cta,
            cta_style="youtube_red", cta_timing="ending", is_live_preview=False,
        ))
        ov_preview = Image.new("RGBA", (540, 960), (0, 0, 0, 0))
        bboxes_prev = mv_renderer.draw_short_cta_on_overlay(
            ov_preview, 540, 960, t=5.0, duration=30.0, font_cta=font_cta,
            cta_style="youtube_red", cta_timing="ending", is_live_preview=True,
        )
        self.assertIsInstance(bboxes_prev, dict)
        # 右側按讚位於右半側中段（對齊 YT 手機版按讚鈕左方）
        self.assertGreater(bboxes_prev["like"][0], 270)
        # 左下訂閱位於左半側下半部（對齊 YT 手機版左下訂閱鈕上方）
        self.assertLess(bboxes_prev["sub"][0], 270)
        self.assertGreater(bboxes_prev["sub"][1], 600)

        # 5. 三套風格 + 三種時機於 9:16 皆能正常繪製右側按讚＋左下訂閱雙點引導
        for st_key in ("youtube_red", "neon_glass", "minimal_glow"):
            for tm_key in ("ending", "periodic", "always"):
                ov = Image.new("RGBA", (540, 960), (0, 0, 0, 0))
                bboxes = mv_renderer.draw_short_cta_on_overlay(
                    ov, 540, 960, t=26.2, duration=30.0, font_cta=font_cta,
                    cta_style=st_key, cta_timing=tm_key, beat_pulse=0.6, is_live_preview=False,
                )
                self.assertIsInstance(bboxes, dict, f"CTA should draw for {st_key}/{tm_key}")
                arr = np.array(ov)
                self.assertGreater(int(arr[:, 270:, 3].max()), 150)
                self.assertGreater(int(arr[600:, :270, 3].max()), 150)

    def test_missing_lyrics_vocal_detection_dialog_and_chronological_insert(self):
        # 1. 空檔計算
        gaps_empty = lyrics_aligner.find_uncovered_time_gaps([], duration=30.0)
        self.assertEqual(gaps_empty, [(0.0, 30.0)])

        existing = [
            (2.0, 6.0, "第一句原本就有"),
            (16.0, 20.0, "第三句原本就有"),
        ]
        gaps = lyrics_aligner.find_uncovered_time_gaps(existing, duration=28.0, min_gap_sec=1.6)
        self.assertEqual(gaps, [(0.0, 2.0), (6.0, 16.0), (20.0, 28.0)])

        # 2. 繁體轉換與幻覺過濾（含 MV 演職員表、版權聲明、重複鬼打牆與同音誤聽去重）
        self.assertEqual(lyrics_aligner.to_traditional_zh("黑夜里闪烁着星光"), "黑夜裡閃爍著星光")
        for bad_line in (
            "謝謝觀看請訂閱",
            "Thank you for watching",
            "啊啊啊啊啊啊啊",
            "作詞： 琥珀 詞曲 琥珀 詞曲 琥珀 詞曲 琥珀",
            "作詞？ 李宗盛 李宗盛 李宗盛 李宗盛 李宗盛",
            "未經許可,不得翻唱或使用",
            "字幕志願者 楊棟樑",
            "讓你願意在過 翁 禁 賭光 寇 關 寇 見 寇 哭 寇 寇 寇",
            "詞曲",
            "唱歌",
            "啊",
        ):
            self.assertTrue(
                lyrics_aligner._is_hallucinated_asr_line(bad_line),
                f"Expected hallucination filter to reject: {bad_line}",
            )
        self.assertFalse(lyrics_aligner._is_hallucinated_asr_line("繁星點亮這片夜空"))
        self.assertFalse(lyrics_aligner._is_hallucinated_asr_line("黑夜裡閃爍著星光"))
        # 驗證不以子字串或英文字母計數誤殺正常中／英文歌詞與副歌重複句
        for valid_lyric in (
            "為你寫下這首作曲的旋律",
            "不願只做別人的原唱或翻唱",
            "原唱 你的歌",
            "這段純音樂陪我走過黑夜",
            "深夜聽著李宗盛唱起舊情歌",
            "我愛你 我愛你 我愛你",
            "I can see the stars tonight shining in your eyes",
            "Hold me close and never let me go",
            "I will always be there for you",
            "Yeah yeah yeah yeah",
        ):
            self.assertFalse(
                lyrics_aligner._is_hallucinated_asr_line(valid_lyric),
                f"Normal lyric should NOT be filtered: {valid_lyric}",
            )
        # 整行純元資料詞與結構化演職員表行頭仍應攔截
        for credit_line in ("純音樂", "[純音樂]", "作曲：周杰倫", "原唱：某某", "作詞 琥珀"):
            self.assertTrue(
                lyrics_aligner._is_hallucinated_asr_line(credit_line),
                f"Credit/metadata line should be filtered: {credit_line}",
            )

        # 同音誤聽緊鄰既有中文歌詞（±4s 內）應判定為重複而非漏詞；但兩句不同英文歌詞絕不可誤判重複！
        self.assertTrue(
            lyrics_aligner._is_duplicate_of_nearby_line(
                "紅眼掉起 萬雷山河 誰敢笑我",
                89.3,
                91.5,
                [(91.89, 95.0, "紅顏釣起萬里山河，誰敢與我爭這一篇！")],
            )
        )
        self.assertFalse(
            lyrics_aligner._is_duplicate_of_nearby_line(
                "繁星點亮這片夜空",
                89.3,
                91.5,
                [(91.89, 95.0, "紅顏釣起萬里山河，誰敢與我爭這一篇！")],
            )
        )
        self.assertFalse(
            lyrics_aligner._is_duplicate_of_nearby_line(
                "I will always be there for you",
                12.5,
                15.5,
                [(9.0, 12.0, "Hold me close and never let me go")],
            )
        )
        self.assertTrue(
            lyrics_aligner._is_duplicate_of_nearby_line(
                "Hold me closer and never let me go",
                12.5,
                15.5,
                [(9.0, 12.0, "Hold me close and never let me go")],
            )
        )

        # 3. 模擬 Whisper 模型進行空檔掃描補詞（驗證不塞 prompt、VAD 參數、繁轉、幻覺／低信心／高壓縮過濾與去重）
        class _FakeWord:
            def __init__(self, word, start, end, prob=0.88):
                self.word = word
                self.start = start
                self.end = end
                self.probability = prob

        class _FakeSeg:
            def __init__(self, start, end, text, words, no_speech_prob=0.05, avg_logprob=-0.25, compression_ratio=1.1):
                self.start = start
                self.end = end
                self.text = text
                self.words = words
                self.no_speech_prob = no_speech_prob
                self.avg_logprob = avg_logprob
                self.compression_ratio = compression_ratio

        class _FakeInfo:
            language = "zh"

        class _FakeModel:
            def __init__(self):
                self.calls = 0
                self.seen_kwargs = []

            def transcribe_original(self, audio_slice, **kwargs):
                self.calls += 1
                self.seen_kwargs.append(dict(kwargs))
                dur_s = len(audio_slice) / 16000.0
                if dur_s >= 9.0:
                    # 中間 6.0~16.0s 空檔：一段真實漏詞（簡體）+ 多段幻覺／低信心／高壓縮比干擾
                    segs = [
                        _FakeSeg(
                            1.5, 4.8, "黑夜里闪烁着星光",
                            [_FakeWord("黑夜里", 1.5, 2.6), _FakeWord("闪烁着星光", 2.7, 4.8)],
                        ),
                        _FakeSeg(5.2, 6.2, "谢谢观看请订阅", [_FakeWord("谢谢观看", 5.2, 6.2)]),
                        _FakeSeg(6.4, 7.2, "作词 李宗盛 李宗盛 李宗盛", [_FakeWord("作词", 6.4, 7.2)]),
                        _FakeSeg(7.3, 8.0, "低信心雜訊句", [_FakeWord("低信心雜訊句", 7.3, 8.0, prob=0.20)]),
                        _FakeSeg(8.1, 8.8, "高壓縮比幻覺", [_FakeWord("高壓縮比幻覺", 8.1, 8.8)], compression_ratio=2.6),
                        _FakeSeg(8.9, 9.5, "低對數機率幻覺", [_FakeWord("低對數機率幻覺", 8.9, 9.5)], avg_logprob=-1.35),
                    ]
                    return iter(segs), _FakeInfo()
                return iter([]), _FakeInfo()

        # 非靜音假音訊（28 秒）
        t_arr = np.linspace(0.0, 28.0, 28 * 16000, endpoint=False, dtype=np.float32)
        dummy_audio = (0.12 * np.sin(2.0 * np.pi * 220.0 * t_arr)).astype(np.float32)
        fake_mdl = _FakeModel()

        with mock.patch.object(lyrics_aligner, "load_audio_16k", return_value=dummy_audio), \
             mock.patch.object(lyrics_aligner, "_load_alignment_model", return_value=fake_mdl):
            res = lyrics_aligner.detect_missing_lyrics(
                media_path="fake.mp3",
                existing_subtitles=existing,
                language="zh",
                model_size="small",
            )
        self.assertEqual(res["mode"], "gaps")
        self.assertEqual(res["gaps_scanned"], 3)
        self.assertTrue(all(kw.get("initial_prompt") is None for kw in fake_mdl.seen_kwargs))
        self.assertTrue(all(kw.get("vad_filter") is True for kw in fake_mdl.seen_kwargs))
        self.assertTrue(all(kw.get("no_repeat_ngram_size") == 3 for kw in fake_mdl.seen_kwargs))
        self.assertEqual(len(res["candidates"]), 1)
        cand = res["candidates"][0]
        self.assertEqual(cand["text"], "黑夜裡閃爍著星光")
        self.assertAlmostEqual(cand["start"], 7.5, places=1)
        self.assertAlmostEqual(cand["end"], 10.8, places=1)

        # 4. 驗證 MissingLyricsDialog 與 Studio 主視窗依時間順序補詞寫入
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        from PyQt6.QtWidgets import QApplication
        from ui_widgets import MissingLyricsDialog
        from studio_app import DreamerStudioWindow

        app = QApplication.instance() or QApplication([])
        previewed = []
        dlg = MissingLyricsDialog(
            candidates=res["candidates"],
            mode="gaps",
            meta_text="語言：zh",
            preview_cb=lambda a, b: previewed.append((a, b)),
        )
        dlg._trigger_preview(7.5, 10.8)
        self.assertEqual(previewed, [(7.5, 10.8)])
        dlg._row_controls[0][1].setText("黑夜裡閃爍著微光")
        dlg._apply_selection()
        self.assertEqual(len(dlg.selected_items), 1)
        self.assertEqual(dlg.selected_items[0]["text"], "黑夜裡閃爍著微光")
        self.assertTrue(dlg.mark_as_review)
        dlg.close()

        win = DreamerStudioWindow(prompt_session=False)
        win.save_last_config = lambda: None
        win.save_session_state = lambda: None
        try:
            win.aligned_lines_cache = []
            # 故意在既有歌詞之間插入空白行並標記第 3 行為紅字，驗證補詞後紅字映射不位移
            win.txt_lyrics.setPlainText("00:02.00-00:06.00, 第一句原本就有\n\n00:16.00-00:20.00, 第三句原本就有")
            win._apply_unmatched_marks([3])
            win._insert_detected_missing_lyrics(dlg.selected_items, mark_as_review=True)
            lines_after = [ln.strip() for ln in win.txt_lyrics.toPlainText().splitlines() if ln.strip()]
            self.assertEqual(len(lines_after), 3)
            self.assertIn("第一句原本就有", lines_after[0])
            self.assertIn("黑夜裡閃爍著微光", lines_after[1])
            self.assertIn("第三句原本就有", lines_after[2])
            self.assertEqual(win.unmatched_lines, {2, 3})
            self.assertEqual(len(win.aligned_lines_cache), 1)
        finally:
            win.close()


    def test_unified_align_and_auto_missing_supplemented_review_workflow(self):
        """驗證合一「AI 對齊＆掃漏詞」共用模型併入候選句，以及方式 B 編輯框青綠標註與審核列操作。"""
        import lyrics_aligner

        sr = 16000
        dur = 22.0
        t_arr = np.linspace(0.0, dur, int(sr * dur), endpoint=False, dtype=np.float32)
        dummy_audio = (0.15 * np.sin(2.0 * np.pi * 440.0 * t_arr)).astype(np.float32)

        class _FakeWord:
            def __init__(self, word, start, end, prob=0.92):
                self.word = word
                self.start = start
                self.end = end
                self.probability = prob

        class _FakeSeg:
            def __init__(self, text, start, end, words, no_speech_prob=0.05):
                self.text = text
                self.start = start
                self.end = end
                self.words = words
                self.no_speech_prob = no_speech_prob

        class _FakeAlignRes:
            def __init__(self, segments):
                self.segments = segments

        class _FakeInfo:
            language = "zh"

        class _FakeUnifiedModel:
            def __init__(self):
                self.align_calls = 0
                self.transcribe_calls = 0

            def align(self, audio, text, **kwargs):
                self.align_calls += 1
                return _FakeAlignRes([
                    _FakeSeg("第一句原本歌詞", 1.0, 4.5, [_FakeWord("第一句原本歌詞", 1.0, 4.5)]),
                    _FakeSeg("第三句原本歌詞", 15.0, 19.0, [_FakeWord("第三句原本歌詞", 15.0, 19.0)]),
                ])

            def transcribe_original(self, slice_audio, **kwargs):
                self.transcribe_calls += 1
                sec = len(slice_audio) / 16000.0
                if sec >= 8.0:
                    # 模擬在中間空白段落 (4.5~15.0s) 抓到 1 句漏唱
                    segs = [
                        _FakeSeg(
                            "夜空中漏唱的副歌",
                            2.0,
                            5.2,
                            [_FakeWord("夜空中漏唱的副歌", 2.0, 5.2)],
                        )
                    ]
                    return iter(segs), _FakeInfo()
                return iter([]), _FakeInfo()

        fake_mdl = _FakeUnifiedModel()
        with mock.patch.object(lyrics_aligner, "load_audio_16k", return_value=dummy_audio), \
             mock.patch.object(lyrics_aligner, "_load_alignment_model", return_value=fake_mdl) as m_load:
            res = lyrics_aligner.align_lyrics(
                media_path="fake.mp3",
                raw_lyrics="第一句原本歌詞\n第三句原本歌詞",
                language="zh",
                model_size="small",
                detect_missing=True,
            )
            # 確認只載入一次模型即可同時完成強制對齊與掃漏詞
            self.assertEqual(m_load.call_count, 1)
            self.assertEqual(fake_mdl.align_calls, 1)
            self.assertGreaterEqual(fake_mdl.transcribe_calls, 1)

        self.assertEqual(len(res["lines"]), 3)
        self.assertEqual(res["lines"][0]["text"], "第一句原本歌詞")
        self.assertEqual(res["lines"][1]["text"], "夜空中漏唱的副歌")
        self.assertEqual(res["lines"][2]["text"], "第三句原本歌詞")
        self.assertEqual(res["supplemented_indices"], [2])
        self.assertEqual(res["unmatched_indices"], [])

        # 空歌詞框 + detect_missing=True -> 全曲自動聽寫並全標為補詞
        with mock.patch.object(lyrics_aligner, "load_audio_16k", return_value=dummy_audio), \
             mock.patch.object(lyrics_aligner, "_load_alignment_model", return_value=fake_mdl):
            full_res = lyrics_aligner.align_lyrics(
                media_path="fake.mp3",
                raw_lyrics="",
                language="zh",
                model_size="small",
                detect_missing=True,
            )
        self.assertEqual(len(full_res["lines"]), 1)
        self.assertEqual(full_res["supplemented_indices"], [1])

        # 驗證方式 B 主視窗編輯框青綠標註、時間軸標記與審核列（保留／刪除／全留）
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        from PyQt6.QtWidgets import QApplication, QMessageBox
        from studio_app import DreamerStudioWindow

        app = QApplication.instance() or QApplication([])
        win = DreamerStudioWindow(prompt_session=False)
        win.save_last_config = lambda: None
        win.save_session_state = lambda: None
        try:
            with mock.patch.object(QMessageBox, "information", return_value=QMessageBox.StandardButton.Ok):
                win._on_align_done(res)
            self.assertEqual(win.supplemented_lines, {2})
            self.assertFalse(win.supplemented_bar.isHidden())
            self.assertEqual(win.txt_lyrics._supplemented_lines, {2})
            self.assertEqual(win.timeline._supplemented_lines, {2})

            # 測試「保留」解除青綠標記並自動隱藏審核列
            win.txt_lyrics.scroll_to_line(2)
            win.accept_cursor_supplemented_line()
            self.assertEqual(win.supplemented_lines, set())
            self.assertTrue(win.supplemented_bar.isHidden())

            # 測試多句待審 + 刪除第 1 句補詞時正確重新編號既有紅字與其餘補詞
            win.txt_lyrics.setPlainText(
                "00:01.00-00:04.00, 第一句\n"
                "00:05.00-00:08.00, AI補句A\n"
                "00:10.00-00:13.00, 紅字原句\n"
                "00:15.00-00:18.00, AI補句B"
            )
            win._apply_unmatched_marks([3])
            win._apply_supplemented_marks([2, 4])
            win.txt_lyrics.scroll_to_line(2)
            win.delete_cursor_supplemented_line()
            self.assertEqual(win.unmatched_lines, {2})
            self.assertEqual(win.supplemented_lines, {3})

            win.accept_all_supplemented_lines()
            self.assertEqual(win.supplemented_lines, set())
            self.assertTrue(win.supplemented_bar.isHidden())
        finally:
            win.close()

    def test_preset_keep_layout_and_independent_short_wave_style(self):
        """驗證切換主題時保留比例／聲浪／排版位置，以及 9:16 獨立聲浪樣式與設定存取。"""
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        from PyQt6.QtWidgets import QApplication
        from studio_app import DreamerStudioWindow

        app = QApplication.instance() or QApplication([])
        win = DreamerStudioWindow(prompt_session=False)
        win.save_last_config = lambda: None
        win.save_session_state = lambda: None
        try:
            # 1. 設定自訂 9:16 比例、聲浪樣式、CD 開關與拖曳偏移，並開啟「保留排版」
            win.sw_preset_keep_layout.setChecked(True)
            win.cb_aspect.setCurrentText("9:16 直式 (1080x1920)")
            win.cb_wave_style.setCurrentText("底部頻譜柱形圖")
            win.sw_cd.setChecked(False)
            win.sub_offset_y_val = -120
            win.cd_offset_x_val = 45

            # 切換到原本為 16:9 + 環形聲浪 + 開啟 CD 的「⚔️ 史詩戰歌熱血」主題
            win.apply_builtin_preset("⚔️ 史詩戰歌熱血")
            # 配色與字幕動畫應已套用新主題
            self.assertEqual(win.cb_color.currentText(), "烈陽璀璨金")
            self.assertEqual(win.cb_sub_effect.currentText(), "卡拉OK 逐字掃光")
            # 原本的比例、聲浪樣式、CD 開關與偏移位置應完全保留不被洗掉
            self.assertEqual(win.cb_aspect.currentText(), "9:16 直式 (1080x1920)")
            self.assertEqual(win.cb_wave_style.currentText(), "底部頻譜柱形圖")
            self.assertFalse(win.sw_cd.isChecked())
            self.assertEqual(win.sub_offset_y_val, -120)
            self.assertEqual(win.cd_offset_x_val, 45)

            # 2. 關閉「保留排版」時，應完整覆蓋比例、聲浪與重置偏移
            win.sw_preset_keep_layout.setChecked(False)
            win.apply_builtin_preset("⚔️ 史詩戰歌熱血")
            self.assertEqual(win.cb_aspect.currentText(), "16:9 橫式 (1920x1080)")
            self.assertEqual(win.cb_wave_style.currentText(), "圍繞 CD 環形聲浪")
            self.assertTrue(win.sw_cd.isChecked())
            self.assertEqual(win.sub_offset_y_val, 0)

            # 3. 驗證 9:16 獨立聲浪樣式（跟隨主片 vs 獨立覆蓋）與設定 roundtrip
            win.cb_short_wave_style.setCurrentText("跟隨主片樣式")
            self.assertEqual(win._get_effective_wave_style_key(True), "circular_cd")
            win.cb_short_wave_style.setCurrentText("絲綢霓虹雙波")
            self.assertEqual(win._get_effective_wave_style_key(False), "circular_cd")
            self.assertEqual(win._get_effective_wave_style_key(True), "silk_dual")

            base_cfg = win._collect_render_style_cfg()
            spec = win._build_short_job_spec("fake.jpg", ".", "TestSong")
            short_cfg = win._build_short_style_cfg(base_cfg, spec)
            self.assertEqual(base_cfg["wave_style"], "circular_cd")
            self.assertEqual(short_cfg["wave_style"], "silk_dual")

            saved = win._collect_settings_dict()
            win.cb_short_wave_style.setCurrentText("跟隨主片樣式")
            win.sw_preset_keep_layout.setChecked(True)
            win._apply_settings_dict(saved)
            self.assertEqual(win.cb_short_wave_style.currentText(), "絲綢霓虹雙波")
            self.assertFalse(win.sw_preset_keep_layout.isChecked())

            # 4. 驗證「字幕底框風格」與「主字幕字級大小」在 16:9 與 9:16 保持各自獨立可調整
            win.cb_sub_backdrop.setCurrentText("無底框 (純淨柔光)")
            win.cb_short_backdrop.setCurrentText("微霧膠囊底框")
            self.assertEqual(win.cb_sub_backdrop.currentText(), "無底框 (純淨柔光)")
            self.assertEqual(win.cb_short_backdrop.currentText(), "微霧膠囊底框")

            win.cb_font_size.setCurrentText("68 (特大)")
            win.cb_short_fsize.setCurrentText("42 (適中)")
            self.assertEqual(win.cb_font_size.currentText(), "68 (特大)")
            self.assertEqual(win.cb_short_fsize.currentText(), "42 (適中)")
        finally:
            win.close()

    def test_phase1_loudnorm_watermark_and_global_undo_redo(self):
        """驗證 Phase 1：-14 LUFS 響度標準化、頻道浮水印層（16:9 / 9:16 獨立偏移）與全域 Undo/Redo。"""
        from core.history import UndoRedoStack
        from core.render_engine import render_mv_video

        # 1. 純後端 UndoRedoStack 多步復原／重做與去重
        st = UndoRedoStack(max_depth=10)
        self.assertFalse(st.can_undo)
        self.assertTrue(st.push("step1", {"x": 1}))
        self.assertFalse(st.push("dup", {"x": 1}))
        self.assertTrue(st.push("step2", {"x": 2}))
        res_u = st.undo({"x": 3})
        self.assertEqual(res_u, ("step2", {"x": 2}))
        self.assertTrue(st.can_redo)
        res_r = st.redo({"x": 2})
        self.assertEqual(res_r, ("step2", {"x": 3}))

        # 2. 頻道浮水印預處理、繪製與端到端 -14 LUFS 輸出驗證
        with tempfile.TemporaryDirectory() as td:
            wm_path = os.path.join(td, "logo.png")
            logo = Image.new("RGBA", (120, 60), (255, 80, 120, 220))
            logo.save(wm_path)

            wm_img = mv_renderer.prepare_watermark_asset(wm_path, target_width=100, opacity_pct=50)
            self.assertIsNotNone(wm_img)
            self.assertEqual(wm_img.size, (100, 50))
            ov = Image.new("RGBA", (640, 360), (0, 0, 0, 0))
            bbox = mv_renderer.draw_watermark_on_overlay(ov, 640, 360, wm_img, offset_x=-20, offset_y=10)
            self.assertIsNotNone(bbox)
            self.assertEqual(bbox[2] - bbox[0], 100)
            self.assertGreater(int(np.array(ov)[:, :, 3].max()), 80)

            # 短片端到端渲染同時啟用 -14 LUFS 與頻道浮水印
            wav_p = os.path.join(td, "tone.wav")
            bg_p = os.path.join(td, "bg.png")
            out_p = os.path.join(td, "out_loudnorm_wm.mp4")
            sr = 22050
            t_w = np.linspace(0.0, 1.5, int(sr * 1.5), endpoint=False)
            pcm = (np.sin(2.0 * np.pi * 440.0 * t_w) * 12000).astype(np.int16)
            with wave.open(wav_p, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(sr)
                wf.writeframes(pcm.tobytes())
            Image.new("RGB", (320, 180), (18, 22, 36)).save(bg_p)
            cfg = {
                "aspect_ratio": "16:9",
                "wave_style": "symmetric_neon",
                "wave_color": "cyber_blue_pink",
                "font_size": 32,
                "custom_font": "",
                "subtitle_effect": "soft_fade",
                "sub_backdrop": "none",
                "enable_glow": False,
                "enable_gpu": False,
                "enable_loudnorm": True,
                "enable_watermark": True,
                "watermark_path": wm_path,
                "watermark_size_pct": 14,
                "watermark_opacity": 80,
                "watermark_offset_x": -10,
                "watermark_offset_y": 15,
                "enable_cd": False,
                "enable_wave": True,
                "enable_pb": False,
                "bg_dim": 15,
                "bg_blur": 0,
                "bg_motion": "static",
                "enable_vignette": False,
                "enable_scrim": False,
                "ending_effect": "none",
                "fps": 10,
                "quality_mode": "fast",
                "cd_offset_x": 0, "cd_offset_y": 0, "wave_offset_y": 0,
                "pb_offset_x": 0, "pb_offset_y": 0, "sub_offset_x": 0, "sub_offset_y": 0,
            }
            res_out = render_mv_video(
                audio_path=wav_p, visual_path=bg_p, cd_cover_path="",
                song_title="LoudnormTest", output_path=out_p,
                full_subtitles=[(0.2, 1.3, "測試響度與浮水印")],
                style_cfg=cfg, enable_parallel=False,
            )
            self.assertTrue(os.path.isfile(res_out))
            self.assertGreater(os.path.getsize(res_out), 2000)

            # 3. Studio UI：浮水印開關／設定存取 + 全域 Undo / Redo 還原歌詞與偏移
            os.environ["QT_QPA_PLATFORM"] = "offscreen"
            from PyQt6.QtWidgets import QApplication
            from studio_app import DreamerStudioWindow

            _ = QApplication.instance() or QApplication([])
            win = DreamerStudioWindow(prompt_session=False)
            win.save_last_config = lambda: None
            win.save_session_state = lambda: None
            try:
                self.assertFalse(win.sw_loudnorm.isChecked())
                win.txt_lyrics.setPlainText("00:01.00, 原本歌詞")
                win.sub_offset_y_val = -20
                win._push_undo_snapshot("改詞前")
                win.txt_lyrics.setPlainText("00:01.00, 修改後的歌詞")
                win.sub_offset_y_val = 80
                win.perform_undo()
                self.assertEqual(win.txt_lyrics.toPlainText(), "00:01.00, 原本歌詞")
                self.assertEqual(win.sub_offset_y_val, -20)
                win.perform_redo()
                self.assertEqual(win.txt_lyrics.toPlainText(), "00:01.00, 修改後的歌詞")
                self.assertEqual(win.sub_offset_y_val, 80)

                win._on_watermark_selected(wm_path)
                self.assertTrue(win.sw_watermark.isChecked())
                self.assertEqual(win.ent_watermark.text(), wm_path)
                win.watermark_offset_x_val = -50
                win.short_watermark_offset_x_val = 30
                saved = win._collect_settings_dict()
                win.watermark_offset_x_val = 0
                win.short_watermark_offset_x_val = 0
                win._apply_settings_dict(saved)
                self.assertEqual(win.watermark_offset_x_val, -50)
                self.assertEqual(win.short_watermark_offset_x_val, 30)
            finally:
                win.close()

    def test_phase2_beat_particles_transitions_and_bounce_pop(self):
        """驗證 Phase 2：節拍反應粒子（4 款）、分鏡卡點轉場（4 款）與彈性跳字字幕特效。"""
        # 1. 4 款節拍粒子繪製皆有實質像素輸出且支援重拍加速
        for p_key in ("snow", "embers", "petals", "bokeh"):
            ov = Image.new("RGBA", (480, 270), (0, 0, 0, 0))
            mv_renderer.draw_beat_particles_on_overlay(
                ov, 480, 270, t=2.3, particle_style=p_key,
                accent_rgb=(56, 189, 248), glow_rgb=(244, 114, 182),
                beat_pulse=0.85, is_chorus=True,
            )
            self.assertGreater(int(np.array(ov)[:, :, 3].max()), 20, f"Particle style {p_key} should draw")

        # 2. 4 款分鏡轉場引擎皆正確輸出等尺寸影像（flash_white 中心高亮度）
        img_a = Image.new("RGB", (320, 180), (20, 40, 120))
        img_b = Image.new("RGB", (320, 180), (140, 30, 50))
        for tr_key in ("crossfade", "flash_white", "zoom_cut", "slide_pan"):
            blended = mv_renderer.blend_storyboard_frames(img_a, img_b, 0.5, transition=tr_key)
            self.assertEqual(blended.size, (320, 180))
            if tr_key == "flash_white":
                self.assertGreater(float(np.array(blended).mean()), 180.0)

        # 3. 彈性跳字 (bounce_pop) 字幕繪製與設定 key 正規化往返
        font = mv_renderer.load_font("", 28)
        ov_sub = Image.new("RGBA", (480, 270), (0, 0, 0, 0))
        bbox = mv_renderer.draw_subtitle_on_overlay(
            ov_sub, 480, 270, t=1.12, subtitles=[(1.0, 3.0, "爆款彈性跳字測試")],
            word_timing_map={}, font_main=font, font_sub=font, font_preview=font,
            subtitle_effect="bounce_pop", enable_glow=True, accent_rgb=(56, 189, 248),
            sub_offset_x=0, sub_offset_y=0, is_live_preview=False, sub_backdrop="frosted_pill",
            beat_pulse=0.7,
        )
        self.assertIsNotNone(bbox)
        self.assertGreater(int(np.array(ov_sub)[:, :, 3].max()), 120)

        v2 = cfg_mod.normalize_config_for_save({
            "particle_style": "🔥 熾熱火星 (重拍加速)",
            "storyboard_transition": "⚡ 閃白卡點切鏡",
            "subtitle_effect": "💥 彈性跳字 (短影音爆款)",
        })
        self.assertEqual(v2["particle_style"], "embers")
        self.assertEqual(v2["storyboard_transition"], "flash_white")
        self.assertEqual(v2["subtitle_effect"], "bounce_pop")
        ui_restored = cfg_mod.migrate_config_for_ui(v2)
        self.assertEqual(ui_restored["particle_style"], "🔥 熾熱火星 (重拍加速)")
        self.assertEqual(ui_restored["storyboard_transition"], "⚡ 閃白卡點切鏡")
        self.assertEqual(ui_restored["subtitle_effect"], "💥 彈性跳字 (短影音爆款)")

    def test_phase3_project_library_batch_queue_and_word_timing_editor(self):
        """驗證 Phase 3：多歌曲專案庫 CRUD、批次佇列循序渲染與逐字時間軸微調對話框。"""
        from core.projects import BatchRenderQueue, ProjectLibrary

        with tempfile.TemporaryDirectory() as td:
            # 1. 多歌曲專案庫儲存／列表／讀取／刪除（且絕不寫入明文 gemini_api_key）
            lib = ProjectLibrary(root_dir=os.path.join(td, "projects"))
            saved = lib.save_project(
                name="夜空測試曲",
                session_payload={"song_title": "夜空測試曲", "lyrics_text": "00:01.00, 第一句\n00:04.00, 第二句"},
                settings_payload={"aspect_ratio": "16:9", "gemini_api_key": "SHOULD_BE_STRIPPED"},
            )
            lst = lib.list_projects()
            self.assertEqual(len(lst), 1)
            self.assertEqual(lst[0]["name"], "夜空測試曲")
            self.assertEqual(lst[0]["lyric_count"], 2)
            loaded = lib.load_project(saved["id"])
            self.assertIsNotNone(loaded)
            self.assertNotIn("gemini_api_key", loaded["settings"])
            self.assertTrue(lib.delete_project(saved["id"]))
            self.assertEqual(lib.list_projects(), [])

            # 2. 批次佇列循序執行多首歌曲並回報進度
            q = BatchRenderQueue()
            for idx in (1, 2):
                q.add_job(
                    title=f"Song_{idx}",
                    audio_path="a.wav",
                    visual_path="b.png",
                    cd_cover_path="",
                    lyrics_text="",
                    output_path=os.path.join(td, f"out_{idx}.mp4"),
                    style_cfg={"aspect_ratio": "16:9"},
                    subtitles=[],
                )
            rendered_titles = []

            def _fake_render(**kw):
                rendered_titles.append(kw["song_title"])
                if kw.get("progress_callback"):
                    kw["progress_callback"](100.0, "ok", "#34D399")
                return kw["output_path"]

            res_q = q.run_all(_fake_render)
            self.assertEqual(res_q["done"], 2)
            self.assertEqual(res_q["failed"], 0)
            self.assertEqual(rendered_titles, ["Song_1", "Song_2"])
            self.assertEqual(q.clear_completed(), 2)
            self.assertEqual(len(q.jobs), 0)

            # 3. 逐字時間軸微調對話框
            os.environ["QT_QPA_PLATFORM"] = "offscreen"
            from PyQt6.QtWidgets import QApplication
            from ui_widgets import WordTimingEditorDialog

            _ = QApplication.instance() or QApplication([])
            sample_aligned = [{
                "start": 1.0,
                "end": 3.0,
                "text": "繁星夜空",
                "words": [
                    {"word": "繁星", "start": 1.0, "end": 1.8},
                    {"word": "夜空", "start": 1.85, "end": 2.95},
                ],
            }]
            dlg = WordTimingEditorDialog(sample_aligned)
            dlg._spin_rows[0][2].setValue(1.92)
            dlg._apply_and_close()
            self.assertIsNotNone(dlg.updated_lines)
            self.assertAlmostEqual(dlg.updated_lines[0]["words"][0]["end"], 1.92, places=2)
            dlg.close()

    def test_phase4_gpu_shader_compositor_and_updater(self):
        """驗證 Phase 4：ModernGL GPU Shader 單 Pass 合成器與 GitHub 自動更新檢查。"""
        from core.gpu_compositor import compute_motion_uv_params, create_gpu_compositor
        from core.updater import check_github_update, is_newer_version, parse_semver

        # 1. 語意版本比對與 GitHub 更新檢查（mock 網路）
        self.assertEqual(parse_semver("v3.1.2"), (3, 1, 2))
        self.assertTrue(is_newer_version("v3.1.0", "3.0.0"))
        self.assertFalse(is_newer_version("v2.13.0", "3.0.0"))

        class _FakeResp:
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False
            def read(self):
                return b'{"tag_name": "v3.2.0", "html_url": "https://github.com/example/releases/v3.2.0"}'

        with mock.patch("urllib.request.urlopen", return_value=_FakeResp()):
            upd = check_github_update("3.0.0")
        self.assertTrue(upd["ok"])
        self.assertTrue(upd["has_update"])
        self.assertEqual(upd["latest"], "v3.2.0")

        # 2. GPU Shader 合成器（若本機有 OpenGL 3.3 獨顯，驗證實時 GPU 合成與正確色彩通道）
        z, px, py = compute_motion_uv_params(1.5, "beat_pulse", beat_pulse=0.8, is_chorus=True)
        self.assertGreater(z, 1.04)
        comp = create_gpu_compositor(320, 180)
        if comp is not None:
            try:
                bg = Image.new("RGB", (360, 202), (20, 40, 160))
                ov = Image.new("RGBA", (320, 180), (0, 0, 0, 0))
                ov.paste((255, 50, 50, 255), (100, 60, 220, 120))
                comp.set_background_image(bg, key="test_bg")
                arr = comp.compose_frame(
                    ov, zoom=z, pan_x_norm=px, pan_y_norm=py,
                    bg_dim_pct=0, enable_vignette=True, enable_scrim=True,
                    flash_rgb=(255, 255, 255), flash_alpha=0.1, fade_mul=1.0,
                )
                self.assertEqual(arr.shape, (180, 320, 3))
                self.assertEqual(arr.dtype, np.uint8)
                # 中央覆蓋層紅色方塊應正確合成到畫面中央
                center_px = arr[90, 160]
                self.assertGreater(int(center_px[0]), 200)
                self.assertLess(int(center_px[2]), 80)

                # 雙紋理多分鏡轉場（crossfade / flash_white / zoom_cut / slide_pan）與影片 numpy 幀直接上載
                vid_arr = np.full((180, 320, 3), (30, 180, 60), dtype=np.uint8)
                comp.set_background_array(vid_arr, slot="b")
                ov_empty = Image.new("RGBA", (320, 180), (0, 0, 0, 0))
                for tr in ("crossfade", "flash_white", "zoom_cut", "slide_pan"):
                    out_tr = comp.compose_frame(
                        ov_empty, zoom=1.0, blend_ratio=0.5, transition=tr,
                    )
                    self.assertEqual(out_tr.shape, (180, 320, 3))
                    if tr == "flash_white":
                        self.assertGreater(float(out_tr.mean()), 180.0)

                # GPU 原生粒子（4 款）與 GPU 原生聲浪（5 款）皆在單一 Shader Pass 產生實質像素輸出
                black_bg = Image.new("RGB", (320, 180), (0, 0, 0))
                comp.set_background_image(black_bg, key="black_bg", slot="a")
                h_arr = [55.0 + 30.0 * np.sin(i * 0.25) for i in range(60)]
                p_arr = [min(100.0, v + 8.0) for v in h_arr]
                for p_st in ("snow", "embers", "petals", "bokeh"):
                    out_p = comp.compose_frame(
                        ov_empty, t=1.5, beat_pulse=0.85, is_chorus=True,
                        particle_style=p_st,
                    )
                    self.assertGreater(int(out_p.max()), 40, f"GPU particle {p_st} should draw")
                for w_st in ("symmetric_neon", "bottom_spectrum", "classic_horizontal", "circular_cd", "silk_dual"):
                    out_w = comp.compose_frame(
                        ov_empty, t=1.5, wave_style=w_st, wave_heights=h_arr, wave_peaks=p_arr,
                        wave_cy=90.0, wave_bot_y=168.0, cd_center=(160.0, 90.0), cd_rad=34.0,
                    )
                    self.assertGreater(int(out_w.max()), 120, f"GPU waveform {w_st} should draw")
            finally:
                comp.release()

    def test_p0_nvenc_worker_cap_and_safe_close(self):
        """驗證 NVENC 平行 worker 上限收斂至 3，且 _safe_close_clip 會正確關閉已結束子行程的管線。"""
        with mock.patch("multiprocessing.cpu_count", return_value=16), \
             mock.patch.object(render_engine, "get_available_ram_gb", return_value=32.0):
            self.assertEqual(render_engine.choose_parallel_worker_count(180.0, enable_parallel=True, use_gpu_codec=True), 3)
            self.assertEqual(render_engine.choose_parallel_worker_count(180.0, enable_parallel=True, use_gpu_codec=False), 6)
            self.assertEqual(render_engine.choose_parallel_worker_count(10.0, enable_parallel=True, use_gpu_codec=True), 1)

        closed_flags = {"stdout": False, "stderr": False, "clip": False}

        class _FakePipe:
            def __init__(self, key):
                self._k = key
            def close(self):
                closed_flags[self._k] = True

        class _FakeClip:
            class reader:
                class proc:
                    stdout = _FakePipe("stdout")
                    stderr = _FakePipe("stderr")
            def close(self):
                closed_flags["clip"] = True

        render_engine._safe_close_clip(_FakeClip())
        self.assertTrue(all(closed_flags.values()))

    def test_p1_studio_mixins_and_unified_gpu_preview(self):
        """驗證 studio_app 拆分 Mixin 繼承鏈與 GPU Shader 統一即時預覽管線可正常渲染並釋放資源。"""
        from studio import AlignMixin, PreviewMixin, ProjectMixin, RenderMixin
        from studio_app import DreamerStudioWindow

        for mixin_cls in (ProjectMixin, RenderMixin, AlignMixin, PreviewMixin):
            self.assertTrue(issubclass(DreamerStudioWindow, mixin_cls))

        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        from PyQt6.QtWidgets import QApplication

        _ = QApplication.instance() or QApplication([])
        win = DreamerStudioWindow(prompt_session=False)
        win.save_last_config = lambda: None
        win.save_session_state = lambda: None
        try:
            win.update_live_preview()
            self.assertIsNone(win._last_preview_error_sig)
        finally:
            win.close()
        self.assertIsNone(getattr(win, "_preview_gpu_comp", None))

    def test_p2_direct_ffmpeg_pipe_encode_and_cancel(self):
        """驗證 P2：直接 FFmpeg rawvideo pipe 編碼可產出有效 MP4，且中途取消會立即中止不殘留程序。"""
        with tempfile.TemporaryDirectory() as td:
            out_mp4 = os.path.join(td, "pipe_ok.mp4")
            prog_calls = []

            def _make_frame(t: float):
                val = int((t * 100) % 255)
                return np.full((180, 320, 3), (val, 40, 120), dtype=np.uint8)

            render_engine._encode_frames_via_ffmpeg_pipe(
                make_frame=_make_frame,
                duration=0.5,
                fps=24,
                output_path=out_mp4,
                codec="libx264",
                preset="ultrafast",
                ffmpeg_params=["-crf", "28", "-pix_fmt", "yuv420p"],
                threads=2,
                progress_cb=lambda idx, tot, pct: prog_calls.append((idx, tot, pct)),
            )
            self.assertTrue(os.path.isfile(out_mp4))
            self.assertGreater(os.path.getsize(out_mp4), 1000)
            self.assertTrue(prog_calls and prog_calls[-1][0] == prog_calls[-1][1])

            # 驗證中途取消立刻拋出 InterruptedError
            out_cancel = os.path.join(td, "pipe_cancel.mp4")
            seen = [0]

            def _make_cancel_frame(t: float):
                seen[0] += 1
                return np.zeros((180, 320, 3), dtype=np.uint8)

            with self.assertRaises(InterruptedError):
                render_engine._encode_frames_via_ffmpeg_pipe(
                    make_frame=_make_cancel_frame,
                    duration=2.0,
                    fps=24,
                    output_path=out_cancel,
                    codec="libx264",
                    preset="ultrafast",
                    ffmpeg_params=["-crf", "28", "-pix_fmt", "yuv420p"],
                    threads=2,
                    cancel_check=lambda: seen[0] >= 3,
                )
            self.assertLessEqual(seen[0], 4)

    def test_p2_ffmpeg_audio_io_gpu_zero_flip_and_no_gemini(self):
        """驗證純 FFmpeg 音訊解碼、GPU 零翻轉正向座標、以及已完整移除付費 Gemini 雲端模組。"""
        from core import audio_io
        from core.gpu_compositor import create_gpu_compositor

        self.assertFalse(os.path.exists(os.path.join(os.path.dirname(os.path.dirname(__file__)), "core", "gemini_studio.py")))

        # 1. 純 FFmpeg 音訊解碼驗證
        with tempfile.TemporaryDirectory() as td:
            wav_path = os.path.join(td, "tone.wav")
            t_arr = np.linspace(0.0, 1.0, 22050, endpoint=False)
            pcm = (np.sin(2.0 * np.pi * 440.0 * t_arr) * 16000.0).astype(np.int16)
            with wave.open(wav_path, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(22050)
                wf.writeframes(pcm.tobytes())
            y, dur = audio_io.load_audio_mono_ffmpeg(wav_path, sr=22050)
            self.assertEqual(y.dtype, np.float32)
            self.assertAlmostEqual(dur, 1.0, delta=0.05)
            self.assertGreater(float(np.abs(y).max()), 0.2)

        # 2. GPU 零翻轉正向輸出驗證（上半紅、下半藍 -> 輸出頂部必須為紅、底部必須為藍）
        comp = create_gpu_compositor(64, 64)
        if comp is not None:
            try:
                bg = Image.new("RGB", (64, 64), (220, 20, 20))
                bg.paste(Image.new("RGB", (64, 32), (20, 40, 220)), (0, 32))
                comp.set_background_image(bg, key="split_rb", slot="a")
                out = comp.compose_frame(Image.new("RGBA", (64, 64), (0, 0, 0, 0)))
                self.assertGreater(int(out[8, 32, 0]), 180)   # 頂部為紅
                self.assertGreater(int(out[56, 32, 2]), 180)  # 底部為藍
            finally:
                comp.release()

    def test_local_translator_sliding_window_and_binary_split(self):
        """驗證本機免費翻譯：時間軸保留、滑動視窗上下文、ID 嚴格校驗＋對半拆批重試與對話框 UI。"""
        import json
        from core import local_translator as lt

        sample_lrc = (
            "[00:01.20] Stars illuminate the night || 舊譯文\n"
            "\n"
            "[00:04.50] We run through the neon rain\n"
            "00:08.10, Hold my hand until the dawn\n"
            "00:12.00, Never let the dream fade away"
        )
        call_sizes = []

        def _flaky_local_llm(*, base_url, model, system_prompt, user_prompt, api_key=""):
            payload = json.loads(user_prompt)
            items = payload["items"]
            call_sizes.append(len(items))
            # 模擬本機小模型批次 > 2 時抽風少回傳 1 筆，迫使引擎自動對半拆批重試
            if len(items) > 2:
                return json.dumps([{"id": items[0]["id"], "text": "抽風漏行"}], ensure_ascii=False)
            out = [{"id": it["id"], "text": f"譯({it['id']}):{it['text'][:6]}"} for it in items]
            return "```json\n" + json.dumps(out, ensure_ascii=False) + "\n```"

        translated, cnt = lt.translate_lyrics_text(
            sample_lrc,
            target_lang_label="繁體中文（台灣慣用語）",
            bilingual=True,
            model="qwen2.5:7b",
            chunk_size=4,
            context_window=2,
            chat_fn=_flaky_local_llm,
        )
        self.assertEqual(cnt, 4)
        self.assertIn(4, call_sizes)
        self.assertIn(2, call_sizes)  # 確認已自動對半拆批 (4 -> 2 + 2)
        out_lines = translated.splitlines()
        self.assertEqual(len(out_lines), 5)
        self.assertTrue(out_lines[0].startswith("[00:01.20] Stars illuminate the night || 譯(1):"))
        self.assertEqual(out_lines[1], "")
        self.assertTrue(out_lines[2].startswith("[00:04.50] We run through the neon rain || 譯(2):"))
        self.assertTrue(out_lines[3].startswith("00:08.10, Hold my hand until the dawn || 譯(3):"))
        self.assertTrue(out_lines[4].startswith("00:12.00, Never let the dream fade away || 譯(4):"))

        # 驗證 LocalTranslateDialog 可在 offscreen 模式正常建立
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        from PyQt6.QtWidgets import QApplication
        from ui_widgets import LocalTranslateDialog

        _ = QApplication.instance() or QApplication([])
        dlg = LocalTranslateDialog(song_title="Test", raw_lyrics=sample_lrc)
        self.assertTrue(dlg.chk_bilingual.isChecked())
        dlg.close()

    def test_headless_cli_batch_and_render(self):
        """驗證無頭 cli.py batch 自動配對資料夾歌曲並產出 MP4 + SRT + 1280x720 縮圖。"""
        import cli as dreamer_cli

        with tempfile.TemporaryDirectory() as td:
            in_dir = os.path.join(td, "songs")
            out_dir = os.path.join(td, "out")
            os.makedirs(in_dir, exist_ok=True)

            # 準備同名配對：DemoSong.wav + DemoSong.lrc + DemoSong.png
            wav_p = os.path.join(in_dir, "DemoSong.wav")
            t_arr = np.linspace(0.0, 1.0, 22050, endpoint=False)
            pcm = (np.sin(2.0 * np.pi * 330.0 * t_arr) * 16000.0).astype(np.int16)
            with wave.open(wav_p, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(22050)
                wf.writeframes(pcm.tobytes())

            lrc_p = os.path.join(in_dir, "DemoSong.lrc")
            with open(lrc_p, "w", encoding="utf-8") as f:
                f.write("[00:00.10] 星光照亮夜空 || Stars illuminate the sky\n")

            bg_p = os.path.join(in_dir, "DemoSong.png")
            Image.new("RGB", (640, 360), (24, 36, 72)).save(bg_p)

            jobs = dreamer_cli.discover_batch_songs(in_dir)
            self.assertEqual(len(jobs), 1)
            self.assertEqual(jobs[0]["title"], "DemoSong")
            self.assertTrue(jobs[0]["lyrics"].endswith("DemoSong.lrc"))
            self.assertTrue(jobs[0]["visual"].endswith("DemoSong.png"))

            rc = dreamer_cli.main([
                "batch",
                "--input-dir", in_dir,
                "--output-dir", out_dir,
                "--fast",
                "--fps", "15",
                "--no-parallel",
                "--no-loudnorm",
                "--srt",
                "--thumb",
                "--json",
            ])
            self.assertEqual(rc, 0)
            self.assertTrue(os.path.isfile(os.path.join(out_dir, "DemoSong_MV.mp4")))
            self.assertGreater(os.path.getsize(os.path.join(out_dir, "DemoSong_MV.mp4")), 2000)
            self.assertTrue(os.path.isfile(os.path.join(out_dir, "DemoSong_MV.srt")))
            self.assertTrue(os.path.isfile(os.path.join(out_dir, "DemoSong_MV_thumb.jpg")))
            with open(os.path.join(out_dir, "DemoSong_MV.srt"), "r", encoding="utf-8") as sf:
                srt_txt = sf.read()
            self.assertIn("星光照亮夜空", srt_txt)
            self.assertIn("Stars illuminate the sky", srt_txt)

    def test_main_mv_subtitle_toggle_keeps_srt_and_short_subs(self):
        """驗證主片關閉「顯示歌詞」時，16:9 預覽與渲染不燒錄字幕，但 9:16 短片與設定保存皆正確獨立運作。"""
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        from PyQt6.QtWidgets import QApplication
        from studio_app import DreamerStudioWindow

        _ = QApplication.instance() or QApplication([])
        win = DreamerStudioWindow(prompt_session=False)
        win.save_last_config = lambda: None
        win.save_session_state = lambda: None
        try:
            self.assertTrue(win.sw_subtitles.isChecked())
            win.txt_lyrics.setPlainText("[00:00.10] 測試主片關字幕")
            win.preview_time = 0.5
            win.sw_subtitles.setChecked(False)
            win.update_live_preview()
            self.assertIsNone(win.last_sub_bbox)

            base_cfg = win._collect_render_style_cfg()
            self.assertFalse(base_cfg["enable_subtitles"])
            spec = win._build_short_job_spec("", tempfile.gettempdir(), "demo", suffix="short")
            short_cfg = win._build_short_style_cfg(base_cfg, spec)
            self.assertTrue(short_cfg["enable_subtitles"])

            saved = win._collect_settings_dict()
            self.assertFalse(saved["enable_subtitles"])
            win.sw_subtitles.setChecked(True)
            win._apply_settings_dict(saved)
            self.assertFalse(win.sw_subtitles.isChecked())
        finally:
            win.close()

        # 驗證 render_engine 在 enable_subtitles=False 時畫面零字幕像素
        with tempfile.TemporaryDirectory() as td:
            bg_p = os.path.join(td, "black.png")
            Image.new("RGB", (320, 180), (0, 0, 0)).save(bg_p)
            import cli as dreamer_cli
            cfg = dreamer_cli.build_default_style_cfg(
                aspect_ratio="16:9", fps=15, quality_mode="fast", enable_gpu=False, enable_subtitles=False
            )
            cfg.update({"enable_cd": False, "enable_wave": False, "enable_pb": False, "enable_vignette": False, "enable_scrim": False, "bg_dim": 0, "bg_motion": "static"})
            y_zero = np.zeros(22050, dtype=np.float32)
            make_f, clips = render_engine._build_frame_renderer(
                y_vis=y_zero, sr_vis=22050, duration=1.0, visual_path=bg_p, cd_cover_path="",
                display_title="Clean", subtitles=[(0.0, 1.0, "不應該出現的歌詞")],
                word_timing_map={}, style_cfg=cfg, fd=0.0, cancel_check=lambda: False, fps=15,
            )
            try:
                frame = make_f(0.5)
                self.assertEqual(int(frame.max()), 0)
            finally:
                for c in clips:
                    render_engine._safe_close_clip(c)

    def test_bugfix_enqueue_project_word_preview_gpu_cd_and_translate_prefs(self):
        """驗證修復：專案庫加入批次佇列、逐字微調試聽、GPU 關 CD 時不畫環形聲浪、以及本機翻譯設定記憶。"""
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        from PyQt6.QtWidgets import QApplication
        from studio_app import DreamerStudioWindow
        from ui_widgets import LocalTranslateDialog

        _ = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as td:
            aud_p = os.path.join(td, "song.wav")
            bg_p = os.path.join(td, "bg.png")
            t_arr = np.linspace(0.0, 1.0, 22050, endpoint=False)
            pcm = (np.sin(2.0 * np.pi * 440.0 * t_arr) * 12000.0).astype(np.int16)
            with wave.open(aud_p, "wb") as wf:
                wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(22050); wf.writeframes(pcm.tobytes())
            Image.new("RGB", (320, 180), (0, 0, 0)).save(bg_p)

            win = DreamerStudioWindow(prompt_session=False)
            win.save_last_config = lambda: None
            win.save_session_state = lambda: None
            try:
                # 1. _enqueue_project_doc 含 9:16 雙輸出起訖時間字串，不應觸發 AttributeError
                doc = {
                    "title": "QueueBugTest",
                    "session": {"audio_path": aud_p, "visual_path": bg_p, "lyrics_text": "[00:00.10] Hi"},
                    "settings": {"enable_dual_short": True, "short_start_str": "00:00", "short_end_str": "00:01"},
                }
                win._enqueue_project_doc(doc)
                self.assertEqual(len(win.batch_queue.jobs), 1)
                self.assertIsNotNone(win.batch_queue.jobs[0].get("short_job"))

                # 2. 逐字微調試聽呼叫目標方法存在且可呼叫
                self.assertTrue(callable(getattr(win, "_preview_missing_lyric_snippet", None)))

                # 3. 本機翻譯設定記憶讀寫
                captured = {}
                dlg = LocalTranslateDialog(
                    song_title="T",
                    raw_lyrics="",
                    initial_base_url="http://localhost:1234/v1",
                    initial_model="gemma3:12b",
                    initial_lang="英文 (English)",
                    initial_bilingual=False,
                    on_prefs_changed=lambda u, m, l, b: captured.update(url=u, model=m, lang=l, bi=b),
                )
                self.assertEqual(dlg.ent_base_url.text(), "http://localhost:1234/v1")
                self.assertEqual(dlg.cb_model.currentText(), "gemma3:12b")
                self.assertFalse(dlg.chk_bilingual.isChecked())
                dlg.reject()
                self.assertEqual(captured["model"], "gemma3:12b")

                win.local_translate_url = "http://localhost:1234/v1"
                win.local_translate_model = "gemma3:12b"
                win.local_translate_bilingual = False
                saved = win._collect_settings_dict()
                win.local_translate_url = "http://localhost:11434/v1"
                win.local_translate_model = "qwen2.5:7b"
                win.local_translate_bilingual = True
                win._apply_settings_dict(saved)
                self.assertEqual(win.local_translate_url, "http://localhost:1234/v1")
                self.assertEqual(win.local_translate_model, "gemma3:12b")
                self.assertFalse(win.local_translate_bilingual)
            finally:
                win.close()

            # 4. GPU 路徑：wave_style='circular_cd' 且 enable_cd=False -> 不應憑空畫出環形聲浪
            import cli as dreamer_cli
            cfg = dreamer_cli.build_default_style_cfg(
                aspect_ratio="16:9", fps=15, quality_mode="fast", enable_gpu=True,
                wave_style="circular_cd", enable_subtitles=False,
            )
            cfg.update({"enable_cd": False, "enable_wave": True, "enable_pb": False, "enable_vignette": False, "enable_scrim": False, "bg_dim": 0, "bg_motion": "static"})
            y_tone = (np.sin(2.0 * np.pi * 220.0 * t_arr) * 0.8).astype(np.float32)
            make_f, clips = render_engine._build_frame_renderer(
                y_vis=y_tone, sr_vis=22050, duration=1.0, visual_path=bg_p, cd_cover_path="",
                display_title="NoCD", subtitles=[], word_timing_map={}, style_cfg=cfg,
                fd=0.0, cancel_check=lambda: False, fps=15,
            )
            try:
                frame = make_f(0.5)
                self.assertEqual(int(frame.max()), 0)
            finally:
                for c in clips:
                    render_engine._safe_close_clip(c)

    def test_pinyin_fuzzy_asr_anchor_matching(self):
        """驗證中文拼音模糊聲韻錨點：Whisper 聽成同音異字（如「這身霓裳→這是你傷」「看這盛世→看著紳士」）仍能精準命中。"""
        rem_lines = [
            "這身霓裳 披著 萬世的謀",
            "比干的心 聽說是 七竅的剔透",
            "看這盛世 碎得溫柔！",
        ]
        # 刻意全部使用 Whisper 常見同音異字（字元重疊極低，但拼音高度一致）
        asr_words = [
            ("這是你傷", 38.7, 40.1),
            ("披著", 40.2, 40.9),
            ("萬事的夢", 41.0, 42.3),
            ("你乾的心", 46.9, 47.9),
            ("聽說是", 48.0, 48.7),
            ("計較的低頭", 48.8, 49.9),
            ("看著紳士", 57.8, 59.1),
            ("碎的溫柔", 59.2, 60.5),
        ]
        anchors = lyrics_aligner._match_lines_to_asr_anchors(rem_lines, asr_words)
        self.assertEqual(len(anchors), 3)
        for i, anc in enumerate(anchors):
            self.assertIsNotNone(anc, f"第 {i + 1} 句同音異字應該要透過拼音模糊比對成功錨定")
        self.assertAlmostEqual(anchors[0][0], 38.7, delta=0.5)
        self.assertAlmostEqual(anchors[1][0], 46.9, delta=0.5)
        self.assertAlmostEqual(anchors[2][0], 57.8, delta=0.5)

    def test_p2_realign_single_line_ripple_drag_and_main_trim(self):
        """驗證 P2：單句局部重對齊、時間軸 Shift 批次平移後續句 (body_ripple) 與主片頭尾裁切解析。"""
        # 1. 單句局部重對齊 (realign_single_line)
        dummy_audio = np.zeros(16000 * 30, dtype=np.float32)

        class _FakeWord:
            def __init__(self, w, s, e, p=0.9):
                self.word, self.start, self.end, self.probability = w, s, e, p

        class _FakeSeg:
            def __init__(self):
                self.start = 1.2
                self.end = 3.4
                self.words = [_FakeWord("起舞", 1.2, 3.4, 0.85)]

        class _FakeRes:
            segments = [_FakeSeg()]

        class _FakeModel:
            def align(self, audio, text, **kwargs):
                return _FakeRes()

        with mock.patch.object(lyrics_aligner, "load_audio_16k", return_value=dummy_audio), \
             mock.patch.object(lyrics_aligner, "_load_alignment_model", return_value=_FakeModel()):
            r = lyrics_aligner.realign_single_line(
                media_path="fake.wav",
                line_text="起舞——！",
                win_start=10.0,
                win_end=18.0,
                language="zh",
                model_size="small",
            )
        self.assertTrue(r["matched"])
        self.assertAlmostEqual(r["start"], 11.2, delta=0.05)
        self.assertAlmostEqual(r["end"], 13.4, delta=0.05)

        # 2. 時間軸 Shift 批次平移 (body_ripple) + 主片頭尾裁切解析
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        from PyQt6.QtWidgets import QApplication
        from studio_app import DreamerStudioWindow

        app = QApplication.instance() or QApplication([])
        win = DreamerStudioWindow(prompt_session=False)
        win.save_last_config = lambda: None
        win.save_session_state = lambda: None
        try:
            win.audio_duration = 120.0
            win.txt_lyrics.setPlainText(
                "00:05.00 - 00:08.00, 第一句\n"
                "00:10.00 - 00:13.00, 第二句\n"
                "00:15.00 - 00:18.00, 第三句"
            )
            # 將第 2 句往後批次平移 +2.0s -> 第 2 句變 12~15s、第 3 句同步變 17~20s，第 1 句維持 5~8s
            win._on_timeline_clip_range_changed(2, 12.0, 15.0, "body_ripple")
            out_lines = win.txt_lyrics.toPlainText().splitlines()
            s1, _ = lyrics_aligner.extract_line_range(out_lines[0])
            s2, _ = lyrics_aligner.extract_line_range(out_lines[1])
            s3, _ = lyrics_aligner.extract_line_range(out_lines[2])
            self.assertAlmostEqual(s1, 5.0, delta=0.05)
            self.assertAlmostEqual(s2, 12.0, delta=0.05)
            self.assertAlmostEqual(s3, 17.0, delta=0.05)

            # 主片頭尾裁切解析與重置
            win.ent_main_trim_start.setText("00:08.5")
            win.ent_main_trim_end.setText("01:40.0")
            self.assertEqual(win._get_main_trim_range(), (8.5, 100.0))
            win._reset_main_trim()
            self.assertEqual(win._get_main_trim_range(), (0.0, None))
        finally:
            win.close()

    def test_p3_video_loop_modes_thumbnail_layouts_and_youtube_kit(self):
        """驗證 P3：AI 短片 Ping-Pong/Crossfade 無縫循環、大字縮圖多版型與角標、以及離線 YouTube 上架文案。"""
        # 1. 短片無縫循環取樣
        t1, t2, alpha = render_engine.compute_video_loop_sample(7.5, 5.0, loop_mode="pingpong")
        self.assertIsNone(t2)
        self.assertEqual(alpha, 0.0)
        self.assertAlmostEqual(t1, 2.44, delta=0.1)

        c1, c2, c_alpha = render_engine.compute_video_loop_sample(4.7, 5.0, loop_mode="crossfade", fade_sec=0.6)
        self.assertIsNotNone(c2)
        self.assertGreater(c_alpha, 0.0)
        self.assertLess(c_alpha, 1.0)
        # 驗證接點不倒跳：4.99s 淡化至 ~0.59s 後，5.00s 應連續從 0.60s 繼續播而非跳回 0.0s
        _, c2_end, a_end = render_engine.compute_video_loop_sample(4.99, 5.0, loop_mode="crossfade", fade_sec=0.6)
        c1_next, c2_next, a_next = render_engine.compute_video_loop_sample(5.00, 5.0, loop_mode="crossfade", fade_sec=0.6)
        self.assertIsNotNone(c2_end)
        self.assertGreater(a_end, 0.99)
        self.assertIsNone(c2_next)
        self.assertEqual(a_next, 0.0)
        self.assertAlmostEqual(c1_next, 0.60, delta=0.02)

        # 2. YouTube 大字縮圖新構圖＋右上角標
        from core.thumbnail import generate_youtube_thumbnail
        with tempfile.TemporaryDirectory() as tmp:
            for st in ("bold_bottom", "left_cinema"):
                out_jpg = os.path.join(tmp, f"thumb_{st}.jpg")
                saved = generate_youtube_thumbnail(
                    visual_path="",
                    output_path=out_jpg,
                    song_title="霓裳裁決",
                    color_key="sunset_amber",
                    corner_badge="4K 60FPS",
                    layout_style=st,
                )
                self.assertTrue(os.path.exists(saved))
                with Image.open(saved) as im:
                    self.assertEqual(im.size, (1280, 720))

        # 3. 純離線 YouTube 上架文案與自動時間軸章節
        from core.youtube_kit import build_offline_youtube_kit
        kit = build_offline_youtube_kit(
            song_title="霓裳裁決",
            lyrics_text=(
                "00:32.00 - 00:35.00, 琥珀酒 盪開了 誰的愁\n"
                "01:17.00 - 01:22.00, 我踏烈火翩躚，紅裙亂了烽火的煙！\n"
            ),
            duration=176.0,
            short_range=(77.0, 108.0),
        )
        self.assertIn("霓裳裁決", kit["title"])
        self.assertIn("00:00", kit["description"])
        self.assertIn("00:32", kit["description"])
        self.assertIn("01:17", kit["description"])
        self.assertIn("琥珀酒 盪開了 誰的愁", kit["description"])
        self.assertIn("Shorts", kit["shorts_caption"])

    def test_p4_section_dynamic_subtitle_styles(self):
        """驗證 P4：段落級動態排版（口白→暖金柔光、副歌→掃光/跳字、主歌→維持原風格）。"""
        # 口白（「…」）-> soft_fade + 暖金光暈
        eff_sp, kind_sp, glow_sp = mv_renderer.resolve_section_subtitle_style(
            "「這天下，本就是一場... 漂亮的祭典。」", is_chorus=False, base_eff_key="apple_scroll", has_word_timings=True
        )
        self.assertEqual(kind_sp, "spoken")
        self.assertEqual(eff_sp, "soft_fade")
        self.assertEqual(glow_sp, (251, 191, 36))

        # 副歌（有逐字時間軸）-> 自動從 apple_scroll 升級為 karaoke_sweep
        eff_ch, kind_ch, glow_ch = mv_renderer.resolve_section_subtitle_style(
            "我踏烈火翩躚，紅裙亂了烽火的煙！", is_chorus=True, base_eff_key="apple_scroll", has_word_timings=True
        )
        self.assertEqual(kind_ch, "chorus")
        self.assertEqual(eff_ch, "karaoke_sweep")
        self.assertIsNone(glow_ch)

        # 副歌（無逐字時間軸）-> 升級為 bounce_pop
        eff_ch2, _, _ = mv_renderer.resolve_section_subtitle_style(
            "[!] 優雅裁決殘局，九尾驚動了諸天！", is_chorus=False, base_eff_key="soft_fade", has_word_timings=False
        )
        self.assertEqual(eff_ch2, "bounce_pop")

        # 主歌 -> 維持使用者選擇的 apple_scroll
        eff_v, kind_v, _ = mv_renderer.resolve_section_subtitle_style(
            "琥珀酒 盪開了 誰的愁", is_chorus=False, base_eff_key="apple_scroll", has_word_timings=True
        )
        self.assertEqual(kind_v, "verse")
        self.assertEqual(eff_v, "apple_scroll")

    def test_smart_reframe_and_probe_verify_mp4(self):
        """驗證 9:16 智慧主體裁切（偏右主角自動置中）與 FFmpeg 媒體探測／空檔驗片保護。"""
        # 1. 建立 16:9 暗底橫圖，在右側 (x ~ 0.80) 放一個高對比彩色主角
        arr = np.full((180, 320, 3), 12, dtype=np.uint8)
        arr[40:140, 235:285] = [245, 190, 90]
        arr[60:80, 250:270] = [20, 20, 40]
        img = Image.fromarray(arr)

        fx, _ = mv_renderer.detect_smart_focal_point(img)
        self.assertGreater(fx, 0.68, f"偏右主角的智慧焦點應該落在右側 (>0.68)，實得 {fx:.3f}")

        # 轉 9:16 直式裁切後，成品畫面應該包含右側亮色主角（平均亮度顯著高於純暗底 12）
        cropped = mv_renderer.cover_resize(img, 108, 192, smart_reframe=True)
        self.assertEqual(cropped.size, (108, 192))
        self.assertGreater(float(np.asarray(cropped).mean()), 35.0)

        # 2. verify_rendered_mp4 對不存在或空白檔案應明確拋出 RuntimeError
        with tempfile.TemporaryDirectory() as tmp:
            bad_mp4 = os.path.join(tmp, "empty.mp4")
            with open(bad_mp4, "wb") as f:
                f.write(b"not a video")
            with self.assertRaises(RuntimeError):
                render_engine.verify_rendered_mp4(bad_mp4, expected_duration=5.0)

        # 3. 系統關鍵目錄防誤寫保護
        if os.name == "nt":
            from core import config as core_config
            win_sys = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "System32")
            safe_out = core_config.resolve_valid_output_dir(win_sys, create_if_missing=False)
            self.assertNotEqual(os.path.normcase(safe_out), os.path.normcase(win_sys))
    def test_loudnorm_two_pass_and_48khz_sample_rate(self):
        """驗證響度標準化採 Two-Pass linear=true 且輸出音訊取樣率為 48000 Hz（非 96000 Hz）。"""
        import subprocess
        import re as _re
        from lyrics_aligner import get_ffmpeg_exe

        with tempfile.TemporaryDirectory() as td:
            wav_tone = os.path.join(td, "tone.wav")
            wav_silent = os.path.join(td, "silent.wav")
            vid_in = os.path.join(td, "v.mp4")
            mp4_out = os.path.join(td, "out_ln.mp4")

            sr = 44100
            t_arr = np.linspace(0.0, 2.0, sr * 2, endpoint=False)
            pcm_tone = (np.sin(2.0 * np.pi * 440.0 * t_arr) * 8000.0).astype(np.int16)
            with wave.open(wav_tone, "wb") as wf:
                wf.setnchannels(2)
                wf.setsampwidth(2)
                wf.setframerate(sr)
                wf.writeframes(np.repeat(pcm_tone[:, None], 2, axis=1).tobytes())

            pcm_zero = np.zeros(sr * 2, dtype=np.int16)
            with wave.open(wav_silent, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(sr)
                wf.writeframes(pcm_zero.tobytes())

            # 1. 有聲訊號應採純固定線性增益 volume=...dB + aresample=48000（絕不退回動態 loudnorm）
            flt_tone = render_engine._build_loudnorm_filter(wav_tone, 0.0, 2.0, target_sr=48000)
            self.assertIn("volume=", flt_tone)
            self.assertNotIn("loudnorm=", flt_tone)
            self.assertTrue(flt_tone.endswith("aresample=48000"))

            # 2. 純靜音應原音直通，絕不套用動態 loudnorm，且仍強制重取樣回 48000 Hz
            flt_silent = render_engine._build_loudnorm_filter(wav_silent, 0.0, 2.0, target_sr=48000)
            self.assertNotIn("loudnorm=", flt_silent)
            self.assertEqual(flt_silent, "aresample=48000")

            # 3. 實際走 _mux_video_with_audio_and_sfx 封裝並驗證輸出音軌為 48000 Hz
            ffmpeg = get_ffmpeg_exe()
            creationflags = 0x08000000 if os.name == "nt" else 0
            subprocess.run(
                [ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                 "-f", "lavfi", "-i", "color=c=black:s=160x90:r=15:d=2.0",
                 "-c:v", "libx264", "-pix_fmt", "yuv420p", vid_in],
                check=True,
                creationflags=creationflags,
            )
            render_engine._mux_video_with_audio_and_sfx(
                video_input_args=["-i", vid_in],
                audio_path=wav_tone,
                output_path=mp4_out,
                start_sec=0.0,
                music_dur=2.0,
                total_video_dur=2.0,
                fade_sec=0.0,
                enable_loudnorm=True,
            )
            self.assertTrue(os.path.isfile(mp4_out))
            probe = subprocess.run(
                [ffmpeg, "-hide_banner", "-i", mp4_out],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                creationflags=creationflags,
            )
            m_sr = _re.search(r"Audio:\s*aac[^,\n]*,\s*(\d+)\s*Hz", probe.stderr)
            self.assertIsNotNone(m_sr, f"Unable to find AAC audio stream in ffmpeg output:\n{probe.stderr}")
            self.assertEqual(int(m_sr.group(1)), 48000)

    def test_cpu_and_gpu_render_parity_and_circular_cd_rule(self):
        """強制驗證 CPU 與 GPU 兩條渲染路徑的一致性（含無 CD 不畫環形聲浪與視覺像素差異容許度）。"""
        import cli as dreamer_cli
        from core.gpu_compositor import create_gpu_compositor

        with tempfile.TemporaryDirectory() as td:
            bg_black = os.path.join(td, "black.png")
            bg_grad = os.path.join(td, "grad.png")
            Image.new("RGB", (640, 360), (0, 0, 0)).save(bg_black)
            # 產生漸層背景圖用於比對 CPU / GPU 合成結果
            gx = np.linspace(20, 120, 640, dtype=np.uint8)[None, :]
            gy = np.linspace(30, 90, 360, dtype=np.uint8)[:, None]
            grad_arr = np.stack([
                np.broadcast_to(gx, (360, 640)),
                np.broadcast_to(gy, (360, 640)),
                np.full((360, 640), 75, dtype=np.uint8),
            ], axis=-1)
            Image.fromarray(grad_arr).save(bg_grad)

            t_arr = np.linspace(0.0, 1.0, 22050, endpoint=False)
            y_tone = (np.sin(2.0 * np.pi * 220.0 * t_arr) * 0.8).astype(np.float32)

            # 1. 無論 CPU 或 GPU：circular_cd 且 enable_cd=False 都不得畫出環形聲浪
            for flag_gpu in (False, True):
                cfg = dreamer_cli.build_default_style_cfg(
                    aspect_ratio="16:9", fps=15, quality_mode="fast", enable_gpu=flag_gpu,
                    wave_style="circular_cd", enable_subtitles=False,
                )
                cfg.update({
                    "enable_cd": False, "enable_wave": True, "enable_pb": False,
                    "enable_vignette": False, "enable_scrim": False, "bg_dim": 0, "bg_motion": "static",
                })
                make_f, clips = render_engine._build_frame_renderer(
                    y_vis=y_tone, sr_vis=22050, duration=1.0, visual_path=bg_black, cd_cover_path="",
                    display_title="NoCD", subtitles=[], word_timing_map={}, style_cfg=cfg,
                    fd=0.0, cancel_check=lambda: False, fps=15,
                )
                try:
                    frame = make_f(0.5)
                    self.assertEqual(int(frame.max()), 0, f"circular_cd without CD must be blank (enable_gpu={flag_gpu})")
                finally:
                    for c in clips:
                        render_engine._safe_close_clip(c)

            # 2. 若環境支援 ModernGL，強制對比同一設定在 CPU 與 GPU 渲染出的單幀差異
            probe_gpu = create_gpu_compositor(320, 180)
            if probe_gpu is not None:
                render_engine._safe_close_clip(probe_gpu)
                frames = {}
                for flag_gpu in (False, True):
                    cfg = dreamer_cli.build_default_style_cfg(
                        aspect_ratio="16:9", fps=15, quality_mode="fast", enable_gpu=flag_gpu,
                        wave_style="symmetric_neon", enable_subtitles=True,
                    )
                    cfg.update({
                        "enable_cd": True, "enable_wave": True, "enable_pb": True,
                        "enable_vignette": True, "enable_scrim": True, "bg_dim": 20,
                        "bg_motion": "static", "enable_letterbox": True,
                    })
                    make_f, clips = render_engine._build_frame_renderer(
                        y_vis=y_tone, sr_vis=22050, duration=1.0, visual_path=bg_grad, cd_cover_path="",
                        display_title="Parity", subtitles=[(0.0, 1.0, "測試 CPU GPU 一致性")],
                        word_timing_map={}, style_cfg=cfg, fd=0.0, cancel_check=lambda: False, fps=15,
                    )
                    try:
                        frames[flag_gpu] = make_f(0.4)
                    finally:
                        for c in clips:
                            render_engine._safe_close_clip(c)
                self.assertEqual(frames[False].shape, frames[True].shape)
                mae = float(np.mean(np.abs(frames[False].astype(np.float32) - frames[True].astype(np.float32))))
                self.assertLess(mae, 18.0, f"CPU vs GPU parity MAE too high: {mae:.2f}")

    def test_ffmpeg_pipe_windows_oserror_and_fallback_peak_reset(self):
        """驗證 Windows OSError(22) 能帶出 FFmpeg stderr，以及 CPU fallback 重試前波形狀態會重置。"""
        import io
        import cli as dreamer_cli

        # 1. 模擬 Windows 下 proc.stdin.write 拋出 OSError(22, 'Invalid argument')
        class _FakePipeStdin:
            def write(self, _data):
                raise OSError(22, "Invalid argument")
            def flush(self):
                pass
            def close(self):
                pass

        class _FakeProc:
            def __init__(self):
                self.stdin = _FakePipeStdin()
                self.stderr = io.BytesIO(b"nvenc init failed: unsupported device\n")
            def wait(self, timeout=None):
                return 1
            def poll(self):
                return 1
            def kill(self):
                pass

        with tempfile.TemporaryDirectory() as td:
            out_p = os.path.join(td, "fail.mp4")
            with mock.patch("core.render_engine.subprocess.Popen", return_value=_FakeProc()):
                with self.assertRaises(RuntimeError) as ctx:
                    render_engine._encode_frames_via_ffmpeg_pipe(
                        make_frame=lambda _t: np.zeros((64, 64, 3), dtype=np.uint8),
                        duration=0.2, fps=15, output_path=out_p,
                        codec="h264_nvenc", preset="p4", ffmpeg_params=[],
                    )
            self.assertIn("nvenc init failed: unsupported device", str(ctx.exception))

            # 2. 驗證 reset_state() 能徹底重置波形峰值紀錄，避免重試開頭延續前次狀態
            bg_p = os.path.join(td, "bg.png")
            Image.new("RGB", (320, 180), (10, 12, 20)).save(bg_p)
            t_arr = np.linspace(0.0, 1.0, 22050, endpoint=False)
            y_tone = (np.sin(2.0 * np.pi * 300.0 * t_arr) * 0.9).astype(np.float32)
            y_tone[:4000] = 0.0  # 開頭靜音，後段大音量

            cfg = dreamer_cli.build_default_style_cfg(
                aspect_ratio="16:9", fps=15, quality_mode="fast", enable_gpu=False,
                wave_style="bottom_spectrum", enable_subtitles=False,
            )
            cfg.update({"enable_cd": False, "enable_wave": True, "enable_pb": False, "bg_motion": "static"})
            make_f, clips = render_engine._build_frame_renderer(
                y_vis=y_tone, sr_vis=22050, duration=1.0, visual_path=bg_p, cd_cover_path="",
                display_title="ResetTest", subtitles=[], word_timing_map={}, style_cfg=cfg,
                fd=0.0, cancel_check=lambda: False, fps=15,
            )
            try:
                f0_fresh = make_f(0.0).copy()
                # 渲染多幀高能量片段，把 peak_tracker 推高
                for ts in (0.3, 0.4, 0.5, 0.6):
                    _ = make_f(ts)
                # 若不重置，回到 t=0.0 會殘留高能量波形；呼叫 reset_state() 後應與全新第 0 幀完全一致
                make_f.reset_state()
                f0_after_reset = make_f(0.0)
                self.assertTrue(np.array_equal(f0_fresh, f0_after_reset))
            finally:
                for c in clips:
                    render_engine._safe_close_clip(c)

    def test_preflight_gpu_disabled_hint(self):
        """驗證輸出前健檢在未開啟 GPU 時顯示建議開啟 GPU 的提示。"""
        from core import preflight

        with tempfile.TemporaryDirectory() as td:
            aud_p = os.path.join(td, "a.wav")
            bg_p = os.path.join(td, "b.png")
            with open(aud_p, "wb") as f:
                f.write(b"RIFF")
            Image.new("RGB", (320, 180), (15, 20, 30)).save(bg_p)

            rep_cpu = preflight.run_export_preflight(
                audio_path=aud_p, visual_path=bg_p, audio_duration=180.0,
                subtitles_with_ln=[(1.0, 4.0, "第一句", 1)], unmatched_lines=set(),
                style_cfg={"enable_gpu": False, "aspect_ratio": "16:9", "fps": 30},
            )
            codes_cpu = [i.code for i in rep_cpu.issues]
            self.assertIn("gpu_disabled_hint", codes_cpu)

            rep_gpu = preflight.run_export_preflight(
                audio_path=aud_p, visual_path=bg_p, audio_duration=180.0,
                subtitles_with_ln=[(1.0, 4.0, "第一句", 1)], unmatched_lines=set(),
                style_cfg={"enable_gpu": True, "aspect_ratio": "16:9", "fps": 30},
            )
            codes_gpu = [i.code for i in rep_gpu.issues]
            self.assertNotIn("gpu_disabled_hint", codes_gpu)

    def test_alignment_accuracy_benchmark_suite(self):
        """對齊準確度量化基準測試集：檢驗時間單調性、起始時間 MAE、錨點匹配命中率與崩潰偵測。"""
        # 1. 合成 10 句中英混合 ground-truth 歌詞與帶輕微時間抖動／同音雜訊的 ASR 詞級錨點
        gt_lines = [
            (2.00, 5.20, "繁星點亮這片寂靜夜空"),
            (5.60, 8.90, "微風輕輕吹過你的側臉"),
            (9.40, 12.80, "We run through the neon rain tonight"),
            (13.20, 16.50, "Hold my hand until the morning light"),
            (20.00, 23.40, "在夢境邊緣聽見心跳回響"),
            (23.80, 27.10, "不管距離多遠都要奔向你"),
            (27.60, 31.00, "Stars illuminate the endless sky"),
            (31.50, 34.80, "Never let this golden dream fade away"),
            (36.00, 39.20, "繁星點亮這片寂靜夜空"),
            (39.60, 43.00, "直到天明依然守在你身旁"),
        ]

        # 模擬帶 ±0.08s 抖動的 ASR 詞級序列（含中英文切詞與少量間奏雜詞）
        asr_words = []
        jitter = [0.04, -0.05, 0.06, -0.03, 0.05, -0.04, 0.07, -0.06, 0.03, -0.05]
        for idx, (s_t, e_t, txt) in enumerate(gt_lines):
            j = jitter[idx]
            if any("\u4e00" <= ch <= "\u9fff" for ch in txt):
                toks = [txt[k : k + 2] for k in range(0, len(txt), 2)]
            else:
                toks = txt.split(" ")
            step = (e_t - s_t) / max(1, len(toks))
            for k, tok in enumerate(toks):
                ws = max(0.0, s_t + k * step + j)
                we = max(ws + 0.05, s_t + (k + 1) * step + j)
                asr_words.append((tok, round(ws, 3), round(we, 3)))
            if idx == 3:
                # 模擬間奏期間的 ASR 雜訊詞
                asr_words.append(("oh", 17.8, 18.2))

        primary_lines = [t for _, _, t in gt_lines]
        matched = lyrics_aligner._match_lines_to_asr_anchors(primary_lines, asr_words)
        self.assertEqual(len(matched), len(gt_lines))

        hits = 0
        start_errors = []
        prev_start = -1.0
        for (gt_s, gt_e, _), m in zip(gt_lines, matched):
            if m is not None:
                hits += 1
                ms, me = float(m[0]), float(m[1])
                self.assertGreaterEqual(ms, prev_start, "Aligned anchor timestamps must be monotonic")
                self.assertGreater(me, ms)
                prev_start = ms
                start_errors.append(abs(ms - gt_s))

        hit_rate = hits / float(len(gt_lines))
        mae_start = float(np.mean(start_errors)) if start_errors else 999.0
        self.assertGreaterEqual(hit_rate, 0.90, f"Alignment anchor hit rate regressed: {hit_rate:.2%}")
        self.assertLessEqual(mae_start, 0.25, f"Alignment start MAE regressed: {mae_start:.3f}s")

        # 2. 驗證崩潰偵測：正常對齊不誤報，尾端擠壓壞結果能準確偵測並回傳崩潰起點
        good_aligned = [{"text": t, "start": s, "end": e, "words": []} for s, e, t in gt_lines]
        self.assertIsNone(lyrics_aligner._detect_alignment_collapse(good_aligned, primary_lines, duration=48.0))

        collapsed = [
            {"text": t, "start": s, "end": e, "words": []}
            for s, e, t in gt_lines[:3]
        ] + [
            {"text": t, "start": 47.2 + 0.05 * k, "end": 47.24 + 0.05 * k, "words": []}
            for k, (_, _, t) in enumerate(gt_lines[3:])
        ]
        bad_idx = lyrics_aligner._detect_alignment_collapse(collapsed, primary_lines, duration=48.0)
        self.assertIsNotNone(bad_idx)
        self.assertLessEqual(bad_idx, 4)


class TestShortsCover(unittest.TestCase):
    """9:16 短片輸出時連動產出直式封面；歌名在直式封面上不硬拆、不溢出。"""

    def test_title_fitting_keeps_short_titles_on_one_line_and_never_overflows(self):
        from PIL import ImageDraw
        from core import thumbnail

        draw = ImageDraw.Draw(Image.new("RGBA", (16, 16)))
        max_w = int(720 * 0.84)
        _, lines = thumbnail._fit_title_lines(draw, "《渭水六韜》", "", max_w)
        self.assertEqual(lines, ["《渭水六韜》"])

        for title in ("A Very Long Song Title That Needs Wrapping Here", "超級長的中文歌名" * 12, "X" * 300):
            sz, lines = thumbnail._fit_title_lines(draw, title, "", max_w)
            font = mv_renderer.load_font("", sz)
            self.assertLessEqual(len(lines), 3, title)
            for ln in lines:
                bb = draw.textbbox((0, 0), ln, font=font)
                self.assertLessEqual(bb[2] - bb[0], max_w, f"{title!r} 溢出：{ln!r}")
        _, lines = thumbnail._fit_title_lines(draw, "X" * 300, "", max_w)
        self.assertTrue(lines[-1].endswith("…"))

    def test_dual_output_also_writes_short_cover(self):
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        from PyQt6.QtWidgets import QApplication, QMessageBox
        import studio_app

        # QApplication 必須比視窗活得久：存在類別屬性上，避免測試結束時先銷毀 QApplication 再銷毀視窗而崩潰
        TestShortsCover._qapp = QApplication.instance() or QApplication([])
        td = tempfile.mkdtemp()
        win = studio_app.DreamerStudioWindow(prompt_session=False)
        win.save_last_config = lambda: None
        win.save_session_state = lambda: None
        try:
            main_bg = os.path.join(td, "main.png")
            Image.new("RGB", (1600, 900), (220, 30, 30)).save(main_bg)
            short_bg = os.path.join(td, "short.png")
            Image.new("RGB", (900, 1600), (30, 30, 220)).save(short_bg)
            win.ent_visual.setText(main_bg)
            win.ent_cd_cover.setText("")
            win.ent_short_visual.setText(short_bg)
            win.ent_output_dir.setText(td)
            win.ent_song_title.setText("CoverSong")
            win.sw_export_extras.setChecked(True)
            outs = [os.path.join(td, "CoverSong_rendered.mp4"), os.path.join(td, "CoverSong_short_00m50s-01m30s.mp4")]
            with mock.patch.object(QMessageBox, "information", return_value=None):
                win._on_render_done("雙重輸出合成完成", outs)

            thumb = os.path.join(td, "CoverSong_thumb.jpg")
            cover = os.path.join(td, "CoverSong_short_cover.jpg")
            self.assertTrue(os.path.exists(thumb), "主片 16:9 縮圖沒有產出")
            self.assertTrue(os.path.exists(cover), "雙重輸出時沒有連動產出 9:16 封面")
            with Image.open(thumb) as image:
                self.assertEqual(image.size, (1280, 720))
            with Image.open(cover) as image:
                self.assertEqual(image.size, (720, 1280))
            # 9:16 封面使用 9:16 專屬背景（藍），主片縮圖使用主背景（紅）
            def _top_color(p):
                c = np.asarray(Image.open(p).convert("RGB"))[40:200, 100:-100].reshape(-1, 3).mean(axis=0)
                return "red" if c[0] > c[2] else "blue"
            self.assertEqual(_top_color(thumb), "red")
            self.assertEqual(_top_color(cover), "blue")

            # 只輸出主片（非雙重）時不應多出 9:16 封面
            os.remove(cover)
            with mock.patch.object(QMessageBox, "information", return_value=None):
                win._on_render_done("影片合成完成", outs[:1])
            self.assertFalse(os.path.exists(cover))
        finally:
            win.close()
            shutil.rmtree(td, ignore_errors=True)

    def test_youtube_kit_writes_both_covers_only_when_dual_short_enabled(self):
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        from PyQt6.QtWidgets import QApplication
        from ui_widgets import YouTubePublishDialog

        TestShortsCover._qapp = QApplication.instance() or QApplication([])
        td = tempfile.mkdtemp()
        try:
            red = os.path.join(td, "red.png")
            blue = os.path.join(td, "blue.png")
            Image.new("RGB", (1600, 900), (230, 20, 20)).save(red)
            Image.new("RGB", (900, 1600), (20, 20, 230)).save(blue)
            for dual in (False, True):
                dlg = YouTubePublishDialog(
                    song_title="KitSong", lyrics_text="", visual_path=red, output_dir=td,
                    color_key="cyber_blue_pink", short_visual_path=blue, make_short_cover=dual,
                )
                dlg._generate_thumb()
                dlg.close()
                cover = os.path.join(td, "KitSong_yt_short_cover.jpg")
                self.assertEqual(os.path.exists(cover), dual, dlg.lbl_status.text())
                with Image.open(os.path.join(td, "KitSong_yt_thumb.jpg")) as image:
                    self.assertEqual(image.size, (1280, 720))
            with Image.open(cover) as im:
                self.assertEqual(im.size, (720, 1280))
                px = np.asarray(im.convert("RGB"))[200:500, 100:600].reshape(-1, 3).mean(axis=0)
            self.assertGreater(px[2], px[0], "9:16 封面應使用 9:16 專屬背景")
        finally:
            shutil.rmtree(td, ignore_errors=True)

    def test_cli_short_and_thumb_writes_short_cover(self):
        import cli as dreamer_cli

        td = tempfile.mkdtemp()
        try:
            wav_p = os.path.join(td, "song.wav")
            with wave.open(wav_p, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(22050)
                wf.writeframes(np.zeros(22050 * 40, dtype=np.int16).tobytes())
            bg = os.path.join(td, "bg.png")
            Image.new("RGB", (640, 360), (40, 80, 160)).save(bg)
            lrc = os.path.join(td, "song.lrc")
            with open(lrc, "w", encoding="utf-8") as fh:
                fh.write("[00:01.00] hello\n[00:05.00] world\n")

            def _fake_render(**kw):
                open(kw["output_path"], "wb").close()
                return kw["output_path"]

            with mock.patch.object(dreamer_cli, "render_mv_video", side_effect=_fake_render):
                res = dreamer_cli.render_single_song_pipeline(
                    audio_path=wav_p, visual_path=bg, lyrics_path=lrc,
                    output_mp4=os.path.join(td, "out.mp4"), make_short=True, make_thumb=True, quiet=True,
                )
            self.assertTrue(res.get("short_mp4"))
            self.assertTrue(res.get("short_thumbnail") and os.path.exists(res["short_thumbnail"]))
            with Image.open(res["short_thumbnail"]) as image:
                self.assertEqual(image.size, (720, 1280))
            with Image.open(res["thumbnail"]) as image:
                self.assertEqual(image.size, (1280, 720))
        finally:
            shutil.rmtree(td, ignore_errors=True)


class TestWheelGuard(unittest.TestCase):
    """捲動設定面板時，滑過下拉選單／滑桿不能誤改數值；點選後才可用滾輪調整。"""

    def test_unfocused_combo_and_slider_ignore_wheel_and_panel_scrolls(self):
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        from PyQt6.QtCore import QPoint, QPointF, Qt
        from PyQt6.QtGui import QWheelEvent
        from PyQt6.QtWidgets import QAbstractScrollArea, QApplication, QComboBox, QScrollArea, QSlider, QStackedWidget
        import studio_app

        app = QApplication.instance() or QApplication([])
        win = studio_app.DreamerStudioWindow(prompt_session=False)
        win.save_last_config = lambda: None
        win.save_session_state = lambda: None
        try:
            win.show_guide(False)  # 空白專案先顯示三步，這裡要測編輯畫面
            win._pages["video"].unfold()  # 進階設定展開後才需要捲動
            win.show()
            app.processEvents()
            # 切到下拉選單最多、且內容超出高度的設定分頁（如視覺特效分頁）
            areas = [a for a in win.findChildren(QScrollArea) if a.verticalScrollBar().maximum() > 0]
            self.assertTrue(areas, "找不到需要捲動的設定面板")
            best = max(areas, key=lambda a: len(a.findChildren(QComboBox)))
            page = best
            while page.parentWidget() is not None and not isinstance(page.parentWidget(), QStackedWidget):
                page = page.parentWidget()
            if isinstance(page.parentWidget(), QStackedWidget):
                page.parentWidget().setCurrentWidget(page)
            app.processEvents()

            def _in_scroll_area(w):
                p = w.parentWidget()
                while p is not None:
                    if isinstance(p, QAbstractScrollArea) and p.verticalScrollBar().maximum() > 0:
                        return p
                    p = p.parentWidget()
                return None

            def _wheel(w, dy=-120):
                ev = QWheelEvent(
                    QPointF(5, 5), QPointF(w.mapToGlobal(QPoint(5, 5))), QPoint(0, 0), QPoint(0, dy),
                    Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False,
                )
                QApplication.sendEvent(w, ev)
                app.processEvents()

            combos = [c for c in win.findChildren(QComboBox) if c.isVisible() and c.count() > 1 and _in_scroll_area(c)]
            self.assertTrue(combos, "找不到位於可捲動面板內的下拉選單")
            combo = combos[0]
            area = _in_scroll_area(combo)
            combo.setCurrentIndex(0)
            area.verticalScrollBar().setValue(0)
            win.setFocus()
            app.processEvents()
            self.assertFalse(combo.hasFocus())
            self.assertNotEqual(combo.focusPolicy(), Qt.FocusPolicy.WheelFocus)

            _wheel(combo)
            self.assertEqual(combo.currentIndex(), 0, "未點選的下拉選單被滾輪改到了")
            self.assertGreater(area.verticalScrollBar().value(), 0, "滾輪沒有改為捲動外層面板")

            sliders = [s for s in win.findChildren(QSlider) if s.isVisible() and s.maximum() > s.minimum()]
            if sliders:
                sl = sliders[0]
                sl.setValue(sl.minimum() + (sl.maximum() - sl.minimum()) // 2)
                before = sl.value()
                win.setFocus()
                app.processEvents()
                _wheel(sl)
                self.assertEqual(sl.value(), before, "未點選的滑桿被滾輪改到了")

            # 點選（取得焦點）後，滾輪照常可調整
            win.activateWindow()
            combo.setFocus()
            app.processEvents()
            if combo.hasFocus():
                _wheel(combo)
                self.assertNotEqual(combo.currentIndex(), 0, "已點選的下拉選單應可用滾輪調整")
        finally:
            win.close()


class TestStartupStaysLight(unittest.TestCase):
    """啟動不可為了查模型快取而載入 faster_whisper / torch（會讓視窗卡住 8 秒以上）。"""

    def test_model_cache_check_does_not_import_torch(self):
        import subprocess
        import sys as _sys

        code = (
            "import sys, lyrics_aligner\n"
            "for m in ('tiny','base','small','medium','large-v3-turbo','large-v3'):\n"
            "    lyrics_aligner.is_whisper_model_cached(m)\n"
            "print(int('faster_whisper' in sys.modules), int('torch' in sys.modules), int('ctranslate2' in sys.modules))\n"
        )
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        out = subprocess.run([_sys.executable, "-c", code], cwd=root, capture_output=True, text=True, timeout=120)
        self.assertEqual(out.returncode, 0, out.stderr[-800:])
        self.assertEqual(out.stdout.strip().splitlines()[-1], "0 0 0")

    def test_repo_id_table_matches_faster_whisper(self):
        try:
            from faster_whisper import utils as fw_utils
        except Exception:
            self.skipTest("faster_whisper not installed")
        for name, repo in lyrics_aligner._WHISPER_REPO_IDS.items():
            self.assertEqual(fw_utils._MODELS.get(name), repo, name)


class TestStoryboardTimingAndPreview(unittest.TestCase):
    """分鏡故事板：9:16 短片以整首歌時間切換、即時預覽以分鏡優先並實際播放影片鏡位。"""

    @staticmethod
    def _dominant(arr_rgb) -> str:
        a = np.asarray(arr_rgb)[..., :3].astype(np.float32)
        h, w = a.shape[:2]
        c = a[h // 4 : h * 3 // 4, w // 4 : w * 3 // 4].reshape(-1, 3).mean(axis=0)
        return ("red", "green", "blue")[int(np.argmax(c))]

    def _make_media(self, td):
        from lyrics_aligner import get_ffmpeg_exe
        import subprocess
        img = os.path.join(td, "red.png")
        Image.new("RGB", (320, 180), (230, 20, 20)).save(img)
        vid = os.path.join(td, "blue_then_green.mp4")
        subprocess.run(
            [
                get_ffmpeg_exe(), "-y", "-loglevel", "error",
                "-f", "lavfi", "-i", "color=c=0x1428E6:s=320x180:r=10:d=4",
                "-f", "lavfi", "-i", "color=c=0x14C814:s=320x180:r=10:d=4",
                "-filter_complex", "[0:v][1:v]concat=n=2:v=1[v]", "-map", "[v]",
                "-pix_fmt", "yuv420p", vid,
            ],
            check=True,
        )
        return img, vid

    def test_export_short_clip_uses_song_time_for_storyboard(self):
        from core.beat_analyzer import plan_storyboard_schedule
        import cli as dreamer_cli

        td = tempfile.mkdtemp()
        try:
            img, vid = self._make_media(td)
            sched = plan_storyboard_schedule(2, 60.0, None, manual_starts=[0.0, 21.0])
            cfg = dreamer_cli.build_default_style_cfg(
                aspect_ratio="9:16", fps=10, quality_mode="fast", enable_gpu=False, enable_subtitles=False,
            )
            cfg.update({
                "storyboard_items": [{"path": img, "start_sec": 0.0}, {"path": vid, "start_sec": 21.0}],
                "enable_wave": False, "enable_cd": False, "enable_pb": False,
                "enable_vignette": False, "enable_scrim": False, "bg_dim": 0, "bg_motion": "static",
            })
            y = np.zeros(22050 * 30, dtype=np.float32)

            def _frame_at(offset, t_local):
                mf, clips = render_engine._build_frame_renderer(
                    y_vis=y, sr_vis=22050, duration=30.0, visual_path=img, cd_cover_path="",
                    display_title="x", subtitles=[], word_timing_map={}, style_cfg=cfg,
                    fd=0.0, cancel_check=lambda: False, fps=10,
                    storyboard_schedule=sched, storyboard_time_offset=offset,
                )
                try:
                    return mf(t_local)
                finally:
                    for c in clips:
                        render_engine._safe_close_clip(c)

            # 短片從 10s 起剪：短片第 5 秒 = 歌曲 15s（圖片），短片第 15 秒 = 歌曲 25s（影片，已播放約 4.95s → 綠）
            self.assertEqual(self._dominant(_frame_at(10.0, 5.0)), "red")
            self.assertEqual(self._dominant(_frame_at(10.0, 15.0)), "green")
            # 短片從副歌 56.8s 起剪：整段都已過 21s 切點，第 0 秒就必須是影片鏡位，而不是圖片
            self.assertNotEqual(self._dominant(_frame_at(56.8, 0.0)), "red")

            # 端到端：render_mv_video 裁切 12~16s，手動切點 14s → 開頭為圖片、結尾為影片
            sr = 22050
            wav_p = os.path.join(td, "silence.wav")
            with wave.open(wav_p, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(sr)
                wf.writeframes(np.zeros(sr * 20, dtype=np.int16).tobytes())
            cfg2 = dict(cfg)
            cfg2["fps"] = 5
            cfg2["storyboard_items"] = [{"path": img, "start_sec": 0.0}, {"path": vid, "start_sec": 14.0}]
            out_p = os.path.join(td, "short.mp4")
            render_engine.render_mv_video(
                audio_path=wav_p, visual_path=img, cd_cover_path="", song_title="SB",
                output_path=out_p, full_subtitles=[], style_cfg=cfg2,
                start_sec=12.0, end_sec=16.0, enable_parallel=False,
            )
            from lyrics_aligner import get_ffmpeg_exe
            import subprocess

            def _grab(sec):
                png = os.path.join(td, f"g_{sec}.png")
                subprocess.run([get_ffmpeg_exe(), "-y", "-loglevel", "error", "-ss", str(sec), "-i", out_p,
                                "-frames:v", "1", png], check=True)
                return np.array(Image.open(png).convert("RGB"))

            self.assertEqual(self._dominant(_grab(0.2)), "red")
            self.assertEqual(self._dominant(_grab(3.6)), "blue")
        finally:
            shutil.rmtree(td, ignore_errors=True)

    def test_cd_cover_from_video_main_background_with_image_first_shot(self):
        """主背景為影片＋CD 開啟＋無封面＋分鏡第一鏡為圖片：舊版把 .mp4 當圖片開而整支合成失敗。"""
        import cli as dreamer_cli

        td = tempfile.mkdtemp()
        try:
            img, vid = self._make_media(td)
            cfg = dreamer_cli.build_default_style_cfg(
                aspect_ratio="16:9", fps=10, quality_mode="fast", enable_gpu=False, enable_subtitles=False,
            )
            cfg.update({
                "storyboard_items": [{"path": img, "start_sec": 0.0}, {"path": vid, "start_sec": 21.0}],
                "enable_cd": True, "enable_wave": False, "enable_pb": False,
            })
            y = np.zeros(22050 * 30, dtype=np.float32)
            for cover in ("", os.path.join(td, "missing_cover.png")):
                mf, clips = render_engine._build_frame_renderer(
                    y_vis=y, sr_vis=22050, duration=30.0, visual_path=vid, cd_cover_path=cover,
                    display_title="x", subtitles=[], word_timing_map={}, style_cfg=cfg,
                    fd=0.0, cancel_check=lambda: False, fps=10,
                )
                try:
                    self.assertEqual(mf(1.0).shape, (1080, 1920, 3))
                finally:
                    for c in clips:
                        render_engine._safe_close_clip(c)
            # 影片取第 0 秒（藍）作為封面；壞掉的封面檔則退回預設唱片而不拋錯
            self.assertEqual(self._dominant(render_engine._load_cover_image(vid)), "blue")
            broken = os.path.join(td, "broken.png")
            with open(broken, "wb") as fh:
                fh.write(b"not an image")
            mf, clips = render_engine._build_frame_renderer(
                y_vis=y, sr_vis=22050, duration=30.0, visual_path=vid, cd_cover_path=broken,
                display_title="x", subtitles=[], word_timing_map={}, style_cfg=cfg,
                fd=0.0, cancel_check=lambda: False, fps=10,
            )
            for c in clips:
                render_engine._safe_close_clip(c)
        finally:
            shutil.rmtree(td, ignore_errors=True)

    def test_preview_storyboard_priority_video_playback_and_short_visual(self):
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        from PyQt6.QtWidgets import QApplication
        import studio_app

        app = QApplication.instance() or QApplication([])  # noqa: F841
        td = tempfile.mkdtemp()
        win = studio_app.DreamerStudioWindow(prompt_session=False)
        win.save_last_config = lambda: None
        win.save_session_state = lambda: None
        try:
            img, vid = self._make_media(td)
            # 主背景欄位放的是影片：舊版預覽會整首都播這段影片而忽略分鏡
            win.ent_visual.setText(vid)
            win.audio_duration = 60.0
            win.storyboard_items = [{"path": img, "start_sec": 0.0}, {"path": vid, "start_sec": 21.0}]
            win._reload_storyboard_cache()
            win._refresh_storyboard_schedule()
            win.cached_atmo_overlay = None

            def _bg(is_short, t):
                return win._render_preview_background(is_short, t, 320, 180, 0.25, 0, 0.0, (255, 255, 255))

            self.assertEqual(self._dominant(_bg(False, 5.0)), "red")
            # 歌曲 25s：影片鏡位已實際播放約 4.95s（藍 4 秒後轉綠），不能是凍結在 0.5s 的靜止畫面
            self.assertEqual(self._dominant(_bg(False, 25.0)), "green")
            # 9:16 預覽沒有專屬背景時同樣跟隨分鏡
            self.assertEqual(self._dominant(_bg(True, 5.0)), "red")

            # GPU 預覽上傳：影片鏡位走 set_background_array 且不套運鏡；圖片鏡位走 set_background_image
            calls = []

            class _FakeGpu:
                def set_background_array(self, arr, key=None, slot="a"):
                    calls.append(("array", slot))

                def set_background_image(self, im, key=None, slot="a"):
                    calls.append(("image", slot))

            self.assertFalse(win._upload_preview_storyboard_slot(_FakeGpu(), 1, 20.05, 25.0, 320, 180, 0, "b")[0])
            self.assertTrue(win._upload_preview_storyboard_slot(_FakeGpu(), 0, 0.0, 5.0, 320, 180, 0, "a")[0])
            self.assertEqual(calls, [("array", "b"), ("image", "a")])

            # 有 9:16 專屬背景時：預覽不套分鏡，匯出設定也清空分鏡
            yellow = os.path.join(td, "short_bg.png")
            Image.new("RGB", (180, 320), (20, 20, 230)).save(yellow)
            win.ent_short_visual.setText(yellow)
            self.assertFalse(win._is_storyboard_preview_active(True))
            self.assertTrue(win._is_storyboard_preview_active(False))
            base = {"storyboard_items": list(win.storyboard_items), "storyboard_paths": [img, vid]}
            spec = {"font_size": 48, "sub_backdrop": "none", "enable_cd": False, "enable_wave": False,
                    "enable_pb": False, "has_dedicated_visual": True}
            self.assertEqual(win._build_short_style_cfg(base, spec)["storyboard_items"], [])
            spec["has_dedicated_visual"] = False
            self.assertEqual(len(win._build_short_style_cfg(base, spec)["storyboard_items"]), 2)
        finally:
            win._close_preview_video()
            win.close()
            shutil.rmtree(td, ignore_errors=True)


class TestHdrSdrCache(unittest.TestCase):
    """HDR 背景影片：主程序只轉一次 SDR、工作程序共用同一個暫存檔、過期暫存會被清掉。"""

    def _make_hdr_clip(self, path: str) -> bool:
        import subprocess
        from lyrics_aligner import get_ffmpeg_exe
        # 以編碼器參數寫入完整 HDR10 標記（bt2020 / PQ），模擬手機錄製的 10-bit HDR 影片
        for enc in (
            ["libx264", "-profile:v", "high10", "-x264-params", "colorprim=bt2020:transfer=smpte2084:colormatrix=bt2020nc"],
            ["libx265", "-x265-params", "colorprim=bt2020:transfer=smpte2084:colormatrix=bt2020nc:log-level=error"],
        ):
            cmd = [
                get_ffmpeg_exe(), "-y", "-hide_banner", "-loglevel", "error",
                "-f", "lavfi", "-i", "testsrc=size=160x90:rate=10", "-t", "1.5",
                "-pix_fmt", "yuv420p10le",
                "-c:v", *enc, path,
            ]
            proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            if proc.returncode == 0 and os.path.exists(path) and os.path.getsize(path) > 0:
                return True
        return False

    def test_sdr_cache_converted_once_shared_and_cleaned(self):
        td = tempfile.mkdtemp(prefix="dreamer_hdr_test_")
        try:
            src = os.path.join(td, "hdr_src.mp4")
            if not self._make_hdr_clip(src):
                self.skipTest("內建 FFmpeg 無法產生 10-bit HDR 測試影片")
            with mock.patch.object(tempfile, "tempdir", td):
                self.assertTrue(render_engine.probe_media_info(src)["is_hdr"])
                # 工作程序模式：快取還不存在時不轉檔，直接用原片
                self.assertEqual(render_engine.prepare_sdr_video(src, allow_convert=False), (src, False))

                with mock.patch.object(render_engine, "convert_hdr_video_to_sdr", wraps=render_engine.convert_hdr_video_to_sdr) as conv:
                    p1, created1 = render_engine.prepare_sdr_video(src, allow_convert=True)
                    p2, created2 = render_engine.prepare_sdr_video(src, allow_convert=True)
                    p3, created3 = render_engine.prepare_sdr_video(src, allow_convert=False)
                self.assertEqual(conv.call_count, 1)  # 只轉一次
                self.assertTrue(created1)
                self.assertFalse(created2 or created3)
                self.assertEqual(p1, p2)
                self.assertEqual(p1, p3)
                self.assertNotEqual(p1, src)
                self.assertEqual(os.path.dirname(p1), td)
                self.assertFalse(render_engine.probe_media_info(p1)["is_hdr"])
                # 不留下 .part 中間檔
                self.assertEqual([n for n in os.listdir(td) if ".part." in n], [])

                # 過期清理：只刪 dreamer_sdr_* 暫存，不動其他檔案
                self.assertEqual(render_engine.cleanup_stale_sdr_cache(max_age_sec=3600.0), 0)
                self.assertEqual(render_engine.cleanup_stale_sdr_cache(max_age_sec=0.0), 1)
                self.assertFalse(os.path.exists(p1))
                self.assertTrue(os.path.exists(src))
        finally:
            shutil.rmtree(td, ignore_errors=True)

    def test_parallel_render_with_hdr_background_converts_once_and_leaves_no_temp(self):
        td = tempfile.mkdtemp(prefix="dreamer_hdr_render_")
        try:
            src = os.path.join(td, "hdr_bg.mp4")
            if not self._make_hdr_clip(src):
                self.skipTest("內建 FFmpeg 無法產生 10-bit HDR 測試影片")
            tmp_root = os.path.join(td, "tmp")
            os.makedirs(tmp_root)
            wav_path, _ = TestRenderEngineEndToEnd._make_test_assets(td, dur_sec=1.5)
            cfg = TestRenderEngineEndToEnd._make_style_cfg()
            out_p = os.path.join(td, "out_hdr.mp4")
            # 平行工作程序（spawn）會繼承 TEMP/TMP，因此主程序與子程序都使用同一個隔離暫存資料夾
            with mock.patch.dict(os.environ, {"TEMP": tmp_root, "TMP": tmp_root}), \
                    mock.patch.object(tempfile, "tempdir", tmp_root), \
                    mock.patch.object(render_engine, "choose_parallel_worker_count", return_value=2), \
                    mock.patch.object(render_engine, "convert_hdr_video_to_sdr", wraps=render_engine.convert_hdr_video_to_sdr) as conv:
                render_engine.render_mv_video(
                    audio_path=wav_path,
                    visual_path=src,
                    cd_cover_path="",
                    song_title="HdrSmoke",
                    output_path=out_p,
                    full_subtitles=[(0.1, 1.3, "HDR 測試")],
                    style_cfg=cfg,
                    enable_parallel=True,
                )
            self.assertEqual(conv.call_count, 1)
            self.assertTrue(os.path.isfile(out_p))
            self.assertEqual([n for n in os.listdir(tmp_root) if n.startswith("dreamer_sdr_")], [])
        finally:
            shutil.rmtree(td, ignore_errors=True)

    def test_non_hdr_video_is_not_converted(self):
        import subprocess
        from lyrics_aligner import get_ffmpeg_exe
        td = tempfile.mkdtemp(prefix="dreamer_sdr_test_")
        try:
            src = os.path.join(td, "sdr_src.mp4")
            subprocess.run(
                [get_ffmpeg_exe(), "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi",
                 "-i", "testsrc=size=160x90:rate=10", "-t", "1", "-pix_fmt", "yuv420p", src],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            )
            with mock.patch.object(tempfile, "tempdir", td), \
                    mock.patch.object(render_engine, "convert_hdr_video_to_sdr") as conv:
                self.assertEqual(render_engine.prepare_sdr_video(src, allow_convert=True), (src, False))
                conv.assert_not_called()
        finally:
            shutil.rmtree(td, ignore_errors=True)


class TestBatch1AuditFixes(unittest.TestCase):
    """驗證第 1 批體檢修復：節拍防呆、GPU 標籤正規化與空背景渲染保護。"""

    def test_beat_analyzer_silent_nan_and_short_duration(self):
        from core.beat_analyzer import analyze_audio_rhythm, suggest_short_chorus_range

        sr = 22050
        silent = np.zeros(sr * 15, dtype=np.float32)
        res_silent = analyze_audio_rhythm(silent, sr=sr, duration=15.0)
        self.assertEqual(res_silent["bpm"], 120.0)
        self.assertEqual(res_silent["beats"], [])
        self.assertEqual(res_silent["chorus_ranges"], [])

        corrupt = np.zeros(sr * 4, dtype=np.float32)
        corrupt[100:200] = np.nan
        corrupt[300:350] = np.inf
        res_corrupt = analyze_audio_rhythm(corrupt, sr=sr, duration=4.0)
        self.assertFalse(np.isnan(res_corrupt["bpm"]))
        self.assertEqual(res_corrupt["beats"], [])

        s0, e0 = suggest_short_chorus_range(res_silent, duration=0.8, min_dur=30.0)
        self.assertEqual((s0, e0), (0.0, 0.8))

    def test_gpu_motion_uv_normalizes_chinese_labels_and_uses_bass(self):
        from core.gpu_compositor import compute_motion_uv_params

        self.assertEqual(compute_motion_uv_params(1.2, "靜止 (無動態)"), (1.0, 0.0, 0.0))
        z0, _, _ = compute_motion_uv_params(1.0, "節拍低音律動 (重拍微震)", bass_energy=0.0, beat_pulse=0.5)
        z1, _, _ = compute_motion_uv_params(1.0, "節拍低音律動 (重拍微震)", bass_energy=1.0, beat_pulse=0.5)
        self.assertGreater(z1, z0)

    def test_build_frame_renderer_empty_visual_fallback_and_missing_custom_font(self):
        sr = 22050
        y = np.zeros(sr * 2, dtype=np.float32)
        cfg = {
            "aspect_ratio": "9:16",
            "bg_dim": 20,
            "bg_blur": 0,
            "bg_motion": "靜止 (無動態)",
            "wave_style": "底部頻譜柱形圖",
            "color_theme": "electric_blue",
            "subtitle_effect": "karaoke_sweep",
            "sub_backdrop": "none",
            "cd_size": "medium",
            "enable_glow": True,
            "enable_vignette": True,
            "enable_scrim": True,
            "enable_gpu": False,
            "enable_cd": False,
            "enable_wave": True,
            "enable_pb": False,
            "enable_subtitles": True,
            "sub_offset_x": 0,
            "sub_offset_y": 0,
            "wave_offset_y": 0,
            "cd_offset_x": 0,
            "cd_offset_y": 0,
            "pb_offset_y": 0,
        }
        make_frame, clips = render_engine._build_frame_renderer(
            y_vis=y,
            sr_vis=sr,
            duration=2.0,
            visual_path="",
            cd_cover_path="",
            display_title="FallbackTest",
            subtitles=[(0.0, 1.5, "Hello world second line")],
            word_timing_map={},
            style_cfg=cfg,
            fd=0.0,
            cancel_check=lambda: False,
            fps=10,
        )
        try:
            frame = make_frame(0.5)
            self.assertEqual(frame.shape, (1920, 1080, 3))
        finally:
            for c in clips:
                render_engine._safe_close_clip(c)


class TestBatch2AuditFixes(unittest.TestCase):
    """驗證第 2 批體檢修復：品質還原、批次佇列重試/去重/專案設定還原與視窗關閉保護。"""

    def test_quality_fast_label_roundtrip(self):
        from core.config import QUALITY_KEY_TO_LABEL, label_to_key, migrate_config_for_ui

        self.assertEqual(QUALITY_KEY_TO_LABEL["fast"], "極速渲染")
        self.assertEqual(label_to_key("quality_mode", "極速渲染", "hq"), "fast")
        self.assertEqual(migrate_config_for_ui({"quality_mode": "fast"})["quality_mode"], "極速渲染")
        # 舊版標籤仍相容
        self.assertEqual(label_to_key("quality_mode", "極速壓製 (較大檔)", "hq"), "fast")
        self.assertEqual(migrate_config_for_ui({"quality_mode": "極速壓製 (較大檔)"})["quality_mode"], "極速渲染")

    def test_batch_queue_retries_cancelled_and_passes_trim(self):
        from core.projects import BatchRenderQueue

        q = BatchRenderQueue()
        q.add_job(
            title="TrimSong",
            audio_path="a.mp3",
            visual_path="b.jpg",
            cd_cover_path="",
            lyrics_text="",
            output_path="out.mp4",
            style_cfg={},
            subtitles=[],
            start_sec=12.5,
            end_sec=45.0,
        )
        calls = []

        def _fake_render(**kwargs):
            calls.append(kwargs)
            if len(calls) == 1:
                raise InterruptedError("cancelled")
            return kwargs["output_path"]

        res1 = q.run_all(_fake_render)
        self.assertTrue(res1["cancelled"])
        self.assertEqual(q.jobs[0]["status"], "cancelled")

        res2 = q.run_all(_fake_render)
        self.assertFalse(res2["cancelled"])
        self.assertEqual(res2["done"], 1)
        self.assertEqual(q.jobs[0]["status"], "done")
        self.assertEqual(calls[-1]["start_sec"], 12.5)
        self.assertEqual(calls[-1]["end_sec"], 45.0)

    def test_batch_project_settings_and_unique_path(self):
        from core.projects import BatchRenderQueue
        from studio.render_mixin import RenderMixin

        class _Dummy(RenderMixin):
            def __init__(self):
                self.batch_queue = BatchRenderQueue()

        d = _Dummy()
        base = {
            "aspect_ratio": "16:9",
            "wave_style": "symmetric_neon",
            "wave_color": "electric_blue",
            "font_size": 50,
            "fps": 30,
            "quality_mode": "hq",
            "enable_loudnorm": False,
        }
        proj = {
            "aspect_ratio": "9:16",
            "wave_style": "底部頻譜柱形圖",
            "wave_color": "櫻花柔粉",
            "font_size": "64 (特大)",
            "output_fps": "60fps (超順)",
            "quality_mode": "極速渲染",
            "enable_loudnorm": True,
        }
        restored = d._style_cfg_from_project_settings(proj, base)
        self.assertEqual(restored["aspect_ratio"], "9:16")
        self.assertEqual(restored["wave_style"], "bottom_spectrum")
        self.assertEqual(restored["wave_color"], "sakura_pink")
        self.assertEqual(restored["font_size"], 64)
        self.assertEqual(restored["fps"], 60)
        self.assertEqual(restored["quality_mode"], "fast")
        self.assertTrue(restored["enable_loudnorm"])

        p1 = d._unique_batch_output_path("C:/tmp/Song_rendered.mp4")
        d.batch_queue.add_job(
            title="Song", audio_path="a", visual_path="v", cd_cover_path="",
            lyrics_text="", output_path=p1, style_cfg={}, subtitles=[],
        )
        p2 = d._unique_batch_output_path("C:/tmp/Song_rendered.mp4")
        self.assertNotEqual(os.path.normcase(p1), os.path.normcase(p2))
        self.assertTrue(p2.endswith("_2.mp4"))

    def test_batch_dialog_blocks_close_while_running(self):
        from PyQt6.QtWidgets import QApplication
        from core.projects import BatchRenderQueue
        from ui_widgets import BatchQueueDialog

        app = QApplication.instance() or QApplication([])
        dlg = BatchQueueDialog(queue=BatchRenderQueue(), render_fn=lambda **kw: "")
        try:
            dlg._running = True
            dlg.accept()
            dlg.reject()
            self.assertIn("請先按", dlg.lbl_status.text())
            dlg._running = False
            dlg.accept()
            self.assertEqual(dlg.result(), dlg.DialogCode.Accepted)
        finally:
            dlg.close()
            app.processEvents()


class TestBatch3AuditFixes(unittest.TestCase):
    """驗證第 3 批體檢修復：CLI --align 與預設鍵、本機翻譯器、時間戳進位與 YouTube 章節規範。"""

    def test_timestamp_rollover_never_produces_60_seconds(self):
        from core.lyrics_ops import clean_filename, format_mmss_short

        self.assertEqual(lyrics_aligner.format_timestamp_mmss(59.996, with_ms=True), "01:00.00")
        self.assertEqual(lyrics_aligner.format_timestamp_mmss(59.6, with_ms=False), "01:00")
        self.assertEqual(lyrics_aligner.format_timestamp_srt(59.9999), "00:01:00,000")
        self.assertEqual(lyrics_aligner.format_timestamp_srt(3599.9999), "01:00:00,000")
        self.assertEqual(lyrics_aligner.format_timestamp_ass(59.996), "0:01:00.00")
        self.assertEqual(format_mmss_short(59.96), "01:00.0")
        self.assertEqual(clean_filename("CON"), "MV_Rendered")
        self.assertEqual(clean_filename("Song... "), "Song")

    def test_local_translator_range_prefix_and_transport_error_no_storm(self):
        from core.local_translator import (
            TranslatorTransportError,
            split_timestamp_prefix,
            translate_lyrics_text,
        )

        p1, t1 = split_timestamp_prefix("00:12.34-00:16.50, Hello world")
        self.assertEqual(p1, "00:12.34-00:16.50, ")
        self.assertEqual(t1, "Hello world")

        p2, t2 = split_timestamp_prefix("[00:12.00][01:20.00] Chorus line")
        self.assertEqual(p2, "[00:12.00][01:20.00] ")
        self.assertEqual(t2, "Chorus line")

        # TransportError 不應觸發遞迴對半拆批風暴（只呼叫 1 次即中止）
        call_cnt = [0]

        def _failing_transport(**_kw):
            call_cnt[0] += 1
            raise TranslatorTransportError("connection refused")

        with self.assertRaises(TranslatorTransportError):
            translate_lyrics_text(
                "\n".join(f"00:{i:02d}.00, Line {i}" for i in range(10)),
                model="test-model",
                chat_fn=_failing_transport,
            )
        self.assertEqual(call_cnt[0], 1)

    def test_cli_defaults_and_align_pipeline_signature(self):
        from pathlib import Path
        import cli

        cfg = cli.build_default_style_cfg()
        self.assertEqual(cfg["subtitle_effect"], "karaoke_sweep")
        self.assertEqual(cfg["sub_backdrop"], "frosted_pill")

        td = tempfile.mkdtemp(prefix="dreamer_cli_align_")
        try:
            audio_p = os.path.join(td, "song.wav")
            img_p = os.path.join(td, "bg.png")
            out_p = os.path.join(td, "out.mp4")
            Path(audio_p).write_bytes(b"RIFF")
            Image.new("RGB", (64, 64), (10, 20, 30)).save(img_p)

            align_calls = []

            def _fake_align(**kw):
                align_calls.append(kw)
                return {"lines": [{"start": 0.5, "end": 2.0, "text": "Aligned line", "words": []}]}

            with mock.patch.object(lyrics_aligner, "align_lyrics", side_effect=_fake_align), \
                    mock.patch.object(cli, "render_mv_video", return_value=out_p), \
                    mock.patch.object(cli, "_release_gpu_vram"):
                res = cli.render_single_song_pipeline(
                    audio_path=audio_p,
                    visual_path=img_p,
                    output_mp4=out_p,
                    align=True,
                    whisper_model="small",
                    quiet=True,
                )
            self.assertEqual(len(align_calls), 1)
            self.assertEqual(align_calls[0]["media_path"], str(Path(audio_p).resolve()))
            self.assertEqual(res["main_mp4"], out_p)
        finally:
            shutil.rmtree(td, ignore_errors=True)

    def test_youtube_chapters_min_10s_and_over_one_hour(self):
        from core.youtube_kit import _fmt_yt_chapter_time, build_youtube_chapters

        self.assertEqual(_fmt_yt_chapter_time(3665), "1:01:05")
        # 第一句在 5 秒（< 10 秒）不可產生 5 秒前奏章節
        ch_short_intro = build_youtube_chapters("00:05.00, First line\n00:35.00, Chorus\n", duration=60.0)
        self.assertEqual(ch_short_intro[0], ("00:00", "主歌 Verse"))
        self.assertFalse(any(ts == "00:05" for ts, _ in ch_short_intro))

        # 第一句在 12 秒（>= 10 秒）則保留前奏＋主歌
        ch_long_intro = build_youtube_chapters("00:12.00, First line\n", duration=60.0)
        self.assertEqual(ch_long_intro[0], ("00:00", "前奏 Intro"))
        self.assertEqual(ch_long_intro[1], ("00:12", "主歌 Verse"))


class TestBatch4And5AuditFixes(unittest.TestCase):
    """驗證第 4、5 批體檢修復：FFT/Alpha 優化、多時間戳 LRC、shift_aligned_cache 保留標記與 Preflight 安全區。"""

    def test_multi_timestamp_lrc_and_shift_preserves_marks(self):
        lrc = "[00:12.00][01:20.00] 副歌重複句\n[00:16.00] 下一句\n"
        subs = lyrics_aligner.parse_any_subtitles(lrc)
        starts = [round(s, 1) for s, _e, t in subs if "副歌重複句" in t]
        self.assertEqual(starts, [12.0, 80.0])

        shifted = lyrics_aligner.shift_aligned_cache(
            [{"start": 1.0, "end": 3.0, "text": "A", "words": [], "unmatched": True, "supplemented": True}],
            delta_sec=2.0,
        )
        self.assertEqual(shifted[0]["start"], 3.0)
        self.assertTrue(shifted[0].get("unmatched"))
        self.assertTrue(shifted[0].get("supplemented"))

    def test_preflight_shorts_safe_zone_no_1px_cliff_and_respects_enable_subtitles(self):
        from core.preflight import check_shorts_safe_zone

        # 置中微調 +1px 不應誤報右側按鈕遮擋
        issues_1px = check_shorts_safe_zone(
            enable_cd=False, cd_diameter=200,
            short_cd_off_x=0, short_cd_off_y=0,
            short_sub_off_x=1, short_sub_off_y=0,
            short_font_size=56,
        )
        self.assertEqual(issues_1px, [])

        # 關閉字幕時不應報字幕安全區警告
        issues_disabled = check_shorts_safe_zone(
            enable_cd=False, cd_diameter=200,
            short_cd_off_x=0, short_cd_off_y=0,
            short_sub_off_x=400, short_sub_off_y=600,
            short_font_size=56,
            enable_subtitles=False,
        )
        self.assertEqual(issues_disabled, [])

    def test_fft_cache_and_alpha_scale_lut(self):
        from mv_renderer import _apply_alpha_scale, compute_log_spectrum

        sr = 22050
        t = np.linspace(0, 2048 / sr, 2048, dtype=np.float32)
        wave = np.sin(2 * np.pi * 440.0 * t).astype(np.float32)
        h1 = compute_log_spectrum(wave, sr, 60)
        h2 = compute_log_spectrum(wave, sr, 60)
        np.testing.assert_allclose(h1, h2)
        self.assertGreater(float(np.max(h1)), 0.0)

        img = Image.new("RGBA", (16, 16), (100, 150, 200, 200))
        scaled = _apply_alpha_scale(img, 0.5)
        self.assertEqual(scaled.getpixel((0, 0)), (100, 150, 200, 100))


class TestBatch6FinalCleanup(unittest.TestCase):
    """驗證第 6 批收尾修復：OOM 區隔、word_pop 快取、局部底框與預覽快取防位址重用。"""

    def test_vram_oom_distinguished_from_dll_error(self):
        self.assertTrue(lyrics_aligner._is_vram_oom_error(RuntimeError("CUDA out of memory")))
        self.assertFalse(lyrics_aligner._is_vram_oom_error(RuntimeError("cublas64_12.dll not found")))
        self.assertTrue(lyrics_aligner._is_cuda_runtime_error(RuntimeError("cublas64_12.dll not found")))

    def test_word_pop_uses_subtitle_layer_cache_and_frosted_pill_renders(self):
        from mv_renderer import SubtitleLayerCache, draw_subtitle_on_overlay, load_font

        cache = SubtitleLayerCache(max_items=16)
        ov = Image.new("RGBA", (640, 360), (0, 0, 0, 0))
        f_main = load_font("", 32)
        f_sub = load_font("", 20)
        subs = [(0.0, 3.0, "Hello world")]
        draw_subtitle_on_overlay(
            overlay=ov, W=640, H=360, t=0.5, subtitles=subs,
            word_timing_map={}, font_main=f_main, font_sub=f_sub, font_preview=f_sub,
            subtitle_effect="word_pop", enable_glow=True,
            accent_rgb=(56, 189, 248), sub_offset_x=0, sub_offset_y=0,
            sub_backdrop="frosted_pill", cache=cache,
        )
        self.assertGreater(len(cache._cache), 0)


class TestMVEditingFeatures(unittest.TestCase):
    """驗證 4 大 MV 輕量剪輯新功能：波形時間軸標記、分鏡 In/Out 與變速、單曲多段 Shorts、固定片頭片尾拼接。"""

    def test_timeline_beats_storyboard_cuts_and_extra_shorts_paint(self):
        from PyQt6.QtWidgets import QApplication
        from ui_widgets import StudioTimelineWidget

        app = QApplication.instance() or QApplication([])
        tl = StudioTimelineWidget()
        tl.resize(720, 140)
        tl.set_data(
            duration=120.0,
            cur_time=35.0,
            envelope=np.linspace(0.1, 1.0, 640, dtype=np.float32),
            subtitles=[(10.0, 14.0, "第一句", 1), (32.0, 38.0, "副歌句", 2)],
            unmatched_lines=set(),
            c1=(34, 211, 238),
            c2=(124, 107, 245),
            show_short_band=True,
            short_start=30.0,
            short_end=60.0,
            beats=[10.0, 10.5, 11.0, 30.0, 30.5],
            storyboard_cuts=[(28.0, 1), (64.0, 2)],
            extra_short_ranges=[(70.0, 102.0, "高潮2")],
        )
        tl.set_zoom(3.0, anchor_sec=35.0)
        pm = tl.grab()
        self.assertGreater(pm.width(), 0)
        self.assertEqual(len(tl._beats), 5)
        self.assertEqual(len(tl._storyboard_cuts), 2)
        self.assertEqual(len(tl._extra_short_ranges), 1)
        tl.close()
        app.processEvents()

    def test_storyboard_clip_in_out_and_speed(self):
        # 10s 影片僅取 2.0s~6.0s 區間、以 2.0x 播速循環
        t1, _, _ = render_engine.compute_video_loop_sample(
            t_local=1.0, dur=10.0, loop_mode="loop", clip_in=2.0, clip_out=6.0, speed=2.0,
        )
        self.assertAlmostEqual(t1, 4.0, places=2)
        t2, _, _ = render_engine.compute_video_loop_sample(
            t_local=3.0, dur=10.0, loop_mode="loop", clip_in=2.0, clip_out=6.0, speed=2.0,
        )
        self.assertGreaterEqual(t2, 2.0)
        self.assertLessEqual(t2, 6.0)
        # 0.5x 慢動作：t_local=2.0 -> 前進 1.0s -> 3.0s
        t3, _, _ = render_engine.compute_video_loop_sample(
            t_local=2.0, dur=10.0, loop_mode="loop", clip_in=2.0, clip_out=6.0, speed=0.5,
        )
        self.assertAlmostEqual(t3, 3.0, places=2)

    def test_suggest_multi_short_ranges_non_overlapping(self):
        from core.beat_analyzer import suggest_multi_short_ranges

        rhythm = {
            "beats": [float(i) * 0.5 for i in range(360)],
            "chorus_ranges": [(32.0, 62.0), (110.0, 142.0)],
        }
        ranges = suggest_multi_short_ranges(rhythm, duration=180.0, count=3)
        self.assertEqual(len(ranges), 3)
        for i in range(len(ranges)):
            s, e, lbl = ranges[i]
            self.assertGreaterEqual(e - s, 25.0)
            self.assertTrue(lbl)
            if i > 0:
                self.assertGreaterEqual(s, ranges[i - 1][1] - 4.1)

    def test_concat_intro_outro_videos_e2e(self):
        import subprocess
        from lyrics_aligner import get_ffmpeg_exe

        td = tempfile.mkdtemp(prefix="dreamer_concat_test_")
        try:
            ff = get_ffmpeg_exe()
            intro_p = os.path.join(td, "intro.mp4")
            main_p = os.path.join(td, "main.mp4")
            outro_p = os.path.join(td, "outro.mp4")
            # 1s 無音軌片頭 + 1.5s 含音軌主片 + 1s 無音軌片尾
            subprocess.run(
                [ff, "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=blue:s=160x90:r=15:d=1.0",
                 "-pix_fmt", "yuv420p", intro_p],
                check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            )
            subprocess.run(
                [ff, "-y", "-hide_banner", "-loglevel", "error",
                 "-f", "lavfi", "-i", "color=c=red:s=320x180:r=15:d=1.5",
                 "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=1.5",
                 "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", main_p],
                check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            )
            subprocess.run(
                [ff, "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=green:s=160x90:r=15:d=1.0",
                 "-pix_fmt", "yuv420p", outro_p],
                check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            )
            render_engine.concat_intro_outro_videos(
                main_mp4=main_p, output_path=main_p,
                width=320, height=180, fps=15,
                intro_path=intro_p, outro_path=outro_p, use_gpu=False,
            )
            info = render_engine.probe_media_info(main_p)
            self.assertTrue(info["has_video"])
            self.assertTrue(info["has_audio"])
            self.assertGreaterEqual(info["duration"], 3.1)
            self.assertLessEqual(info["duration"], 4.0)
        finally:
            shutil.rmtree(td, ignore_errors=True)


class TestMainstreamUpgrades(unittest.TestCase):
    """驗證 5 大主流加值功能：爆款逐字高亮＋雙語配色、GPU調色＋色差、KTV伴奏、多平台安全區＋Spotify Canvas、專案ZIP搬家。"""

    def test_word_highlight_and_bilingual_color_render(self):
        from core.config import normalize_bilingual_color_key, normalize_color_grade_key, normalize_subtitle_effect_key
        from mv_renderer import SubtitleLayerCache, draw_subtitle_on_overlay, load_font

        self.assertEqual(normalize_subtitle_effect_key("🔥 逐字高亮跳動 (TikTok爆款)"), "word_highlight")
        self.assertEqual(normalize_bilingual_color_key("暖金電影"), "warm_gold")
        self.assertEqual(normalize_color_grade_key("🌃 賽博冷藍"), "cyber_cool")

        cache = SubtitleLayerCache(max_items=16)
        ov = Image.new("RGBA", (640, 360), (0, 0, 0, 0))
        f_main = load_font("", 32)
        f_sub = load_font("", 20)
        subs = [(0.0, 3.0, "Hello world || 你好世界")]
        bbox = draw_subtitle_on_overlay(
            overlay=ov, W=640, H=360, t=0.8, subtitles=subs,
            word_timing_map={}, font_main=f_main, font_sub=f_sub, font_preview=f_sub,
            subtitle_effect="word_highlight", enable_glow=True,
            accent_rgb=(56, 189, 248), sub_offset_x=0, sub_offset_y=0,
            sub_backdrop="none", cache=cache, bilingual_sub_color="warm_gold",
        )
        self.assertIsNotNone(bbox)
        self.assertGreater(int(np.asarray(ov)[:, :, 3].max()), 100)

    def test_gpu_color_grade_and_chromatic_aberration(self):
        from core.gpu_compositor import create_gpu_compositor

        comp = create_gpu_compositor(160, 90)
        if comp is None:
            self.skipTest("無可用 OpenGL 3.3 GPU 環境")
        try:
            bg = Image.new("RGB", (160, 90), (120, 120, 120))
            ov = Image.new("RGBA", (160, 90), (0, 0, 0, 0))
            comp.set_background_image(bg, key="grade_test", slot="a")
            f_none = comp.compose_frame(ov, bg_dim_pct=0, enable_vignette=False, enable_scrim=False, color_grade="none").copy()
            f_warm = comp.compose_frame(ov, bg_dim_pct=0, enable_vignette=False, enable_scrim=False, color_grade="warm_film", chroma_ab=0.004).copy()
            # warm_film 應拉高 R/B 比例
            self.assertGreater(float(f_warm[:, :, 0].mean()), float(f_warm[:, :, 2].mean()))
            self.assertFalse(np.array_equal(f_none, f_warm))
        finally:
            comp.release()

    def test_multi_platform_guide_and_spotify_canvas_e2e(self):
        from PyQt6.QtWidgets import QApplication
        from ui_widgets import CinemaPreviewCanvas

        app = QApplication.instance() or QApplication([])
        cv = CinemaPreviewCanvas()
        cv.set_short_platform("TikTok")
        self.assertEqual(cv._short_platform, "tiktok")
        cv.set_short_platform("IG Reels")
        self.assertEqual(cv._short_platform, "reels")
        cv.set_short_platform("YouTube Shorts")
        self.assertEqual(cv._short_platform, "youtube")
        cv.close()
        app.processEvents()

        td = tempfile.mkdtemp(prefix="dreamer_canvas_test_")
        try:
            bg_p = os.path.join(td, "cover.png")
            out_p = os.path.join(td, "canvas.mp4")
            Image.new("RGB", (180, 320), (40, 80, 140)).save(bg_p)
            render_engine.export_spotify_canvas(bg_p, out_p, duration=3.0, fps=15, width=180, height=320)
            info = render_engine.probe_media_info(out_p)
            self.assertTrue(info["has_video"])
            self.assertFalse(info["has_audio"])
            self.assertGreaterEqual(info["duration"], 2.7)
        finally:
            shutil.rmtree(td, ignore_errors=True)

    def test_project_bundle_zip_export_and_import_roundtrip(self):
        from core.projects import export_project_bundle_zip, import_project_bundle_zip

        td = tempfile.mkdtemp(prefix="dreamer_bundle_test_")
        try:
            src_dir = os.path.join(td, "src")
            ext_dir = os.path.join(td, "extracted")
            os.makedirs(src_dir, exist_ok=True)
            a_p = os.path.join(src_dir, "song.mp3")
            v_p = os.path.join(src_dir, "bg.png")
            with open(a_p, "wb") as f:
                f.write(b"FAKE_MP3")
            Image.new("RGB", (32, 32), (10, 20, 30)).save(v_p)

            doc = {
                "name": "PortableSong",
                "settings": {"watermark_path": v_p},
                "session": {
                    "song_title": "PortableSong",
                    "audio_path": a_p,
                    "visual_path": v_p,
                    "storyboard_items": [{"path": v_p, "start_sec": 0.0}],
                },
            }
            zip_p = os.path.join(td, "PortableSong_bundle.zip")
            res = export_project_bundle_zip(doc, zip_p)
            self.assertEqual(res["asset_count"], 2)
            self.assertTrue(os.path.isfile(zip_p))

            restored = import_project_bundle_zip(zip_p, ext_dir)
            self.assertTrue(os.path.isfile(restored["session"]["audio_path"]))
            self.assertTrue(os.path.isfile(restored["session"]["visual_path"]))
            self.assertTrue(restored["session"]["audio_path"].startswith(os.path.abspath(ext_dir)))
            self.assertEqual(restored["session"]["visual_path"], restored["settings"]["watermark_path"])
        finally:
            shutil.rmtree(td, ignore_errors=True)


class TestAudioMixerAndVolumeCurve(unittest.TestCase):
    """DAW 雙軌混音（人聲／伴奏）與時間軸音量關鍵影格折線單元測試。"""

    def test_volume_curve_interpolation_and_flags(self):
        from core.audio_mixer import (
            default_audio_mix_config,
            evaluate_volume_curve,
            is_mix_active,
            needs_stems,
            normalize_volume_curve,
        )

        cfg = default_audio_mix_config()
        self.assertFalse(is_mix_active(cfg))
        self.assertFalse(needs_stems(cfg))

        # 亂序與重複時間點（< 5ms）自動排序並合併
        pts = normalize_volume_curve([[2.0, 6.0], [0.0, 0.0], [2.002, 4.0], [5.0, -30.0]], duration=4.0)
        self.assertEqual(len(pts), 3)
        self.assertEqual(pts[0], [0.0, 0.0])
        self.assertEqual(pts[1][1], 4.0)
        self.assertEqual(pts[2], [4.0, -24.0])  # clamped to duration & -24 dB

        env = evaluate_volume_curve([[0.0, 0.0], [1.0, 6.0]], n_samples=1000, sr=1000)
        self.assertAlmostEqual(float(env[0]), 1.0, places=3)
        self.assertAlmostEqual(float(env[-1]), 10.0 ** (6.0 / 20.0), places=2)

        cfg["curves"]["master"] = [[1.0, 3.0]]
        self.assertTrue(is_mix_active(cfg))
        self.assertFalse(needs_stems(cfg))

        cfg["vocal_gain_db"] = 2.5
        self.assertTrue(needs_stems(cfg))

    def test_mix_audio_arrays_stems_mute_and_soft_limit(self):
        from core.audio_mixer import default_audio_mix_config, mix_audio_arrays

        sr = 1000
        n = 2000
        vocals = np.full((n, 2), 0.25, dtype=np.float32)
        inst = np.full((n, 2), 0.25, dtype=np.float32)

        # 靜音伴奏 + 推大人聲 +12 dB（應自動軟限幅 <= 0.99 不爆音）
        cfg = default_audio_mix_config()
        cfg["inst_mute"] = True
        cfg["vocal_gain_db"] = 12.0
        out = mix_audio_arrays(None, sr=sr, mix_cfg=cfg, vocals_audio=vocals, inst_audio=inst)
        self.assertEqual(out.shape, (n, 2))
        self.assertLessEqual(float(np.max(np.abs(out))), 0.991)
        self.assertGreater(float(np.mean(out)), 0.85)

        # 段落音量曲線：0~1s 正常 (0 dB)、1~2s 拉高 (+6 dB)
        cfg2 = default_audio_mix_config()
        cfg2["curves"]["master"] = [[0.0, 0.0], [0.99, 0.0], [1.01, 6.0], [2.0, 6.0]]
        orig = np.full(n, 0.2, dtype=np.float32)
        out2 = mix_audio_arrays(orig, sr=sr, mix_cfg=cfg2)
        self.assertAlmostEqual(float(np.mean(out2[:900])), 0.2, places=2)
        self.assertAlmostEqual(float(np.mean(out2[1100:])), 0.2 * (10.0 ** (6.0 / 20.0)), places=2)

    def test_render_mixed_audio_wav_end_to_end(self):
        from core.audio_io import load_audio_stereo_ffmpeg
        from core.audio_mixer import default_audio_mix_config, render_mixed_audio_wav, write_wav_pcm16

        td = tempfile.mkdtemp()
        try:
            sr = 22050
            t = np.arange(sr * 2, dtype=np.float32) / sr
            sig = (0.2 * np.sin(2.0 * np.pi * 440.0 * t)).astype(np.float32)
            stereo = np.stack([sig, sig], axis=1)
            src_wav = os.path.join(td, "src.wav")
            out_wav = os.path.join(td, "mixed.wav")
            write_wav_pcm16(stereo, sr=sr, out_wav_path=src_wav)

            cfg = default_audio_mix_config()
            cfg["curves"]["master"] = [[0.0, -6.0], [0.95, -6.0], [1.05, 6.0], [2.0, 6.0]]
            render_mixed_audio_wav(src_wav, cfg, out_wav, sr=22050)
            self.assertTrue(os.path.isfile(out_wav))
            dec, dur = load_audio_stereo_ffmpeg(out_wav, sr=22050)
            self.assertGreater(dur, 1.9)
            rms_first = float(np.sqrt(np.mean(dec[: sr // 2] ** 2)))
            rms_second = float(np.sqrt(np.mean(dec[int(sr * 1.2) :] ** 2)))
            self.assertGreater(rms_second / max(1e-6, rms_first), 3.0)
        finally:
            shutil.rmtree(td, ignore_errors=True)

    def test_timeline_volume_curve_mapping_and_snap(self):
        from PyQt6.QtWidgets import QApplication
        from ui_widgets import StudioTimelineWidget

        app = QApplication.instance() or QApplication([])
        tl = StudioTimelineWidget()
        tl.resize(900, 148)
        tl._duration = 60.0
        tl.set_volume_curve_state(True, "vocals", [[10.0, 3.0], [30.0, -6.0]])
        y0 = tl._db_to_y(0.0)
        self.assertEqual(tl._y_to_db(y0), 0.0)
        self.assertEqual(tl._y_to_db(y0 + 0.5), 0.0)  # magnetic snap to 0 dB
        px = tl._sec_to_x(10.0)
        py = tl._db_to_y(3.0)
        self.assertEqual(tl._hit_vol_point(px, py), 0)
        tl.close()

    def test_ambient_sfx_presets_and_mixer_integration(self):
        from core.ambient_sfx import generate_ambient_array
        from core.audio_mixer import (
            default_audio_mix_config,
            has_active_ambient,
            is_mix_active,
            mix_audio_arrays,
            needs_stems,
            normalize_audio_mix_config,
            write_wav_pcm16,
        )

        sr = 22050
        n = sr * 3
        for preset in ("rain", "vinyl", "pink", "white"):
            st = generate_ambient_array(preset, n_samples=n, sr=sr, channels=2)
            self.assertIsNotNone(st)
            self.assertEqual(st.shape, (n, 2))
            self.assertEqual(st.dtype, np.float32)
            self.assertTrue(np.all(np.isfinite(st)))
            # 中段應有穩定能量，起點與終點經餘弦淡入淡出應趨近 0
            mid_rms = float(np.sqrt(np.mean(st[sr : 2 * sr] ** 2)))
            self.assertGreater(mid_rms, 0.05)
            self.assertLess(float(np.max(np.abs(st[:4]))), 0.01)
            self.assertLess(float(np.max(np.abs(st[-4:]))), 0.01)

            mono = generate_ambient_array(preset, n_samples=n, sr=sr, channels=1)
            self.assertEqual(mono.shape, (n,))

        # 僅開啟背景環境音時：is_mix_active=True，但 needs_stems=False（免跑 Demucs）
        cfg = default_audio_mix_config()
        cfg["ambient_preset"] = "rain"
        cfg["ambient_gain_db"] = -18.0
        self.assertTrue(has_active_ambient(cfg))
        self.assertTrue(is_mix_active(cfg))
        self.assertFalse(needs_stems(cfg))

        # 參數正規化防護
        bad_cfg = normalize_audio_mix_config({"ambient_preset": "unknown_xyz", "ambient_gain_db": 99.0})
        self.assertEqual(bad_cfg["ambient_preset"], "none")
        self.assertEqual(bad_cfg["ambient_gain_db"], -4.0)

        # 混音輸出應將環境音疊加進原音訊且不超過軟限幅上限
        silence = np.zeros((n, 2), dtype=np.float32)
        mixed = mix_audio_arrays(silence, sr=sr, mix_cfg=cfg)
        self.assertEqual(mixed.shape, (n, 2))
        self.assertGreater(float(np.sqrt(np.mean(mixed[sr : 2 * sr] ** 2))), 0.01)
        self.assertLessEqual(float(np.max(np.abs(mixed))), 0.991)

        # 自訂環境音無縫循環（0.6s 短檔循環填滿 3.0s）
        td = tempfile.mkdtemp()
        try:
            short_n = int(sr * 0.6)
            t = np.arange(short_n, dtype=np.float32) / sr
            tone = (0.3 * np.sin(2.0 * np.pi * 220.0 * t)).astype(np.float32)
            custom_wav = os.path.join(td, "loop_amb.wav")
            write_wav_pcm16(np.stack([tone, tone], axis=1), sr=sr, out_wav_path=custom_wav)
            looped = generate_ambient_array("custom", n_samples=n, sr=sr, channels=2, custom_path=custom_wav)
            self.assertIsNotNone(looped)
            self.assertEqual(looped.shape, (n, 2))
            self.assertGreater(float(np.sqrt(np.mean(looped[sr : 2 * sr] ** 2))), 0.08)
        finally:
            shutil.rmtree(td, ignore_errors=True)

    def test_bg_video_audio_looping_and_render_mix(self):
        """背景 MP4 原音可選開關、無縫循環至整首歌長度並依 dB 音量混入。"""
        import subprocess
        from core.audio_io import load_audio_stereo_ffmpeg
        from core.audio_mixer import (
            default_audio_mix_config,
            is_mix_active,
            mix_audio_arrays,
            render_mixed_audio_wav,
            write_wav_pcm16,
        )
        from lyrics_aligner import get_ffmpeg_exe

        cfg = default_audio_mix_config()
        self.assertFalse(cfg["bg_video_audio_enabled"])
        cfg["bg_video_audio_enabled"] = True
        cfg["bg_video_audio_db"] = -6.0
        self.assertTrue(is_mix_active(cfg))

        # 陣列級：短背景音（0.5s）自動無縫循環到 2.0s 並依 -6 dB 混入靜音主軌
        sr = 22050
        orig = np.zeros(sr * 2, dtype=np.float32)
        short_bg = np.full(sr // 2, 0.4, dtype=np.float32)
        out = mix_audio_arrays(orig, sr=sr, mix_cfg=cfg, bg_video_audio=short_bg)
        expected_amp = 0.4 * (10.0 ** (-6.0 / 20.0))
        self.assertAlmostEqual(float(np.mean(np.abs(out[int(sr * 1.1) : int(sr * 1.4)]))), expected_amp, places=2)

        # 端到端：用 FFmpeg 建一支 1 秒帶 440Hz 原音的 MP4，混入 2 秒靜音主音檔
        td = tempfile.mkdtemp()
        try:
            src_wav = os.path.join(td, "silent_main.wav")
            write_wav_pcm16(np.zeros((sr * 2, 2), dtype=np.float32), sr=sr, out_wav_path=src_wav)
            bg_mp4 = os.path.join(td, "bg_with_audio.mp4")
            subprocess.run(
                [
                    get_ffmpeg_exe(), "-y", "-loglevel", "error",
                    "-f", "lavfi", "-i", "color=c=0x112233:s=160x90:r=10:d=1",
                    "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=22050:duration=1",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", bg_mp4,
                ],
                check=True,
            )
            out_wav = os.path.join(td, "mixed_with_bg.wav")
            render_mixed_audio_wav(src_wav, cfg, out_wav, bg_video_path=bg_mp4, sr=sr)
            dec, dur = load_audio_stereo_ffmpeg(out_wav, sr=sr)
            self.assertGreater(dur, 1.9)
            # 第 1.2~1.8 秒（已循環第 2 次）仍應有明顯的 440Hz 背景片原音能量（FFmpeg sine 預設約 -18 dBFS，再乘 -6 dB）
            rms_looped = float(np.sqrt(np.mean(dec[int(sr * 1.2) : int(sr * 1.8)] ** 2)))
            self.assertGreater(rms_looped, 0.02)

            # 關閉背景片原音時應維持完全靜音
            cfg_off = default_audio_mix_config()
            out_wav_off = os.path.join(td, "mixed_no_bg.wav")
            render_mixed_audio_wav(src_wav, cfg_off, out_wav_off, bg_video_path=bg_mp4, sr=sr)
            dec_off, _ = load_audio_stereo_ffmpeg(out_wav_off, sr=sr)
            self.assertLess(float(np.sqrt(np.mean(dec_off ** 2))), 1e-4)
        finally:
            shutil.rmtree(td, ignore_errors=True)

    def test_srt_timeline_sync_no_overlap_cache_recovery_and_trim_start(self):
        from core.lyrics_ops import (
            offset_export_lines,
            parse_lyrics_with_cache,
            slice_export_lines_for_range,
        )

        # 1. format_srt 必須防重疊並依起始時間排序
        overlapping = [
            {"start": 2.00, "end": 4.50, "text": "第二句"},
            {"start": 1.00, "end": 2.80, "text": "第一句（原本超時重疊）"},
            {"start": 4.50, "end": 4.60, "text": "超短句"},
            {"start": 4.70, "end": 5.50, "text": "緊接句"},
        ]
        srt_text = lyrics_aligner.format_srt(overlapping)
        parsed_srt = lyrics_aligner.parse_any_subtitles(srt_text)
        self.assertEqual(len(parsed_srt), 4)
        for i in range(len(parsed_srt) - 1):
            self.assertLessEqual(
                parsed_srt[i][1],
                parsed_srt[i + 1][0] + 1e-3,
                f"第 {i + 1} 句結尾不應超過第 {i + 2} 句起點：{parsed_srt}",
            )
        self.assertAlmostEqual(parsed_srt[0][0], 1.0, places=2)
        self.assertAlmostEqual(parsed_srt[0][1], 2.0, places=2)
        self.assertAlmostEqual(parsed_srt[2][1], 4.7, places=2)

        # 2. parse_lyrics_with_cache：改錯字、加雙語 ||、加 [!] 高潮標記後仍能找回 AI 結尾時間
        ai_cache = [
            {"start": 10.00, "end": 12.40, "text": "原歌詞一", "words": []},
            {"start": 25.00, "end": 27.20, "text": "Hello world", "words": []},
            {"start": 40.00, "end": 41.80, "text": "高潮句", "words": []},
        ]
        edited_txt = (
            "00:10.00, 修正錯字一\n"
            "00:25.00, Hello world || 你好世界\n"
            "00:40.00, [!] 高潮句\n"
        )
        refined = parse_lyrics_with_cache(edited_txt, ai_cache)
        self.assertEqual(len(refined), 3)
        self.assertAlmostEqual(refined[0][1], 12.40, places=2)
        self.assertAlmostEqual(refined[1][1], 27.20, places=2)
        self.assertAlmostEqual(refined[2][1], 41.80, places=2)

        # 3. slice_export_lines_for_range 結尾不超出 clip_dur，且 offset_export_lines 正確平移片頭
        raw_exp = [
            {"start": 10.0, "end": 13.0, "text": "A", "words": [{"word": "A", "start": 10.0, "end": 13.0}]},
            {"start": 19.90, "end": 20.50, "text": "Tail", "words": []},
        ]
        sliced = slice_export_lines_for_range(raw_exp, 10.0, 20.0)
        self.assertEqual(len(sliced), 2)
        self.assertAlmostEqual(sliced[0]["start"], 0.0, places=2)
        self.assertAlmostEqual(sliced[0]["end"], 3.0, places=2)
        self.assertLessEqual(sliced[-1]["end"], 10.0 + 1e-6)

        shifted = offset_export_lines(sliced, 3.5)
        self.assertAlmostEqual(shifted[0]["start"], 3.5, places=2)
        self.assertAlmostEqual(shifted[0]["end"], 6.5, places=2)
        self.assertAlmostEqual(shifted[0]["words"][0]["start"], 3.5, places=2)

        # 4. render_mv_video 僅設 start_sec > 0 且 end_sec=None 時也必須實際裁切影片，與 SRT 同步
        import wave
        from core.audio_io import load_audio_mono_ffmpeg
        from core.render_engine import render_mv_video

        with tempfile.TemporaryDirectory() as td:
            sr = 22050
            dur = 3.0
            t = np.linspace(0.0, dur, int(sr * dur), endpoint=False, dtype=np.float32)
            tone = (0.3 * np.sin(2.0 * np.pi * 440.0 * t)).astype(np.float32)
            pcm = (np.clip(np.stack([tone, tone], axis=1), -1.0, 1.0) * 32767.0).astype(np.int16)
            wav_p = os.path.join(td, "trim_start.wav")
            with wave.open(wav_p, "wb") as wf:
                wf.setnchannels(2)
                wf.setsampwidth(2)
                wf.setframerate(sr)
                wf.writeframes(pcm.tobytes())
            bg_p = os.path.join(td, "bg.png")
            Image.new("RGB", (320, 180), (30, 40, 60)).save(bg_p)
            out_p = os.path.join(td, "trimmed.mp4")
            style_min = {
                "aspect_ratio": "16:9", "wave_style": "none", "wave_color": "cyber_blue_pink",
                "font_size": 36, "subtitle_effect": "soft_fade", "sub_backdrop": "none",
                "enable_glow": False, "enable_gpu": False, "enable_cd": False, "cd_diameter": 160,
                "enable_wave": False, "enable_pb": False, "custom_font": "",
                "cd_offset_x": 0, "cd_offset_y": 0, "pb_offset_x": 0, "pb_offset_y": 0,
                "sub_offset_x": 0, "sub_offset_y": 0, "wave_offset_y": 0,
                "bg_dim": 0, "bg_blur": 0, "bg_motion": "static",
                "enable_vignette": False, "enable_scrim": False, "fps": 10,
                "quality_mode": "fast", "ending_effect": "none", "enable_end_black_tail": False,
            }
            render_mv_video(
                audio_path=wav_p,
                visual_path=bg_p,
                cd_cover_path="",
                song_title="TrimStart",
                output_path=out_p,
                full_subtitles=[(1.2, 2.5, "Trimmed Line")],
                style_cfg=style_min,
                start_sec=1.0,
                end_sec=None,
                enable_parallel=False,
            )
            _, out_dur = load_audio_mono_ffmpeg(out_p, sr=22050)
            self.assertGreaterEqual(out_dur, 1.7)
            self.assertLessEqual(out_dur, 2.3)

    def test_intro_title_card_offset_bbox_clamp_and_916_preview(self):
        from core.config import clamp_element_offset
        from mv_renderer import draw_intro_title_card_on_overlay, load_font

        font_m = load_font("", 52)
        font_s = load_font("", 30)

        # 1. 9:16 畫布：offset_x / offset_y 應正確移動標題卡與回傳 bbox
        ov0 = Image.new("RGBA", (1080, 1920), (0, 0, 0, 0))
        b0 = draw_intro_title_card_on_overlay(
            ov0, 1080, 1920, t=1.5, song_title="測試歌名", font_title=font_m, font_sub=font_s,
            offset_x=0, offset_y=0, is_live_preview=True,
        )
        self.assertIsNotNone(b0)

        ov1 = Image.new("RGBA", (1080, 1920), (0, 0, 0, 0))
        b1 = draw_intro_title_card_on_overlay(
            ov1, 1080, 1920, t=1.5, song_title="測試歌名", font_title=font_m, font_sub=font_s,
            offset_x=120, offset_y=260, is_live_preview=True,
        )
        self.assertIsNotNone(b1)
        self.assertEqual(b1[0] - b0[0], 120)
        self.assertEqual(b1[1] - b0[1], 260)

        # 2. clamp_element_offset("intro_card") 必須限制在安全可視區內
        cx, cy = clamp_element_offset("intro_card", 1080, 1920, 9999, -9999)
        self.assertLessEqual(cx, int(1080 * 0.40))
        self.assertGreaterEqual(int(1920 * 0.28) + cy, int(1920 * 0.08))


class TestMultiShortsTimelines(unittest.TestCase):
    """驗證可選新增第 2 支（或多支）9:16 切片時間軸、獨立背景、雙拉桿拖曳、預覽切換與輸出任務。"""

    def test_multi_short_timelines_drag_preview_jobs_preflight_and_session(self):
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        from PyQt6.QtCore import QPointF, Qt
        from PyQt6.QtGui import QMouseEvent
        from PyQt6.QtWidgets import QApplication
        from core import preflight
        import studio_app

        TestMultiShortsTimelines._qapp = QApplication.instance() or QApplication([])
        td = tempfile.mkdtemp()
        win = studio_app.DreamerStudioWindow(prompt_session=False)
        win.save_last_config = lambda: None
        win.save_session_state = lambda: None
        try:
            main_bg = os.path.join(td, "main.png")
            s1_bg = os.path.join(td, "s1_red.png")
            s2_bg = os.path.join(td, "s2_blue.png")
            aud_p = os.path.join(td, "song.wav")
            with open(aud_p, "wb") as f:
                f.write(b"RIFF")
            Image.new("RGB", (640, 360), (40, 200, 40)).save(main_bg)
            Image.new("RGB", (360, 640), (220, 30, 30)).save(s1_bg)
            Image.new("RGB", (360, 640), (30, 30, 220)).save(s2_bg)

            win.audio_duration = 180.0
            win.ent_audio.setText(aud_p)
            win.ent_visual.setText(main_bg)
            win.ent_short_visual.setText(s1_bg)
            win.ent_short_start.setText("00:20.0")
            win.ent_short_end.setText("00:50.0")

            # 預設僅 1 支 9:16
            self.assertEqual(len(win.extra_short_clips), 0)
            self.assertTrue(win.cb_mon_short_slot.isHidden())

            # 新增第 2 支 9:16 切片時間軸，並指定專屬背景 s2_bg
            win._add_new_extra_short_timeline()
            self.assertEqual(len(win.extra_short_clips), 1)
            self.assertFalse(win.cb_mon_short_slot.isHidden())
            self.assertEqual(win.active_short_index, 1)
            win._on_extra_short_visual_selected(0, s2_bg)
            self.assertEqual(win._get_active_short_visual_path(), s2_bg)
            self.assertIsNotNone(win.cached_short_bg_raw)
            px_s2 = np.asarray(win.cached_short_bg_raw.convert("RGB")).mean(axis=(0, 1))
            self.assertGreater(px_s2[2], px_s2[0], "S2 預覽背景應為藍色圖")

            # 切回 S1 預覽 -> 立即切回 S1 的紅色圖與 S1 區間
            win.set_preview_mode("short", short_index=0)
            self.assertEqual(win._get_active_short_visual_path(), s1_bg)
            self.assertEqual(win._get_active_short_time_range(180.0), (20.0, 50.0))
            px_s1 = np.asarray(win.cached_short_bg_raw.convert("RGB")).mean(axis=(0, 1))
            self.assertGreater(px_s1[0], px_s1[2], "S1 預覽背景應為紅色圖")

            # 驗證底部時間軸可同時拖曳 S1 與 S2 的拉桿
            tl = win.timeline
            tl.resize(900, 148)
            win._sync_timeline()

            # 拖曳 S2 左拉桿往右移
            s2_orig_s = win.extra_short_clips[0]["start"]
            x_s2_left = tl._sec_to_x(s2_orig_s)
            y_s2_handle = tl._short_handle_y(1) + 6.0
            x_s2_target = tl._sec_to_x(s2_orig_s + 10.0)
            for etype, pos in (
                (QMouseEvent.Type.MouseButtonPress, QPointF(x_s2_left, y_s2_handle)),
                (QMouseEvent.Type.MouseMove, QPointF(x_s2_target, y_s2_handle)),
                (QMouseEvent.Type.MouseButtonRelease, QPointF(x_s2_target, y_s2_handle)),
            ):
                ev = QMouseEvent(etype, pos, pos, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
                QApplication.sendEvent(tl, ev)
            self.assertGreater(win.extra_short_clips[0]["start"], s2_orig_s + 5.0)

            # 驗證 _build_all_short_jobs 產出 2 支 9:16，且各自使用獨立背景與獨立時間區間
            base_cfg = win._collect_render_style_cfg()
            base_cfg["storyboard_items"] = [{"path": main_bg, "start_sec": 0.0}, {"path": s1_bg, "start_sec": 60.0}]
            jobs = win._build_all_short_jobs(base_cfg, main_bg, td, "DualShorts", is_short_only=True)
            self.assertEqual(len(jobs), 2)
            self.assertEqual(jobs[0]["visual_path"], s1_bg)
            self.assertEqual(jobs[1]["visual_path"], s2_bg)
            self.assertEqual(jobs[1]["style_cfg"]["storyboard_items"], [])
            self.assertNotEqual(jobs[0]["output_path"], jobs[1]["output_path"])
            self.assertAlmostEqual(jobs[1]["start_sec"], win.extra_short_clips[0]["start"], places=1)

            # 驗證 preflight 列出兩支 9:16 且會檢查遺失的 S2 專屬背景
            rep = preflight.run_export_preflight(
                audio_path=aud_p, visual_path=main_bg, audio_duration=180.0,
                subtitles_with_ln=[(25.0, 30.0, "測試句", 1)], unmatched_lines=set(),
                style_cfg=base_cfg, short_visual_path=s1_bg,
                include_main=False, include_short=True, short_range=(20.0, 50.0),
                extra_short_clips=[{"start": 60.0, "end": 90.0, "label": "S2", "visual_path": os.path.join(td, "missing.mp4")}],
            )
            self.assertEqual(len(rep.job_summaries), 2)
            self.assertTrue(any("S2" in i.title for i in rep.issues))

            # 驗證設定匯出／還原 roundtrip 保留多支 9:16 與背景路徑
            saved_cfg = win._collect_settings_dict()
            self.assertEqual(len(saved_cfg["extra_short_clips"]), 1)
            self.assertEqual(saved_cfg["extra_short_clips"][0]["visual_path"], s2_bg)
            win._clear_multi_shorts()
            self.assertEqual(len(win.extra_short_clips), 0)
            win._apply_settings_dict(saved_cfg)
            self.assertEqual(len(win.extra_short_clips), 1)
            self.assertEqual(win.extra_short_clips[0]["visual_path"], s2_bg)
        finally:
            win.close()
            shutil.rmtree(td, ignore_errors=True)

    def test_extend_audio_with_crossfade_trim_fadeout_and_dialog(self):
        """驗證音訊無縫拼接延長（裁切主音訊尾端、等功率交叉淡化、結尾淡出與 AudioExtendDialog UI）。"""
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        from PyQt6.QtWidgets import QApplication
        from core.audio_io import extend_audio_with_crossfade, load_audio_stereo_ffmpeg
        from ui_widgets import AudioExtendDialog

        TestMultiShortsTimelines._qapp = QApplication.instance() or QApplication([])
        td = tempfile.mkdtemp()
        try:
            sr = 22050
            def _write_tone(p, dur_s, freq):
                t = np.linspace(0.0, dur_s, int(sr * dur_s), endpoint=False)
                sig = (np.sin(2.0 * np.pi * freq * t) * 0.6).astype(np.float32)
                pcm = (np.stack([sig, sig], axis=1) * 32767.0).astype("<i2")
                with wave.open(p, "wb") as wf:
                    wf.setnchannels(2)
                    wf.setsampwidth(2)
                    wf.setframerate(sr)
                    wf.writeframes(pcm.tobytes())

            main_wav = os.path.join(td, "main.wav")
            ext_wav = os.path.join(td, "ext.wav")
            out_wav = os.path.join(td, "merged_extended.wav")
            _write_tone(main_wav, 3.0, 440.0)
            _write_tone(ext_wav, 2.5, 660.0)

            res_path, tot_dur = extend_audio_with_crossfade(
                main_wav,
                ext_wav,
                out_wav,
                main_trim_end_sec=2.5,
                ext_start_sec=0.5,
                ext_end_sec=None,
                crossfade_sec=1.0,
                fade_out_sec=0.5,
                ext_gain_db=-3.0,
                sr=48000,
            )
            self.assertEqual(res_path, out_wav)
            self.assertTrue(os.path.isfile(out_wav))
            # 2.5s (main) + 2.0s (ext from 0.5~2.5) - 1.0s (crossfade) = 3.5s
            self.assertAlmostEqual(tot_dur, 3.5, delta=0.05)

            arr, decoded_dur = load_audio_stereo_ffmpeg(out_wav, sr=48000)
            self.assertAlmostEqual(decoded_dur, 3.5, delta=0.05)
            mid_rms = float(np.sqrt(np.mean(arr[48000:96000] ** 2)))
            tail_rms = float(np.sqrt(np.mean(arr[-2400:] ** 2)))
            self.assertGreater(mid_rms, 0.2)
            self.assertLess(tail_rms, mid_rms * 0.15, "結尾淡出應使尾端音量明顯趨近於 0")

            # 驗證直接疊音混合模式 (overlap_mode="overlay")：重疊區保留兩段能量相加
            out_overlay = os.path.join(td, "merged_overlay.wav")
            _, ov_dur = extend_audio_with_crossfade(
                main_wav,
                ext_wav,
                out_overlay,
                main_trim_end_sec=2.5,
                ext_start_sec=0.5,
                crossfade_sec=1.2,
                overlap_mode="overlay",
                fade_out_sec=0.0,
                sr=48000,
            )
            self.assertAlmostEqual(ov_dur, 3.3, delta=0.05)
            arr_ov, _ = load_audio_stereo_ffmpeg(out_overlay, sr=48000)
            solo_rms = float(np.sqrt(np.mean(arr_ov[:24000] ** 2)))
            # 重疊區位於 1.3s ~ 2.5s，取中央 1.6s ~ 2.1s
            ov_rms = float(np.sqrt(np.mean(arr_ov[int(1.6 * 48000) : int(2.1 * 48000)] ** 2)))
            self.assertGreater(ov_rms, solo_rms * 1.15, "直接疊音混合的重疊區應高於單軌音量")

            # 驗證 AudioExtendDialog UI 參數解析與預估長度
            dlg = AudioExtendDialog(main_wav, 3.0, td, song_title="SunoTest")
            try:
                dlg._on_ext_selected(ext_wav)
                dlg.ent_main_end.setText("00:02.5")
                dlg.ent_ext_start.setText("00:00.5")
                dlg.sp_crossfade.setValue(1.0)
                dlg.sp_fadeout.setValue(0.5)
                dlg.cb_overlap_mode.setCurrentIndex(1)
                pr = dlg._collect_params()
                self.assertAlmostEqual(pr["main_trim_end_sec"], 2.5, places=2)
                self.assertAlmostEqual(pr["ext_start_sec"], 0.5, places=2)
                self.assertEqual(pr["overlap_mode"], "overlay")
                self.assertIn("預估總長", dlg.lbl_estimate.text())
            finally:
                dlg.close()
        finally:
            shutil.rmtree(td, ignore_errors=True)


class TestJuryAuditCriticalAndHighFixes(unittest.TestCase):
    """陪審團審查 2 項 Critical + 15 項 High 修復回歸測試。"""

    _REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    def test_c1_audio_extend_uses_audio_preview_player(self):
        import ast
        with open(os.path.join(self._REPO_ROOT, "studio_app.py"), "r", encoding="utf-8") as f:
            tree = ast.parse(f.read())
        bad_calls = [
            node.lineno for node in ast.walk(tree)
            if isinstance(node, ast.Name) and node.id == "AudioPlayer"
        ]
        self.assertEqual(bad_calls, [], f"studio_app.py 不應出現未定義的 AudioPlayer：{bad_calls}")

    def test_c2_batch_dialog_recovers_from_worker_exception(self):
        import time
        from PyQt6.QtWidgets import QApplication
        from core.projects import BatchRenderQueue
        from ui_widgets import BatchQueueDialog

        app = QApplication.instance() or QApplication([])
        q = BatchRenderQueue()
        q.jobs.append({"title": "BoomSong", "status": "queued", "output_path": "boom_rendered.mp4", "short_jobs": []})

        def _exploding_run_all(*args, **kwargs):
            raise RuntimeError("boom_in_batch")

        q.run_all = _exploding_run_all
        dlg = BatchQueueDialog(q, render_fn=lambda job, **kw: None)
        try:
            dlg._start_batch()
            deadline = time.time() + 3.0
            while dlg._running and time.time() < deadline:
                app.processEvents()
                time.sleep(0.02)
            self.assertFalse(dlg._running, "背景執行緒例外後必須自動解除 _running，不可鎖死視窗")
            self.assertIn("boom_in_batch", dlg.lbl_status.text())
        finally:
            dlg.close()

    def test_h1_async_preview_video_reader_thread_safety(self):
        import threading
        import time
        from unittest import mock
        from studio.preview_mixin import _AsyncPreviewVideoReader, PreviewMixin

        open_count = 0
        active_calls = 0
        overlap_detected = False
        state_lock = threading.Lock()

        class _DummyClip:
            duration = 5.0
            closed = False

            def get_frame(self, t):
                nonlocal active_calls, overlap_detected
                with state_lock:
                    active_calls += 1
                    if active_calls > 1:
                        overlap_detected = True
                time.sleep(0.01)
                with state_lock:
                    active_calls -= 1
                if self.closed:
                    raise RuntimeError("use-after-close")
                return np.zeros((32, 32, 3), dtype=np.uint8)

            def close(self):
                self.closed = True

        def _fake_open(path, tw, th, alpha=False):
            nonlocal open_count
            open_count += 1
            time.sleep(0.02)
            return _DummyClip()

        with mock.patch.object(PreviewMixin, "_open_fast_preview_clip", side_effect=_fake_open):
            reader = _AsyncPreviewVideoReader("dummy.mp4", 160, 90, async_open=True, initial_t=0.0)
            img, _ = reader.get_frame_at_bg_time(0.5, 160, 90, is_playing=False)
            self.assertIsNotNone(img)
            reader.close()
        self.assertEqual(open_count, 1, "不應因競態重複開啟兩份 VideoFileClip")
        self.assertFalse(overlap_detected, "不應有多執行緒同時進入 clip.get_frame")

    def test_h2_batch_project_settings_serialized_keys(self):
        from studio.render_mixin import RenderMixin

        mixin = RenderMixin()
        proj_cfg = {
            "short_enable_cta": True,
            "watermark_offset_x_val": 42,
            "watermark_offset_y_val": -18,
            "intro_card_offset_x_val": 15,
            "intro_card_offset_y_val": -25,
            "cd_offset_x": "-30 (偏左)",
            "short_cta_offset_x_val": 11,
            "short_cta_sub_offset_y_val": -9,
        }
        out = mixin._style_cfg_from_project_settings(proj_cfg, {"enable_short_cta": False})
        self.assertTrue(out["enable_short_cta"])
        self.assertEqual(out["watermark_offset_x"], 42)
        self.assertEqual(out["watermark_offset_y"], -18)
        self.assertEqual(out["intro_card_offset_x"], 15)
        self.assertEqual(out["intro_card_offset_y"], -25)
        self.assertEqual(out["cd_offset_x"], -30)
        self.assertEqual(out["short_cta_offset_x"], 11)
        self.assertEqual(out["short_cta_sub_offset_y"], -9)

    def test_h3_h4_multi_fast_burn_title_and_active_short_preview(self):
        with open(os.path.join(self._REPO_ROOT, "studio", "render_mixin.py"), "r", encoding="utf-8") as f:
            rm_src = f.read()
        self.assertGreaterEqual(rm_src.count('"多重極速直壓完成"'), 3)

        with open(os.path.join(self._REPO_ROOT, "studio", "preview_mixin.py"), "r", encoding="utf-8") as f:
            pm_src = f.read()
        self.assertGreaterEqual(pm_src.count("_get_active_short_time_range"), 4)

    def test_h5_extend_audio_overlay_does_not_attenuate_whole_song(self):
        import wave
        from core.audio_io import extend_audio_with_crossfade, load_audio_stereo_ffmpeg

        td = tempfile.mkdtemp(prefix="dreamer_h5_")
        try:
            sr = 48000
            t = np.linspace(0.0, 2.0, 2 * sr, endpoint=False, dtype=np.float32)
            # 主音訊與延長音訊皆為 0.7 振幅正弦波；重疊疊加會達 1.4 > 0.99，但非重疊區應維持原本 0.7 不被全域衰減
            tone = (0.7 * np.sin(2.0 * np.pi * 440.0 * t)).astype(np.float32)
            stereo = np.stack([tone, tone], axis=1)
            pcm = (stereo * 32767.0).astype("<i2").tobytes()
            main_wav = os.path.join(td, "main.wav")
            ext_wav = os.path.join(td, "ext.wav")
            for p in (main_wav, ext_wav):
                with wave.open(p, "wb") as wf:
                    wf.setnchannels(2)
                    wf.setsampwidth(2)
                    wf.setframerate(sr)
                    wf.writeframes(pcm)
            out_wav = os.path.join(td, "out.wav")
            extend_audio_with_crossfade(
                main_wav, ext_wav, out_wav,
                crossfade_sec=0.8, overlap_mode="overlay", fade_out_sec=0.0, sr=sr,
            )
            arr, _ = load_audio_stereo_ffmpeg(out_wav, sr=sr)
            non_overlap_peak = float(np.max(np.abs(arr[: int(0.5 * sr)])))
            self.assertAlmostEqual(non_overlap_peak, 0.7, delta=0.03, msg="非重疊區不應因重疊區峰值被全域壓低音量")
        finally:
            shutil.rmtree(td, ignore_errors=True)

    def test_h8_concat_intro_outro_checks_video_and_preserves_on_replace_lock(self):
        from unittest import mock
        from core.render_engine import concat_intro_outro_videos

        td = tempfile.mkdtemp(prefix="dreamer_h8_")
        try:
            main_mp4 = os.path.join(td, "main.mp4")
            intro_bad = os.path.join(td, "intro_audio_only.mp3")
            for p in (main_mp4, intro_bad):
                with open(p, "wb") as f:
                    f.write(b"fake")

            with mock.patch("core.render_engine.probe_media_info", side_effect=[
                {"has_video": False, "has_audio": True, "duration": 2.0},
                {"has_video": True, "has_audio": True, "duration": 5.0},
            ]):
                with self.assertRaises(RuntimeError) as ctx:
                    concat_intro_outro_videos(
                        main_mp4, main_mp4, 640, 360, 30, intro_path=intro_bad
                    )
                self.assertIn("缺少有效視訊軌", str(ctx.exception))

            # 驗證 os.replace 遇鎖檔時不刪除已算好的拼接檔，改存新檔名回傳
            real_replace = os.replace

            def _fake_run(cmd, **kw):
                with open(cmd[-1], "wb") as f:
                    f.write(b"rendered-concat-bytes")
                return mock.Mock(returncode=0, stderr="")

            def _locked_replace(src, dst):
                if os.path.normcase(os.path.abspath(dst)) == os.path.normcase(os.path.abspath(main_mp4)):
                    raise PermissionError("locked by player")
                return real_replace(src, dst)

            with mock.patch("core.render_engine.probe_media_info", return_value={"has_video": True, "has_audio": True, "duration": 2.0}), \
                 mock.patch("core.render_engine.subprocess.run", side_effect=_fake_run), \
                 mock.patch("core.render_engine.time.sleep", return_value=None), \
                 mock.patch("core.render_engine.os.replace", side_effect=_locked_replace):
                res_path = concat_intro_outro_videos(
                    main_mp4, main_mp4, 640, 360, 30, intro_path=intro_bad, use_gpu=False
                )
                self.assertNotEqual(res_path, main_mp4)
                self.assertTrue(os.path.isfile(res_path), "鎖檔時必須保留拼接成品而非刪除")
        finally:
            shutil.rmtree(td, ignore_errors=True)

    def test_h9_cli_release_gpu_vram_evicts_aligner_cache(self):
        from unittest import mock
        import cli
        import lyrics_aligner

        with mock.patch.object(lyrics_aligner, "_evict_cuda_models") as m_evict:
            cli._release_gpu_vram()
            m_evict.assert_called_once()

    def test_h10_h11_local_translator_srt_preservation_and_non_json_transport_error(self):
        import json
        from unittest import mock
        from core.local_translator import (
            TranslatorTransportError,
            _call_chat_completion,
            translate_lyrics_text,
        )

        # H10: SRT 序號、時間碼與 LRC meta 應原樣保留，只翻台詞本體
        srt_input = (
            "[ti:Demo]\n"
            "1\n"
            "00:00:01,000 --> 00:00:03,500\n"
            "Hello world\n"
            "\n"
            "2\n"
            "00:00:04,000 --> 00:00:06,000\n"
            "Good night\n"
        )
        seen_inputs = []

        def _fake_chat(*, base_url, model, system_prompt, user_prompt, api_key=""):
            seen_inputs.append(user_prompt)
            return json.dumps([{"id": 1, "text": "你好世界"}, {"id": 2, "text": "晚安"}], ensure_ascii=False)

        out, cnt = translate_lyrics_text(srt_input, model="qwen2.5:7b", bilingual=True, chat_fn=_fake_chat)
        self.assertEqual(cnt, 2)
        self.assertIn("00:00:01,000 --> 00:00:03,500\nHello world || 你好世界", out)
        self.assertIn("00:00:04,000 --> 00:00:06,000\nGood night || 晚安", out)
        self.assertNotIn("00:00:01,000", seen_inputs[0])

        # H11: HTTP 200 回傳 HTML 或空 choices 應拋 TranslatorTransportError，避免拆批風暴
        class _FakeResp:
            def __init__(self, body: bytes):
                self._body = body

            def read(self):
                return self._body

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        with mock.patch("urllib.request.urlopen", return_value=_FakeResp(b"<html>502 Bad Gateway</html>")):
            with self.assertRaises(TranslatorTransportError):
                _call_chat_completion("http://localhost:11434/v1", "m", "sys", "hi")

        with mock.patch("urllib.request.urlopen", return_value=_FakeResp(b'{"choices": []}')):
            with self.assertRaises(TranslatorTransportError):
                _call_chat_completion("http://localhost:11434/v1", "m", "sys", "hi")

    def test_h12_h13_aligner_oom_guard_and_cwd_ass_filter(self):
        import lyrics_aligner

        with open(os.path.join(self._REPO_ROOT, "lyrics_aligner.py"), "r", encoding="utf-8") as f:
            la_src = f.read()
        self.assertIn("cwd=tmp_dir", la_src)
        self.assertIn("ass='{tmp_ass_name}'", la_src)
        self.assertGreaterEqual(la_src.count("if not _is_vram_oom_error(exc):"), 4)
        self.assertTrue(lyrics_aligner._is_vram_oom_error(RuntimeError("CUDA out of memory")))

    def test_h14_h15_project_library_path_traversal_and_spec_binaries(self):
        from core.projects import ProjectLibrary

        td = tempfile.mkdtemp(prefix="dreamer_h14_")
        try:
            lib = ProjectLibrary(root_dir=td)
            for bad_id in ("../escape", "..\\escape", "sub/evil", "sub\\evil", "C:evil", ".."):
                with self.assertRaises(ValueError):
                    lib.save_project("Test", {}, {}, project_id=bad_id)
                with self.assertRaises(ValueError):
                    lib.load_project(bad_id)
                with self.assertRaises(ValueError):
                    lib.delete_project(bad_id)
            with self.assertRaises(ValueError):
                lib.load_project("")
            with self.assertRaises(ValueError):
                lib.delete_project("")
            meta = lib.save_project("SafeSong", {"song_title": "Safe"}, {}, project_id="safe_song_1")
            self.assertEqual(meta["id"], "safe_song_1")
            self.assertIsNotNone(lib.load_project("safe_song_1"))
            self.assertTrue(lib.delete_project("safe_song_1"))
        finally:
            shutil.rmtree(td, ignore_errors=True)

        with open(os.path.join(self._REPO_ROOT, "dreamer_studio.spec"), "r", encoding="utf-8") as f:
            spec_txt = f.read()
        self.assertIn('"_sounddevice_data"', spec_txt)
        self.assertIn('"ctranslate2"', spec_txt)
        self.assertIn("4.0 Beta", spec_txt)
        self.assertIn("assets/fonts", spec_txt)
        self.assertIn("remotion_renderer", spec_txt)
        self.assertIn("node_modules", spec_txt)
        from core.updater import APP_VERSION, is_newer_version
        self.assertTrue(is_newer_version(APP_VERSION, "4.0.0-alpha.6"))
        self.assertTrue(is_newer_version("4.0.0", APP_VERSION))


class TestCompilationEngine(unittest.TestCase):
    """長合輯模式：歌單章節計算、同名 .srt 偏移合併、規格健檢與三種 FFmpeg 合成模式端到端驗證。"""

    def test_title_cleanup_chapters_and_compat_check(self):
        from core.compilation import (
            build_compilation_chapters,
            can_stream_copy,
            clean_track_title_from_filename,
            format_chapter_timestamp,
            format_compilation_chapters_text,
        )

        self.assertEqual(clean_track_title_from_filename("C:/out/夜曲_MV.mp4"), "夜曲")
        self.assertEqual(clean_track_title_from_filename("晴天_fastsub_1080p.mp4"), "晴天")
        self.assertEqual(format_chapter_timestamp(0.0, False), "00:00")
        self.assertEqual(format_chapter_timestamp(222.0, False), "03:42")
        self.assertEqual(format_chapter_timestamp(3725.0, True), "1:02:05")

        clips = [
            {"path": "a.mp4", "title": "第一首", "duration": 200.0, "width": 1920, "height": 1080, "fps": 30.0, "vcodec": "h264", "acodec": "aac", "has_video": True, "has_audio": True},
            {"path": "b.mp4", "title": "第二首", "duration": 180.0, "width": 1920, "height": 1080, "fps": 30.0, "vcodec": "h264", "acodec": "aac", "has_video": True, "has_audio": True},
        ]
        ok, _ = can_stream_copy(clips)
        self.assertTrue(ok)

        ch_copy, total_copy = build_compilation_chapters(clips, "stream_copy", 0.0)
        self.assertEqual(ch_copy, [(0.0, "第一首"), (200.0, "第二首")])
        self.assertAlmostEqual(total_copy, 380.0, places=2)

        ch_xf, total_xf = build_compilation_chapters(clips, "crossfade", 2.0)
        self.assertEqual(ch_xf, [(0.0, "第一首"), (198.0, "第二首")])
        self.assertAlmostEqual(total_xf, 378.0, places=2)

        txt = format_compilation_chapters_text(clips, compilation_title="深夜精選", transition_mode="stream_copy")
        self.assertIn("00:00 01. 第一首", txt)
        self.assertIn("03:20 02. 第二首", txt)

        # 循環播放 (loop_count=2 / 3)：第一輪展開各曲目，後續輪次合併標註 Loop (Repeat)
        ch_loop2, total_loop2 = build_compilation_chapters(clips, "stream_copy", 0.0, loop_count=2)
        self.assertEqual(ch_loop2, [(0.0, "第一首"), (200.0, "第二首"), (380.0, "Loop (Repeat)")])
        self.assertAlmostEqual(total_loop2, 760.0, places=2)

        txt_loop2 = format_compilation_chapters_text(
            clips, compilation_title="深夜精選", transition_mode="stream_copy", loop_count=2
        )
        self.assertIn("共 2 首 × 2 輪循環", txt_loop2)
        self.assertIn("00:00 01. 第一首", txt_loop2)
        self.assertIn("03:20 02. 第二首", txt_loop2)
        self.assertIn("06:20 Loop (Repeat)", txt_loop2)
        self.assertNotIn("03. Loop (Repeat)", txt_loop2)

        ch_loop3, total_loop3 = build_compilation_chapters(clips, "stream_copy", 0.0, loop_count=3)
        self.assertEqual(
            ch_loop3,
            [(0.0, "第一首"), (200.0, "第二首"), (380.0, "Loop (Repeat)"), (760.0, "Loop (Repeat) 2")],
        )
        self.assertAlmostEqual(total_loop3, 1140.0, places=2)

        ch_xf_loop2, total_xf_loop2 = build_compilation_chapters(clips, "crossfade", 2.0, loop_count=2)
        self.assertEqual(ch_xf_loop2, [(0.0, "第一首"), (198.0, "第二首"), (376.0, "Loop (Repeat)")])
        self.assertAlmostEqual(total_xf_loop2, 754.0, places=2)

        # 不同解析度不可直拼
        clips_mismatch = [clips[0], dict(clips[1], width=1080, height=1920)]
        ok_m, reason = can_stream_copy(clips_mismatch)
        self.assertFalse(ok_m)
        self.assertIn("解析度", reason)

    def test_render_compilation_e2e_stream_copy_fade_crossfade_and_srt_merge(self):
        import subprocess
        from imageio_ffmpeg import get_ffmpeg_exe
        from core.compilation import probe_compilation_clip, render_compilation_video

        td = tempfile.mkdtemp(prefix="dreamer_comp_test_")
        try:
            ffmpeg = get_ffmpeg_exe()
            mv1 = os.path.join(td, "SongAlpha_MV.mp4")
            mv2 = os.path.join(td, "SongBeta_MV.mp4")
            for dst, color, freq in ((mv1, "0x1E3A8A", 440), (mv2, "0x065F46", 554)):
                subprocess.run(
                    [
                        ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                        "-f", "lavfi", "-i", f"color=c={color}:s=320x180:r=24:d=2.0",
                        "-f", "lavfi", "-i", f"sine=frequency={freq}:sample_rate=48000:duration=2.0",
                        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                        "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2",
                        "-shortest", dst,
                    ],
                    check=True,
                )
            with open(os.path.join(td, "SongAlpha_MV.srt"), "w", encoding="utf-8") as f:
                f.write("1\n00:00:00,200 --> 00:00:01,500\n第一首歌詞\n")
            with open(os.path.join(td, "SongBeta_MV.srt"), "w", encoding="utf-8") as f:
                f.write("1\n00:00:00,300 --> 00:00:01,400\n第二首歌詞\n")

            c1 = probe_compilation_clip(mv1)
            c2 = probe_compilation_clip(mv2)
            self.assertEqual(c1["title"], "SongAlpha")
            self.assertTrue(c1["srt_path"].endswith("SongAlpha_MV.srt"))

            # 1. 極速無損直拼 + 章節 .txt（預設不產出 .srt）
            out_copy = os.path.join(td, "comp_copy.mp4")
            r1 = render_compilation_video(
                [c1, c2], out_copy, compilation_title="雙曲合輯",
                transition_mode="stream_copy", use_gpu=False,
            )
            self.assertTrue(os.path.isfile(r1["output_path"]))
            self.assertTrue(os.path.isfile(r1["chapters_path"]))
            self.assertIsNone(r1["srt_path"])
            p1 = probe_compilation_clip(out_copy)
            self.assertTrue(p1["has_video"] and p1["has_audio"])
            self.assertGreaterEqual(p1["duration"], 3.5)

            # 1b. 極速無損直拼 + 2 輪循環 (Loop (Repeat)) + 驗證明確開啟 merge_subtitles_srt 仍相容
            out_loop = os.path.join(td, "comp_loop.mp4")
            r1b = render_compilation_video(
                [c1, c2], out_loop, compilation_title="雙曲循環合輯",
                transition_mode="stream_copy", loop_count=2,
                merge_subtitles_srt=True, use_gpu=False,
            )
            self.assertTrue(os.path.isfile(r1b["output_path"]))
            self.assertTrue(os.path.isfile(r1b["chapters_path"]))
            self.assertTrue(os.path.isfile(r1b["srt_path"]))
            self.assertEqual(r1b["loop_count"], 2)
            p1b = probe_compilation_clip(out_loop)
            self.assertGreaterEqual(p1b["duration"], 7.2)
            with open(r1b["chapters_path"], "r", encoding="utf-8") as f:
                loop_ch_txt = f.read()
            self.assertIn("Loop (Repeat)", loop_ch_txt)
            with open(r1b["srt_path"], "r", encoding="utf-8") as f:
                merged_srt = f.read()
            self.assertIn("第一首歌詞", merged_srt)
            self.assertIn("第二首歌詞", merged_srt)
            self.assertIn("00:00:02,", merged_srt)

            # 2. 平滑淡黑過場
            out_fade = os.path.join(td, "comp_fade.mp4")
            r2 = render_compilation_video(
                [c1, c2], out_fade, compilation_title="淡黑合輯",
                transition_mode="fade_black", transition_sec=0.6, use_gpu=False,
            )
            self.assertTrue(os.path.isfile(r2["output_path"]))
            self.assertGreaterEqual(probe_compilation_clip(out_fade)["duration"], 3.5)

            # 3. 視音訊交叉淡化
            out_xf = os.path.join(td, "comp_xfade.mp4")
            r3 = render_compilation_video(
                [c1, c2], out_xf, compilation_title="交叉淡化合輯",
                transition_mode="crossfade", transition_sec=0.5, use_gpu=False,
            )
            self.assertTrue(os.path.isfile(r3["output_path"]))
            p3 = probe_compilation_clip(out_xf)
            self.assertGreaterEqual(p3["duration"], 3.0)
            self.assertLessEqual(p3["duration"], 3.9)
        finally:
            shutil.rmtree(td, ignore_errors=True)


class TestAutomatedProductionPipeline(unittest.TestCase):
    """驗證方案 B：純本機無頭自動化產線（GUI 模板相容、自動配色、掃漏詞/無詞聽寫、品管攔截 .dsp.json 分流、斷點續跑帳本、合輯組裝與待審 YouTube 文案包）。"""

    @staticmethod
    def _write_test_wav(path: str, duration_sec: float = 1.6, freq: float = 330.0, sr: int = 22050) -> str:
        n = max(1, int(round(duration_sec * sr)))
        t_arr = np.linspace(0.0, duration_sec, n, endpoint=False)
        pcm = (np.sin(2.0 * np.pi * freq * t_arr) * 14000.0).astype(np.int16)
        with wave.open(path, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sr)
            wf.writeframes(pcm.tobytes())
        return path

    def test_preset_normalization_and_auto_theme_matching(self):
        from core.automation_pipeline import (
            apply_auto_theme_to_style_cfg,
            short_style_cfg_from_preset_dict,
            style_cfg_from_preset_dict,
        )
        import cli as dreamer_cli

        base = dreamer_cli.build_default_style_cfg()
        gui_preset = {
            "schema_version": 2,
            "wave_color": "烈陽璀璨金",
            "wave_style": "底部頻譜柱形圖",
            "font_size": "60 px",
            "custom_font_path": "C:/Fonts/NotoSansTC.otf",
            "cd_size_label": "大唱片 (260px)",
            "cd_offset_x": "+120 px",
            "cd_offset_y": "-30 px",
            "watermark_offset_x_val": -45,
            "watermark_offset_y_val": 25,
            "output_fps": "60fps (超順)",
            "enable_loudnorm": True,
            "short_font_size": "44 px",
            "short_enable_cta": True,
            "short_watermark_offset_x_val": 18,
            "short_watermark_offset_y_val": -22,
            "gemini_api_key": "SHOULD_NEVER_LEAK",
        }
        # 同時相容直接存的 preset.json 與包在 {"settings": ...} 內的 .dsp.json
        cfg = style_cfg_from_preset_dict({"settings": gui_preset}, base)
        self.assertNotIn("gemini_api_key", cfg)
        self.assertEqual(cfg["wave_color"], "solar_gold")
        self.assertEqual(cfg["wave_style"], "bottom_spectrum")
        self.assertEqual(cfg["font_size"], 60)
        self.assertEqual(cfg["custom_font"], "C:/Fonts/NotoSansTC.otf")
        self.assertEqual(cfg["cd_diameter"], 260)
        self.assertEqual(cfg["cd_offset_x"], 120)
        self.assertEqual(cfg["cd_offset_y"], -30)
        self.assertEqual(cfg["watermark_offset_x"], -45)
        self.assertEqual(cfg["watermark_offset_y"], 25)
        self.assertEqual(cfg["fps"], 60)
        self.assertTrue(cfg["enable_loudnorm"])

        sh_cfg = short_style_cfg_from_preset_dict(cfg, {"settings": gui_preset})
        self.assertEqual(sh_cfg["aspect_ratio"], "9:16")
        self.assertEqual(sh_cfg["font_size"], 44)
        self.assertTrue(sh_cfg["enable_short_cta"])
        self.assertEqual(sh_cfg["watermark_offset_x"], 18)
        self.assertEqual(sh_cfg["watermark_offset_y"], -22)

        with tempfile.TemporaryDirectory() as td:
            warm_img = os.path.join(td, "warm.png")
            Image.new("RGB", (320, 180), (245, 125, 20)).save(warm_img)
            auto_cfg, info = apply_auto_theme_to_style_cfg(base, warm_img)
            self.assertIn("theme_key", info)
            self.assertEqual(auto_cfg["wave_color"], info["theme_key"])
            self.assertNotEqual(auto_cfg["wave_color"], "cyber_blue_pink")

    def test_align_detect_missing_and_empty_lyrics_full_transcription(self):
        import cli as dreamer_cli
        import lyrics_aligner

        with tempfile.TemporaryDirectory() as td:
            wav_p = self._write_test_wav(os.path.join(td, "NoLyricsSong.wav"), duration_sec=1.5)
            bg_p = os.path.join(td, "bg.png")
            Image.new("RGB", (640, 360), (20, 35, 65)).save(bg_p)
            out_mp4 = os.path.join(td, "out", "NoLyricsSong_MV.mp4")

            called_kwargs = {}

            def _fake_align(**kwargs):
                called_kwargs.update(kwargs)
                return {
                    "lines": [
                        {
                            "start": 0.15,
                            "end": 1.25,
                            "text": "自動聽寫出的第一句歌詞",
                            "words": [{"word": "自動", "start": 0.15, "end": 0.6}],
                            "unmatched": False,
                            "supplemented": True,
                        }
                    ],
                    "unmatched_indices": [],
                    "supplemented_indices": [1],
                }

            with unittest.mock.patch.object(lyrics_aligner, "align_lyrics", side_effect=_fake_align):
                res = dreamer_cli.render_single_song_pipeline(
                    audio_path=wav_p,
                    visual_path=bg_p,
                    output_mp4=out_mp4,
                    lyrics_path=None,
                    align=True,
                    detect_missing=True,
                    make_srt=True,
                    make_yt_kit=True,
                    style_cfg=dreamer_cli.build_default_style_cfg(fps=12, quality_mode="fast"),
                    enable_parallel=False,
                    quiet=True,
                )

            self.assertTrue(called_kwargs.get("detect_missing"), "無歌詞檔時應強制啟用 detect_missing 全曲聽寫")
            self.assertEqual(res["status"], "ok")
            self.assertTrue(os.path.isfile(res["main_mp4"]))
            self.assertTrue(os.path.isfile(res["srt"]))
            self.assertTrue(os.path.isfile(res["aligned_lrc"]))
            with open(res["srt"], "r", encoding="utf-8") as f:
                self.assertIn("自動聽寫出的第一句歌詞", f.read())

    def test_auto_qc_intercepts_bad_alignment_and_exports_gui_compatible_dsp_project(self):
        import cli as dreamer_cli
        import lyrics_aligner
        from core.config import load_json_safe

        with tempfile.TemporaryDirectory() as td:
            wav_p = self._write_test_wav(os.path.join(td, "MessyVocal.wav"), duration_sec=3.0)
            bg_p = os.path.join(td, "bg.png")
            Image.new("RGB", (640, 360), (30, 30, 50)).save(bg_p)
            lrc_p = os.path.join(td, "MessyVocal.txt")
            with open(lrc_p, "w", encoding="utf-8") as f:
                f.write("第一句正常\n第二句沒對上\n第三句也沒對上\n第四句還是沒對上\n")
            out_mp4 = os.path.join(td, "out", "MessyVocal_MV.mp4")

            def _fake_bad_align(**_kwargs):
                return {
                    "lines": [
                        {"start": 0.1, "end": 0.6, "text": "第一句正常", "words": [], "unmatched": False, "supplemented": False},
                        {"start": 0.7, "end": 0.9, "text": "第二句沒對上", "words": [], "unmatched": True, "supplemented": False},
                        {"start": 1.0, "end": 1.2, "text": "第三句也沒對上", "words": [], "unmatched": True, "supplemented": False},
                        {"start": 1.3, "end": 1.5, "text": "第四句還是沒對上", "words": [], "unmatched": True, "supplemented": False},
                    ],
                    "unmatched_indices": [2, 3, 4],
                    "supplemented_indices": [],
                }

            with (
                unittest.mock.patch.object(lyrics_aligner, "align_lyrics", side_effect=_fake_bad_align),
                unittest.mock.patch.object(dreamer_cli, "render_mv_video") as mock_render,
            ):
                res = dreamer_cli.render_single_song_pipeline(
                    audio_path=wav_p,
                    visual_path=bg_p,
                    output_mp4=out_mp4,
                    lyrics_path=lrc_p,
                    align=True,
                    enable_qc=True,
                    max_unmatched=2,
                    review_dir=os.path.join(td, "out", "needs_review"),
                    quiet=True,
                )

            mock_render.assert_not_called()
            self.assertEqual(res["status"], "needs_review")
            self.assertIsNone(res["main_mp4"])
            self.assertTrue(os.path.isfile(res["review_dsp_path"]))
            self.assertTrue(os.path.isfile(res["qc_report_path"]))

            dsp_doc = load_json_safe(res["review_dsp_path"])
            self.assertEqual(dsp_doc["schema_version"], 1)
            self.assertNotIn("gemini_api_key", dsp_doc.get("settings", {}))
            sess = dsp_doc["session"]
            self.assertEqual(sess["song_title"], "MessyVocal")
            self.assertEqual(sess["unmatched_lines"], [2, 3, 4])
            self.assertEqual(len(sess["aligned_lines_cache"]), 4)
            self.assertIn("第二句沒對上", sess["lyrics_text"])

    def test_single_song_writes_local_review_youtube_kit_without_network(self):
        import cli as dreamer_cli

        with tempfile.TemporaryDirectory() as td:
            wav_p = self._write_test_wav(os.path.join(td, "Starlight.wav"), duration_sec=1.5)
            bg_p = os.path.join(td, "Starlight.png")
            Image.new("RGB", (640, 360), (25, 45, 85)).save(bg_p)
            lrc_p = os.path.join(td, "Starlight.lrc")
            with open(lrc_p, "w", encoding="utf-8") as f:
                f.write("[00:00.10] 夜空最亮的星辰\n[00:00.80] 照亮遠方的歸途\n")
            out_mp4 = os.path.join(td, "out", "Starlight_MV.mp4")

            res = dreamer_cli.render_single_song_pipeline(
                audio_path=wav_p,
                visual_path=bg_p,
                output_mp4=out_mp4,
                lyrics_path=lrc_p,
                make_srt=True,
                make_thumb=True,
                make_yt_kit=True,
                style_cfg=dreamer_cli.build_default_style_cfg(fps=12, quality_mode="fast"),
                enable_parallel=False,
                quiet=True,
            )

            self.assertEqual(res["status"], "ok")
            self.assertTrue(os.path.isfile(res["youtube_kit_txt"]))
            self.assertTrue(os.path.isfile(res["youtube_kit_json"]))
            with open(res["youtube_kit_txt"], "r", encoding="utf-8") as f:
                kit_txt = f.read()
            self.assertIn("Starlight", kit_txt)
            self.assertIn("00:00", kit_txt)
            self.assertIn("夜空最亮的星辰", kit_txt)
            self.assertNotIn("[00:00.10]", kit_txt)

    def test_batch_idempotent_manifest_skips_completed_and_reruns_on_change(self):
        import json
        import cli as dreamer_cli

        with tempfile.TemporaryDirectory() as td:
            in_dir = os.path.join(td, "inbox")
            out_dir = os.path.join(td, "out")
            os.makedirs(in_dir, exist_ok=True)

            # SongA：正常通過 QC 並渲染
            self._write_test_wav(os.path.join(in_dir, "01_SongA.wav"), duration_sec=1.4)
            Image.new("RGB", (640, 360), (30, 50, 90)).save(os.path.join(in_dir, "01_SongA.png"))
            with open(os.path.join(in_dir, "01_SongA.lrc"), "w", encoding="utf-8") as f:
                f.write("[00:00.10] 第一首歌順利過關\n")

            # SongB：時間戳超出音訊總長許多 -> 觸發 QC 攔截進入 needs_review/
            self._write_test_wav(os.path.join(in_dir, "02_SongB.wav"), duration_sec=1.4)
            Image.new("RGB", (640, 360), (60, 30, 50)).save(os.path.join(in_dir, "02_SongB.png"))
            song_b_lrc = os.path.join(in_dir, "02_SongB.lrc")
            with open(song_b_lrc, "w", encoding="utf-8") as f:
                f.write("[02:30.00] 這句嚴重超出音訊長度\n")

            rc1 = dreamer_cli.main([
                "batch",
                "--input-dir", in_dir,
                "--output-dir", out_dir,
                "--fast",
                "--fps", "12",
                "--no-parallel",
                "--srt",
                "--yt-kit",
                "--json",
            ])
            # 有 1 首進入 needs_review，回傳非 0 或於 manifest 標註 needs_review
            manifest_p = os.path.join(out_dir, "batch_manifest.json")
            self.assertTrue(os.path.isfile(manifest_p))
            with open(manifest_p, "r", encoding="utf-8") as f:
                m1 = json.load(f)
            self.assertEqual(m1["items"]["01_SongA"]["status"], "ok")
            self.assertEqual(m1["items"]["02_SongB"]["status"], "needs_review")
            self.assertNotEqual(rc1, 0)

            song_a_mp4 = os.path.join(out_dir, "01_SongA_MV.mp4")
            self.assertTrue(os.path.isfile(song_a_mp4))
            self.assertFalse(os.path.isfile(os.path.join(out_dir, "02_SongB_MV.mp4")))
            self.assertTrue(os.path.isdir(os.path.join(out_dir, "needs_review")))

            # 修正 SongB 的歌詞時間戳後重跑 batch -> SongA 應秒跳過不重算，SongB 自動補算過關！
            mtime_a_before = os.path.getmtime(song_a_mp4)
            with open(song_b_lrc, "w", encoding="utf-8") as f:
                f.write("[00:00.15] 修正後的第二首歌順利過關\n")

            rc2 = dreamer_cli.main([
                "batch",
                "--input-dir", in_dir,
                "--output-dir", out_dir,
                "--fast",
                "--fps", "12",
                "--no-parallel",
                "--srt",
                "--yt-kit",
                "--json",
            ])
            self.assertEqual(rc2, 0)
            self.assertEqual(os.path.getmtime(song_a_mp4), mtime_a_before, "已完成的 SongA 應由帳本快取跳過不重算")
            self.assertTrue(os.path.isfile(os.path.join(out_dir, "02_SongB_MV.mp4")))

    def test_cli_compile_and_batch_auto_compile_excludes_shorts_and_writes_kit(self):
        import cli as dreamer_cli
        from core.compilation import probe_compilation_clip

        with tempfile.TemporaryDirectory() as td:
            in_dir = os.path.join(td, "album_in")
            out_dir = os.path.join(td, "album_out")
            os.makedirs(in_dir, exist_ok=True)

            for idx, name in enumerate(("01_Dawn", "02_Midnight"), start=1):
                self._write_test_wav(os.path.join(in_dir, f"{name}.wav"), duration_sec=1.5, freq=300.0 + idx * 60)
                Image.new("RGB", (640, 360), (20 * idx, 40, 80)).save(os.path.join(in_dir, f"{name}.png"))
                with open(os.path.join(in_dir, f"{name}.lrc"), "w", encoding="utf-8") as f:
                    f.write(f"[00:00.10] 第{idx}首合輯測試歌詞\n")

            rc = dreamer_cli.main([
                "batch",
                "--input-dir", in_dir,
                "--output-dir", out_dir,
                "--fast",
                "--fps", "12",
                "--no-parallel",
                "--short",
                "--srt",
                "--thumb",
                "--yt-kit",
                "--auto-compile",
                "--compile-title", "深夜精選合輯",
                "--json",
            ])
            self.assertEqual(rc, 0)

            comp_mp4 = os.path.join(out_dir, "深夜精選合輯.mp4")
            comp_srt = os.path.join(out_dir, "深夜精選合輯.srt")
            comp_ch = os.path.join(out_dir, "深夜精選合輯_chapters.txt")
            comp_thumb = os.path.join(out_dir, "深夜精選合輯_thumb.jpg")
            comp_kit_txt = os.path.join(out_dir, "深夜精選合輯_youtube_kit.txt")
            comp_kit_json = os.path.join(out_dir, "深夜精選合輯_youtube_kit.json")

            for p in (comp_mp4, comp_ch, comp_thumb, comp_kit_txt, comp_kit_json):
                self.assertTrue(os.path.isfile(p), f"缺少合輯產出檔案：{p}")
            self.assertFalse(os.path.isfile(comp_srt), "長合輯預設不應產出合併 .srt 字幕檔")

            probed = probe_compilation_clip(comp_mp4)
            self.assertTrue(probed["has_video"] and probed["has_audio"])
            self.assertGreaterEqual(probed["duration"], 2.5)
            # 確保 9:16 Shorts 沒有被誤混進 16:9 合輯（2 首各 1.5s ≈ 3.0s，若混入 2 支 Shorts 會超過 5s）
            self.assertLessEqual(probed["duration"], 3.8)

            with open(comp_kit_txt, "r", encoding="utf-8") as f:
                ck_txt = f.read()
            self.assertIn("深夜精選合輯", ck_txt)
            self.assertIn("00:00", ck_txt)
            self.assertIn("01_Dawn", ck_txt)
            self.assertIn("02_Midnight", ck_txt)

            # 獨立測試 `cli.py compile --input-dir` 自動排除 *_shorts.mp4 與既有合輯檔
            standalone_comp = os.path.join(td, "Standalone_Comp.mp4")
            rc_c = dreamer_cli.main([
                "compile",
                "--input-dir", out_dir,
                "--out", standalone_comp,
                "--title", "獨立指令合輯",
                "--thumb",
                "--yt-kit",
                "--json",
            ])
            self.assertEqual(rc_c, 0)
            self.assertTrue(os.path.isfile(standalone_comp))
            self.assertTrue(os.path.isfile(os.path.join(td, "Standalone_Comp_youtube_kit.txt")))
            p_sc = probe_compilation_clip(standalone_comp)
            self.assertLessEqual(p_sc["duration"], 3.8, "compile --input-dir 應只挑單曲主片 *_MV.mp4，不可把既有合輯或 Shorts 疊進去")


class TestJapaneseAiryPosterStyle(unittest.TestCase):
    """驗證日系空氣感海報視覺引擎：明朝襯線字匹配、無黑邊柔光字、極細紡錘白絲線音浪(CPU/GPU)、柔焦溢光與稜鏡閃白轉場、雜誌四角與常駐雙語歌名排版。"""

    def test_serif_font_resolver_and_airy_glow_no_dark_stroke(self):
        from mv_renderer import _render_styled_text_patch, load_serif_font, resolve_serif_font_path

        serif_p = resolve_serif_font_path()
        self.assertTrue(isinstance(serif_p, str))
        f_serif = load_serif_font("", 48)
        self.assertIsNotNone(f_serif)

        # 驗證 airy_soft_glow=True 時完全不畫深黑描邊或黑陰影（所有非透明像素亮度均為高明度白／柔光，無暗黑像素）
        patch, _, _, _ = _render_styled_text_patch(
            ["星夜序曲"],
            f_serif,
            text_rgb=(255, 255, 255),
            glow_rgb=(255, 245, 248),
            enable_glow=True,
            stroke_width=0,
            airy_soft_glow=True,
        )
        arr = np.asarray(patch, dtype=np.uint8)
        visible = arr[:, :, 3] > 25
        self.assertTrue(np.any(visible))
        min_luma = float(arr[visible][:, :3].mean(axis=1).min())
        self.assertGreater(min_luma, 180.0, f"無邊柔光字不應出現深黑描邊或黑陰影像素，實測最低亮度={min_luma}")

    def test_minimal_tapered_line_waveform_cpu_and_gpu_parity(self):
        from mv_renderer import draw_waveform_on_overlay
        from core.config import normalize_wave_style_key
        from core.gpu_compositor import create_gpu_compositor

        self.assertEqual(normalize_wave_style_key("極細紡錘白絲線"), "minimal_line")
        self.assertEqual(normalize_wave_style_key("minimal_line"), "minimal_line")

        W, H = 540, 960
        heights = np.full(60, 78.0, dtype=np.float32)
        peaks = np.full(60, 84.0, dtype=np.float32)
        ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        wave_cy = int(H * 0.76)
        draw_waveform_on_overlay(
            overlay=ov, W=W, H=H, heights=heights,
            wave_style="minimal_line", color_label="pure_white",
            cd_center_x=270, cd_center_y=200, cd_diameter=160, enable_cd=False,
            wave_cy=wave_cy, wave_bot_y=int(H * 0.85), peaks=peaks,
        )
        arr = np.asarray(ov, dtype=np.uint8)
        alpha = arr[:, :, 3]
        # 中央 x=50% 上下應有明顯對稱振幅，而靠近左右端點 (x=13%) 必須收尖成極細平線（距 wave_cy > 8px 處應為全透明）
        center_col_active = int(np.count_nonzero(alpha[wave_cy - 30 : wave_cy + 30, W // 2] > 15))
        edge_far_active = int(np.count_nonzero(alpha[wave_cy - 30 : wave_cy - 8, int(W * 0.13)] > 15))
        self.assertGreater(center_col_active, 10, "紡錘絲線音浪中央應有上下對稱跳動振幅")
        self.assertEqual(edge_far_active, 0, "紡錘絲線音浪左右兩端應平滑收尖為細平線，不應有高柱")

        gpu = create_gpu_compositor(W, H)
        if gpu is not None:
            try:
                bg = Image.new("RGB", (W, H), (35, 45, 65))
                gpu.set_background_image(bg, key="bg_min_line", slot="a")
                empty_ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
                gpu_frame = gpu.compose_frame(
                    empty_ov, wave_style="minimal_line",
                    wave_heights=heights, wave_peaks=peaks,
                    wave_cy=wave_cy, wave_bot_y=int(H * 0.85),
                    bg_dim_pct=0, enable_vignette=False, enable_scrim=False,
                    color_primary=(255, 255, 255), color_secondary=(240, 245, 255), color_glow=(255, 255, 255),
                )
                cpu_comp = bg.copy()
                cpu_comp.paste(ov, (0, 0), ov)
                cpu_frame = np.asarray(cpu_comp, dtype=np.uint8)
                mad = float(np.mean(np.abs(gpu_frame.astype(np.float32) - cpu_frame.astype(np.float32))))
                self.assertLess(mad, 6.0, f"CPU 與 GPU 極細紡錘絲線音浪視覺差異過大: MAD={mad:.2f}")
                # GPU 在 wave_cy 中央同樣要有明顯亮白絲線提亮
                self.assertGreater(float(gpu_frame[wave_cy, W // 2].mean()), 150.0)
            finally:
                gpu.release()

    def test_airy_bloom_color_grade_and_prism_flash_transition(self):
        from PIL import ImageDraw
        from mv_renderer import apply_cpu_color_grade, blend_storyboard_frames
        from core.config import normalize_color_grade_key, normalize_storyboard_transition_key
        from core.gpu_compositor import create_gpu_compositor

        self.assertEqual(normalize_color_grade_key("✨ 日系空氣柔焦 (Halation)"), "airy_bloom")
        self.assertEqual(normalize_storyboard_transition_key("🌈 稜鏡色差閃白"), "prism_flash")

        # 1. CPU 空氣柔焦溢光：暗部柔和提亮、高光邊緣產生柔和溢光
        src = np.zeros((120, 120, 3), dtype=np.uint8)
        src[:, :] = (30, 35, 45)
        src[40:80, 40:80] = (245, 235, 230)
        graded = apply_cpu_color_grade(src, "airy_bloom")
        self.assertEqual(graded.shape, src.shape)
        # 暗部應比原本 (30) 柔和提亮，且高光方塊外圍 (37, 60) 因柔焦 Halation 應明顯亮於遠處角落 (5, 5)
        self.assertGreater(float(graded[5, 5].mean()), float(src[5, 5].mean()))
        self.assertGreater(float(graded[37, 60].mean()), float(graded[5, 5].mean()) + 4.0)

        # 2. CPU 稜鏡色差閃白轉場：峰值 (r=0.5) 時具備高亮度閃白與紅藍通道色差偏移
        img_a = Image.new("RGB", (160, 160), (20, 40, 80))
        ImageDraw.Draw(img_a).rectangle([70, 20, 90, 140], fill=(250, 60, 60))
        img_b = Image.new("RGB", (160, 160), (80, 50, 30))
        mid = np.asarray(blend_storyboard_frames(img_a, img_b, 0.5, transition="prism_flash"), dtype=np.uint8)
        self.assertGreater(float(mid.mean()), 175.0, "稜鏡閃白轉場中點應有明亮炫光過場")
        # 紅藍通道不應完全相同（色差稜鏡效果）
        self.assertGreater(float(np.mean(np.abs(mid[:, :, 0].astype(np.float32) - mid[:, :, 2].astype(np.float32)))), 1.5)

        # 3. GPU Shader 同步支援 airy_bloom 與 prism_flash
        gpu = create_gpu_compositor(160, 160)
        if gpu is not None:
            try:
                gpu.set_background_image(img_a, key="pa", slot="a")
                gpu.set_background_image(img_b, key="pb", slot="b")
                ov = Image.new("RGBA", (160, 160), (0, 0, 0, 0))
                g_mid = gpu.compose_frame(
                    ov, blend_ratio=0.5, transition="prism_flash",
                    color_grade="airy_bloom", bg_dim_pct=0, enable_vignette=False, enable_scrim=False,
                )
                self.assertGreater(float(g_mid.mean()), 175.0)
            finally:
                gpu.release()

    def test_editorial_poster_overlay_corners_and_persistent_title(self):
        from mv_renderer import draw_editorial_poster_on_overlay, load_serif_font

        W, H = 540, 960
        f_title = load_serif_font("", 34)
        f_sub = load_serif_font("", 16)
        f_brand = load_serif_font("", 18)

        # t=12.0s（遠超過舊版 4.2s 標題卡時間）仍須全程常駐顯示左上直排、右上橫排與中下方雙語歌名！
        ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        bbox = draw_editorial_poster_on_overlay(
            overlay=ov,
            W=W,
            H=H,
            t=12.0,
            song_title="星夜序曲",
            poster_subtitle="Starlight Overture",
            brand_left="測試頻道",
            brand_right="Demo Channel",
            font_title=f_title,
            font_sub=f_sub,
            font_brand=f_brand,
            glow_rgb=(255, 245, 248),
        )
        self.assertIsNotNone(bbox)
        arr = np.asarray(ov, dtype=np.uint8)
        alpha = arr[:, :, 3]
        # 左上直排區 (x: 0..25%, y: 5..45%) 應有文字像素
        self.assertGreater(int(np.count_nonzero(alpha[int(H * 0.05) : int(H * 0.45), : int(W * 0.25)] > 20)), 40)
        # 右上橫排區 (x: 45..100%, y: 4..16%) 應有文字像素
        self.assertGreater(int(np.count_nonzero(alpha[int(H * 0.04) : int(H * 0.16), int(W * 0.45) :] > 20)), 40)
        # 中下方主副標區 (y: 56..74%) 應有文字像素
        self.assertGreater(int(np.count_nonzero(alpha[int(H * 0.56) : int(H * 0.74), :] > 20)), 80)
        # 底部 18% (y: 84..100%) 必須完全淨空，絕不遮擋 YouTube Shorts 原生介面
        self.assertEqual(int(np.count_nonzero(alpha[int(H * 0.84) :, :] > 10)), 0)

    def test_editorial_poster_builtin_preset_gui_and_cli_roundtrip(self):
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        from PyQt6.QtWidgets import QApplication
        from studio_app import DreamerStudioWindow
        from mv_renderer import BUILT_IN_PRESETS
        from core.automation_pipeline import style_cfg_from_preset_dict
        import cli as dreamer_cli

        self.assertIn("🌸 日系空氣感海報", BUILT_IN_PRESETS)
        _ = QApplication.instance() or QApplication([])
        win = DreamerStudioWindow(prompt_session=False)
        win.save_last_config = lambda: None
        win.save_session_state = lambda: None
        try:
            win.sw_preset_keep_layout.setChecked(False)
            win.apply_builtin_preset("🌸 日系空氣感海報", force_full=True)
            win.ent_poster_brand_left.setText("測試頻道")
            win.ent_poster_brand_right.setText("Demo Channel")
            win.ent_poster_subtitle.setText("Starlight Overture")

            self.assertTrue(win.sw_poster_overlay.isChecked())
            self.assertTrue(win.sw_serif_font.isChecked())
            self.assertEqual(win.sl_dim.value(), 0)
            self.assertFalse(win.sw_cd.isChecked())
            self.assertFalse(win.sw_pb.isChecked())
            self.assertFalse(win.sw_vignette.isChecked())
            self.assertFalse(win.sw_scrim.isChecked())

            saved_settings = win._collect_settings_dict()
            cli_cfg = style_cfg_from_preset_dict(saved_settings, dreamer_cli.build_default_style_cfg())
            self.assertTrue(cli_cfg["enable_poster_overlay"])
            self.assertTrue(cli_cfg["use_serif_font"])
            self.assertEqual(cli_cfg["poster_brand_left"], "測試頻道")
            self.assertEqual(cli_cfg["poster_brand_right"], "Demo Channel")
            self.assertEqual(cli_cfg["poster_subtitle"], "Starlight Overture")
            self.assertEqual(cli_cfg["wave_style"], "minimal_line")
            self.assertEqual(cli_cfg["sub_backdrop"], "airy_glow")
            self.assertEqual(cli_cfg["color_grade"], "airy_bloom")
            self.assertEqual(cli_cfg["storyboard_transition"], "prism_flash")
            self.assertEqual(cli_cfg["bg_dim"], 0)
        finally:
            win.close()

    def test_end_to_end_916_editorial_poster_mv_render(self):
        import cli as dreamer_cli
        from core.compilation import probe_compilation_clip

        with tempfile.TemporaryDirectory() as td:
            wav_p = TestAutomatedProductionPipeline._write_test_wav(os.path.join(td, "WindIsKind.wav"), duration_sec=1.5)
            bg_p = os.path.join(td, "anime_portrait.png")
            # 模擬明亮粉彩動漫人物底圖
            Image.new("RGB", (540, 960), (225, 195, 205)).save(bg_p)
            out_mp4 = os.path.join(td, "WindIsKind_Shorts.mp4")

            cfg = dreamer_cli.build_default_style_cfg(
                aspect_ratio="9:16",
                fps=12,
                quality_mode="fast",
                color_theme="pure_white",
                wave_style="minimal_line",
                enable_subtitles=False,
            )
            cfg.update({
                "bg_dim": 0,
                "enable_vignette": False,
                "enable_scrim": False,
                "enable_cd": False,
                "enable_pb": False,
                "enable_intro_card": False,
                "enable_poster_overlay": True,
                "use_serif_font": True,
                "poster_brand_left": "測試頻道",
                "poster_brand_right": "Demo Channel",
                "poster_subtitle": "Starlight Overture",
                "color_grade": "airy_bloom",
                "wave_offset_y": 580,
            })

            res = dreamer_cli.render_single_song_pipeline(
                audio_path=wav_p,
                visual_path=bg_p,
                output_mp4=out_mp4,
                song_title="星夜序曲",
                style_cfg=cfg,
                enable_parallel=False,
                quiet=True,
            )
            self.assertEqual(res["status"], "ok")
            self.assertTrue(os.path.isfile(out_mp4))
            p_info = probe_compilation_clip(out_mp4)
            self.assertTrue(p_info["has_video"] and p_info["has_audio"])
            self.assertEqual((p_info["width"], p_info["height"]), (1080, 1920))


class TestRemotionCommercialRenderer(unittest.TestCase):
    """驗證 Remotion 商業海報渲染橋接模組、CLI --renderer 整合與 \\u2009 豆腐字回歸修正。"""

    def test_editorial_title_no_thin_space_tofu(self):
        from PIL import Image
        from mv_renderer import (
            _space_editorial_title,
            draw_editorial_poster_on_overlay,
            draw_subtitle_on_overlay,
            load_serif_font,
            resolve_serif_font_path,
        )

        out = _space_editorial_title("星海序曲")
        self.assertEqual(out, "星海序曲")
        self.assertNotIn("\u2009", out)
        self.assertNotIn("\u200a", out)

        sf = resolve_serif_font_path()
        self.assertTrue(sf.lower().endswith("shipporimincho-bold.ttf"), f"Expected bundled ShipporiMincho-Bold.ttf, got {sf}")

        # 驗證 9:16 歌名與歌詞預設絕不重疊（保留充足音浪安全間距）
        ov = Image.new("RGBA", (1080, 1920), (0, 0, 0, 0))
        t_box = draw_editorial_poster_on_overlay(
            overlay=ov, W=1080, H=1920, t=2.0,
            song_title="星海序曲", poster_subtitle="Starlight Overture",
            brand_left="測試頻道", brand_right="Demo Channel",
            font_title=load_serif_font("", 76), font_sub=load_serif_font("", 30),
            font_brand=load_serif_font("", 40), glow_rgb=(255, 255, 255),
            is_live_preview=True,
        )
        s_box = draw_subtitle_on_overlay(
            overlay=ov, W=1080, H=1920, t=2.0,
            subtitles=[(0.5, 3.8, "微光映照夜空")],
            word_timing_map={},
            font_main=load_serif_font("", 42), font_sub=load_serif_font("", 28),
            font_preview=load_serif_font("", 30), subtitle_effect="soft_fade",
            enable_glow=True, accent_rgb=(255, 255, 255),
            sub_offset_x=0, sub_offset_y=0, sub_backdrop="airy_glow",
        )
        self.assertIsNotNone(t_box)
        self.assertIsNotNone(s_box)
        self.assertGreater(s_box[1] - t_box[3], 200)

    def test_remotion_props_and_cli_renderer_flags(self):
        import cli as dreamer_cli
        from core.automation_pipeline import style_cfg_from_preset_dict
        from core.remotion_bridge import build_remotion_props, is_remotion_available

        self.assertTrue(is_remotion_available())

        props = build_remotion_props(
            width=1080,
            height=1920,
            fps=30,
            duration_sec=4.0,
            audio_rel="_job_x/audio.wav",
            audio_start_sec=10.0,
            media_rel="_job_x/backdrop.png",
            media_is_video=False,
            font_rel="_job_x/serif.ttf",
            song_title="星海序曲",
            full_subtitles=[(9.0, 9.8, "略過"), (10.5, 13.0, "微光映照夜空", "Starlight over the night sky")],
            style_cfg={
                "enable_poster_overlay": True,
                "poster_brand_left": "測試頻道",
                "poster_brand_right": "Demo Channel",
                "poster_subtitle": "Starlight Overture",
                "enable_wave": True,
                "enable_subtitles": True,
                "intro_card_offset_x": 12,
                "intro_card_offset_y": -18,
                "wave_offset_y": 580,
                "sub_offset_y": 210,
                "particle_style": "bokeh",
                "storyboard_transition": "prism_flash",
                "bg_motion": "breathe",
                "color_grade": "airy_bloom",
            },
            wave_frames=[[0.2, 0.5]],
        )
        self.assertEqual(props["songTitle"], "星海序曲")
        self.assertEqual(props["durationInFrames"], 120)
        self.assertEqual(len(props["subtitles"]), 1)
        self.assertAlmostEqual(props["subtitles"][0]["start"], 0.5, places=2)
        self.assertEqual(props["subtitles"][0]["text"], "微光映照夜空")
        self.assertEqual(props["titleOffsetX"], 12)
        self.assertEqual(props["titleOffsetY"], -18)
        self.assertEqual(props["waveOffsetY"], 0)
        self.assertEqual(props["subOffsetY"], 0)
        self.assertEqual(props["particleStyle"], "bokeh")
        self.assertEqual(props["transitionStyle"], "prism_flash")

        merged = style_cfg_from_preset_dict({"use_remotion_renderer": True}, {"use_remotion_renderer": False})
        self.assertTrue(merged["use_remotion_renderer"])

        parser = dreamer_cli.build_arg_parser()
        args_rem = parser.parse_args(["render", "--audio", "a.wav", "--out", "o.mp4", "--renderer", "remotion"])
        cfg_rem, _ = dreamer_cli._build_cli_style_cfg(args_rem)
        self.assertTrue(cfg_rem.get("use_remotion_renderer"))

        args_py = parser.parse_args(["render", "--audio", "a.wav", "--out", "o.mp4", "--renderer", "python"])
        cfg_py, _ = dreamer_cli._build_cli_style_cfg(args_py)
        self.assertFalse(cfg_py.get("use_remotion_renderer"))

        from core.remotion_bridge import _resolve_remotion_composition_id, _resolve_remotion_primary_font
        self.assertEqual(_resolve_remotion_composition_id({"remotion_template": "luxury_card"}), "LuxuryPlayerCardMV")
        self.assertEqual(_resolve_remotion_composition_id({"remotion_template": "editorial_poster"}), "EditorialPosterMV")
        self.assertTrue(_resolve_remotion_primary_font({"remotion_font": "wenkai_tc"}).lower().endswith("lxgwwenkaitc-bold.ttf"))
        self.assertTrue(_resolve_remotion_primary_font({"remotion_font": "shippori_mincho"}).lower().endswith("shipporimincho-bold.ttf"))

        # 驗證自訂紡錘白絲線寬度 (40%~100%) 實際改變繪製橫向跨度並正確傳入 Remotion props
        import numpy as np
        from PIL import Image
        from mv_renderer import draw_waveform_on_overlay

        ov_short = Image.new("RGBA", (600, 300), (0, 0, 0, 0))
        ov_wide = Image.new("RGBA", (600, 300), (0, 0, 0, 0))
        bars = np.full(48, 65.0, dtype=np.float32)
        draw_waveform_on_overlay(ov_short, 600, 300, bars, "minimal_line", "pure_white", 300, 150, 120, False, 150, 260, wave_width_pct=45)
        draw_waveform_on_overlay(ov_wide, 600, 300, bars, "minimal_line", "pure_white", 300, 150, 120, False, 150, 260, wave_width_pct=96)
        xs_short = np.where(np.asarray(ov_short)[:, :, 3].max(axis=0) > 20)[0]
        xs_wide = np.where(np.asarray(ov_wide)[:, :, 3].max(axis=0) > 20)[0]
        self.assertGreater(int(xs_wide[-1] - xs_wide[0]), int(xs_short[-1] - xs_short[0]) + 220)

        props_w = build_remotion_props(
            width=1080, height=1920, fps=30, duration_sec=3.0,
            audio_rel="", audio_start_sec=0.0, media_rel="", media_is_video=False,
            font_rel="", song_title="測試", full_subtitles=[],
            style_cfg={"wave_width_pct": 95}, wave_frames=[],
        )
        self.assertEqual(props_w["waveWidthPct"], 95)

        # 驗證 9:16 短片 Remotion 設定完全獨立於 16:9 主片
        from core.automation_pipeline import short_style_cfg_from_preset_dict

        base_16_9 = {"use_remotion_renderer": False, "remotion_template": "editorial_poster", "remotion_font": "shippori_mincho"}
        short_sc = short_style_cfg_from_preset_dict(
            base_16_9,
            {"short_use_remotion": True, "short_remotion_template": "luxury_card", "short_remotion_font": "wenkai_tc"},
        )
        self.assertFalse(base_16_9["use_remotion_renderer"])
        self.assertTrue(short_sc["use_remotion_renderer"])
        self.assertEqual(short_sc["remotion_template"], "luxury_card")
        self.assertEqual(short_sc["remotion_font"], "wenkai_tc")

        # 驗證 9:16 與 16:9 Remotion 商業排版模式完整傳遞片尾收束特效（CRT 電視關機 / 漩渦坍縮）與音效／黑屏緩衝
        props_crt_916 = build_remotion_props(
            width=1080, height=1920, fps=30, duration_sec=4.0,
            audio_rel="", audio_start_sec=0.0, media_rel="", media_is_video=False,
            font_rel="", song_title="測試", full_subtitles=[],
            style_cfg={"ending_effect": "crt_off", "enable_end_black_tail": True},
            wave_frames=[],
            ending_sfx_rel="_job_x/ending_sfx.wav",
        )
        self.assertEqual(props_crt_916["endingEffect"], "crt_off")
        self.assertAlmostEqual(props_crt_916["endingEffectDurationSec"], 0.45, places=2)
        self.assertEqual(props_crt_916["endingSfxFile"], "_job_x/ending_sfx.wav")
        self.assertEqual(props_crt_916["endBlackTailSec"], 0.0)
        self.assertEqual(props_crt_916["durationInFrames"], 120)

        props_vortex_169 = build_remotion_props(
            width=1920, height=1080, fps=30, duration_sec=4.0,
            audio_rel="", audio_start_sec=0.0, media_rel="", media_is_video=False,
            font_rel="", song_title="測試", full_subtitles=[],
            style_cfg={"ending_effect": "vortex_collapse", "enable_end_black_tail": True},
            wave_frames=[],
        )
        self.assertEqual(props_vortex_169["endingEffect"], "vortex_collapse")
        self.assertAlmostEqual(props_vortex_169["endingEffectDurationSec"], 0.60, places=2)
        self.assertAlmostEqual(props_vortex_169["endBlackTailSec"], 2.5, places=2)
        self.assertEqual(props_vortex_169["durationInFrames"], 195)

        # 驗證 9:16 商業排版右上角頻道文字與 Logo 圖片（props、preset 與即時預覽）
        props_logo = build_remotion_props(
            width=1080, height=1920, fps=30, duration_sec=4.0,
            audio_rel="", audio_start_sec=0.0, media_rel="", media_is_video=False,
            font_rel="", song_title="測試", full_subtitles=[],
            style_cfg={"poster_brand_right": "夢想頻道||DREAMER"},
            wave_frames=[],
            brand_right_logo_rel="_job_x/brand_right_logo.png",
        )
        self.assertEqual(props_logo["brandRight"], "夢想頻道||DREAMER")
        self.assertEqual(props_logo["brandRightLogoFile"], "_job_x/brand_right_logo.png")

        short_logo_sc = short_style_cfg_from_preset_dict(
            base_16_9,
            {
                "short_use_remotion": True,
                "short_brand_right": "極光音樂",
                "short_brand_logo_path": "C:/logo.png",
            },
        )
        self.assertEqual(short_logo_sc["poster_brand_right"], "極光音樂")
        self.assertEqual(short_logo_sc["brand_right_logo_path"], "C:/logo.png")

        from core.remotion_preview import render_remotion_live_preview
        with tempfile.TemporaryDirectory() as td_logo:
            logo_file = os.path.join(td_logo, "ch_logo.png")
            Image.new("RGBA", (120, 60), (255, 40, 40, 255)).save(logo_file)
            bg_img = Image.new("RGB", (540, 960), (20, 20, 30))
            im_no_logo = render_remotion_live_preview(
                bg_image=bg_img, pw=540, ph=960, t=1.0, total_sec=10.0,
                template="luxury_card", brand_right="", brand_right_logo_path="",
            )
            im_with_logo = render_remotion_live_preview(
                bg_image=bg_img, pw=540, ph=960, t=1.0, total_sec=10.0,
                template="luxury_card", brand_right="極光音樂", brand_right_logo_path=logo_file,
            )
            top_right_diff = float(np.abs(
                np.asarray(im_with_logo, dtype=np.float32)[:120, 260:]
                - np.asarray(im_no_logo, dtype=np.float32)[:120, 260:]
            ).mean())
            self.assertGreater(top_right_diff, 1.5)

    def test_remotion_wave_still_mp4_and_cleanup(self):
        import math
        import struct
        import wave
        from pathlib import Path
        from PIL import Image
        from core.compilation import probe_compilation_clip
        from core.remotion_bridge import (
            build_remotion_wave_frames,
            get_remotion_project_dir,
            render_mv_with_remotion,
        )

        with tempfile.TemporaryDirectory() as td:
            wav_p = os.path.join(td, "tone.wav")
            sr = 22050
            dur = 1.5
            with wave.open(wav_p, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(sr)
                buf = bytearray()
                for i in range(int(sr * dur)):
                    t = i / sr
                    s = int(18000 * math.sin(2 * math.pi * 440 * t))
                    buf += struct.pack("<h", s)
                wf.writeframes(bytes(buf))

            bg_p = os.path.join(td, "bg.png")
            Image.new("RGB", (540, 960), (72, 64, 98)).save(bg_p)

            frames, dur_est = build_remotion_wave_frames(wav_p, fps=24, num_bands=48)
            self.assertGreaterEqual(len(frames), 30)
            self.assertEqual(len(frames[0]), 48)
            self.assertGreater(dur_est, 1.0)
            self.assertTrue(all(0.0 <= v <= 1.0 for v in frames[len(frames) // 2]))

            style = {
                "width": 540,
                "height": 960,
                "fps": 24,
                "poster_brand_left": "測試頻道",
                "poster_brand_right": "Demo Channel",
                "poster_subtitle": "Starlight Overture",
                "enable_wave": True,
                "enable_subtitles": False,
                "bg_motion": "breathe",
                "color_grade": "airy_bloom",
            }

            out_png = os.path.join(td, "starlight_still.png")
            render_mv_with_remotion(
                audio_path=wav_p,
                visual_path=bg_p,
                song_title="星海序曲",
                full_subtitles=[],
                style_cfg=style,
                output_path=out_png,
                still_frame=12,
            )
            self.assertTrue(os.path.isfile(out_png))
            with Image.open(out_png) as im:
                self.assertEqual(im.size, (540, 960))

            out_mp4 = os.path.join(td, "starlight_short.mp4")
            render_mv_with_remotion(
                audio_path=wav_p,
                visual_path=bg_p,
                song_title="星海序曲",
                full_subtitles=[],
                style_cfg=style,
                output_path=out_mp4,
            )
            self.assertTrue(os.path.isfile(out_mp4))
            info = probe_compilation_clip(out_mp4)
            self.assertTrue(info["has_video"] and info["has_audio"])
            self.assertEqual((info["width"], info["height"]), (540, 960))

            # 確認 public/_job_* 暫存資料夾已被徹底清理
            pub_dir = Path(get_remotion_project_dir()) / "public"
            leftover = list(pub_dir.glob("_job_*")) if pub_dir.exists() else []
            self.assertEqual(leftover, [])


if __name__ == "__main__":
    unittest.main()
