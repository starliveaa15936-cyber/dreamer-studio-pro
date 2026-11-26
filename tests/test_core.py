# -*- coding: utf-8 -*-
"""
Dreamer Studio Pro — 核心邏輯與渲染管線單元測試（純 stdlib unittest，零破壞使用者設定檔）。
執行方式：python -m unittest discover -s tests -v
"""

import os
import tempfile
import unittest
import wave
from unittest import mock

import numpy as np
from PIL import Image

import lyrics_aligner
from core import config as cfg_mod
from core import lyrics_ops
from core import render_engine
from core.logging_utils import get_logger, setup_logging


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

    def test_balanced_ass_wrap(self):
        short = lyrics_aligner._balanced_ass_wrap("短句測試", max_chars=16)
        self.assertNotIn(r"\N", short)

        long_zh = "這是一段非常長非常長而且需要自動平衡換行的中文測試歌詞"
        wrapped = lyrics_aligner._balanced_ass_wrap(long_zh, max_chars=14)
        self.assertIn(r"\N", wrapped)
        parts = wrapped.split(r"\N")
        self.assertEqual(len(parts), 2)
        self.assertLessEqual(abs(len(parts[0]) - len(parts[1])), 2)

    def test_t2s_normalization_and_clean_fallback_table(self):
        # 1. 內建備援表不得有重複鍵值、不可有滿→滿錯字
        raw_tokens = lyrics_aligner._T2S_PAIRS.split()
        keys = [p[0] for p in raw_tokens if len(p) == 2]
        self.assertEqual(len(keys), len(set(keys)), "備援表包含重複繁體鍵值")
        self.assertEqual("滿滿的愛著你乾燥樹幹".translate(lyrics_aligner._T2S_TABLE), "满满的爱着你干燥树干")

        # 2. OpenCC tw2s 正常運作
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


class TestCoreConfigAndMigration(unittest.TestCase):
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

    def test_enum_predicates_accept_both_english_and_chinese(self):
        self.assertTrue(cfg_mod.is_bg_motion_static("static"))
        self.assertTrue(cfg_mod.is_bg_motion_static("靜止 (無動態)"))
        self.assertFalse(cfg_mod.is_bg_motion_static("breathe"))
        self.assertFalse(cfg_mod.is_bg_motion_static("呼吸微縮放 (推薦)"))
        self.assertTrue(cfg_mod.is_high_quality_mode("hq"))
        self.assertTrue(cfg_mod.is_high_quality_mode("高畫質 (小檔清晰)"))
        self.assertFalse(cfg_mod.is_high_quality_mode("fast"))
        self.assertEqual(cfg_mod.parse_fps_value("30fps (推薦)"), 30)
        self.assertEqual(cfg_mod.parse_fps_value(24), 24)

    def test_clamp_element_offset_keeps_elements_on_screen(self):
        # 1920x1080 下左上角 (43, 46) 對應 cd_ox=-1617, cd_oy=-764 應完整保留不被誤截
        cx, cy = cfg_mod.clamp_element_offset("cd", 1920, 1080, -1617, -764, cd_diameter=200)
        self.assertEqual((cx, cy), (-1617, -764))

        # 極端拖出畫面 (-9999, +9999) 必須被拉回畫布邊界內
        cx2, cy2 = cfg_mod.clamp_element_offset("cd", 1920, 1080, -9999, 9999, cd_diameter=200)
        self.assertGreater(cx2, -1900)
        self.assertLess(cy2, 500)

    def test_atomic_compact_json_and_logging(self):
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "session.json")
            payload = {"song_title": "測試歌", "aligned_lines_cache": [{"start": 1.0, "end": 2.0, "text": "Hi"}]}
            self.assertTrue(cfg_mod.save_json_atomic(p, payload, compact=True))
            with open(p, "r", encoding="utf-8") as f:
                raw = f.read()
            self.assertNotIn("\n", raw)
            self.assertEqual(cfg_mod.load_json_safe(p), payload)

            log_path = setup_logging(td)
            get_logger("test").info("unit test logging ok")
            self.assertTrue(os.path.exists(log_path))


class TestRenderEngineEndToEnd(unittest.TestCase):
    @staticmethod
    def _make_test_assets(td: str, dur_sec: float = 1.6):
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
            "aspect_ratio": "16:9 橫式 (1920x1080)",
            "wave_style": "對稱霓虹光柱",
            "wave_color": "賽博藍粉",
            "font_size": 42,
            "custom_font": "",
            "subtitle_effect": "柔光淡入淡出 (整句)",
            "sub_backdrop": "無底框 (純淨柔光)",
            "enable_glow": False,
            "enable_gpu": False,
            "enable_cd": True,
            "cd_diameter": 160,
            "enable_wave": True,
            "enable_pb": True,
            "bg_dim": 15,
            "bg_blur": 0,
            "bg_motion": "呼吸微縮放 (推薦)",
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

    def test_single_and_parallel_render_no_temp_mpy_leftover(self):
        with tempfile.TemporaryDirectory() as td:
            wav_path, img_path = self._make_test_assets(td, dur_sec=1.5)
            subs = [(0.1, 1.3, "測試渲染字幕")]
            cfg = self._make_style_cfg()

            # 1. 單處理序渲染 + 確認目標資料夾零 TEMP_MPY 殘留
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
            leftovers = [fn for fn in os.listdir(td) if "TEMP_MPY" in fn]
            self.assertEqual(leftovers, [])

            # 2. 強制 2 核心 Windows spawn 平行分段渲染 + FFmpeg 無損合併混音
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
            leftovers_after = [fn for fn in os.listdir(td) if "TEMP_MPY" in fn]
            self.assertEqual(leftovers_after, [])


if __name__ == "__main__":
    unittest.main()
