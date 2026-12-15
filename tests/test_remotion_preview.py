# -*- coding: utf-8 -*-
import time
import unittest

import numpy as np
from PIL import Image

from core.remotion_preview import (
    _load_font_cached,
    _load_font_cmap,
    _pick_font_for_char,
    _resolve_remotion_preview_fonts,
    render_remotion_live_preview,
)


class TestRemotionLivePreview(unittest.TestCase):
    def _sample_bg(self) -> Image.Image:
        arr = np.zeros((360, 640, 3), dtype=np.uint8)
        arr[:, :, 0] = np.linspace(40, 210, 640, dtype=np.uint8)[None, :]
        arr[:, :, 1] = np.linspace(30, 140, 360, dtype=np.uint8)[:, None]
        arr[:, :, 2] = 120
        return Image.fromarray(arr, mode="RGB")

    def _sample_subtitles(self):
        return [
            (0.0, 4.0, "夜色溫柔如昔\nSoft Night Breeze"),
            (4.0, 8.0, "星光落滿肩頭"),
            (8.0, 12.0, "聽見遠方的歌聲"),
        ]

    def test_luxury_card_portrait_renders_all_kinetic_modes(self):
        bg = self._sample_bg()
        subs = self._sample_subtitles()
        heights = np.linspace(10.0, 90.0, 72, dtype=np.float32)

        for t_val, font_choice in [(1.5, "shippori_mincho"), (5.5, "wenkai_tc"), (9.5, "shippori_mincho")]:
            out = render_remotion_live_preview(
                bg_image=bg,
                pw=432,
                ph=768,
                t=t_val,
                total_sec=180.0,
                template="luxury_card",
                font_choice=font_choice,
                song_title="月光曲 || Moonlight Sonata",
                poster_subtitle="ORIGINAL EDITION",
                brand_left="DREAMER || STUDIO",
                brand_right="2026 || LIVE",
                bpm=92.0,
                subtitles=subs,
                wave_heights=heights,
                enable_subtitles=True,
                enable_wave=True,
            )
            self.assertEqual(out.mode, "RGB")
            self.assertEqual(out.size, (432, 768))
            arr = np.asarray(out)
            self.assertGreater(float(arr.std()), 15.0)

    def test_editorial_poster_portrait_and_landscape(self):
        bg = self._sample_bg()
        subs = self._sample_subtitles()
        heights = np.linspace(15.0, 85.0, 72, dtype=np.float32)

        for pw, ph in [(432, 768), (768, 432)]:
            out = render_remotion_live_preview(
                bg_image=bg,
                pw=pw,
                ph=ph,
                t=1.2,
                total_sec=120.0,
                template="editorial_poster",
                font_choice="wenkai_tc",
                song_title="微風輕拂",
                poster_subtitle="Spring Breeze",
                brand_left="夢境音樂",
                brand_right="DREAMER",
                subtitles=subs,
                wave_heights=heights,
                enable_subtitles=True,
                enable_wave=True,
            )
            self.assertEqual(out.mode, "RGB")
            self.assertEqual(out.size, (pw, ph))

    def test_luxury_card_is_fast_enough_for_realtime(self):
        bg = self._sample_bg()
        subs = self._sample_subtitles()
        heights = np.linspace(10.0, 90.0, 72, dtype=np.float32)
        # Warm caches
        render_remotion_live_preview(bg, 432, 768, 1.0, 180.0, subtitles=subs, wave_heights=heights)
        t0 = time.perf_counter()
        for i in range(10):
            render_remotion_live_preview(bg, 432, 768, 1.0 + i * 0.1, 180.0, subtitles=subs, wave_heights=heights)
        avg_ms = (time.perf_counter() - t0) * 100.0
        self.assertLess(avg_ms, 80.0, f"Single preview frame too slow: {avg_ms:.1f} ms")

    def test_shippori_mincho_missing_tc_char_falls_back_cleanly(self):
        """ShipporiMincho 缺少「矽」(U+77FD) 等繁中字時，必須自動切換至具備該字元的繁中備援字體。"""
        serif_path, _ = _resolve_remotion_preview_fonts("shippori_mincho")
        f_primary = _load_font_cached(serif_path, 28)
        f_xi = _pick_font_for_char("矽", f_primary)
        f_ji = _pick_font_for_char("基", f_primary)
        # 「基」在主字體中，「矽」應自動切到包含 U+77FD 的備援字體
        self.assertEqual(getattr(f_ji, "path", ""), getattr(f_primary, "path", ""))
        fb_path = getattr(f_xi, "path", "")
        self.assertNotEqual(fb_path, getattr(f_primary, "path", ""))
        fb_cmap = _load_font_cmap(fb_path)
        self.assertIsNotNone(fb_cmap)
        self.assertIn(ord("矽"), fb_cmap)

        # 實際渲染右上角「矽基千音」確認完整無錯
        bg = self._sample_bg()
        out = render_remotion_live_preview(
            bg_image=bg,
            pw=432,
            ph=768,
            t=1.0,
            total_sec=120.0,
            template="luxury_card",
            font_choice="shippori_mincho",
            song_title="矽基千音",
            brand_right="矽基千音",
        )
        self.assertEqual(out.size, (432, 768))

    def test_async_video_reader_keep_aspect_preserves_16_9_in_portrait_preview(self):
        """9:16 商業排版預覽上傳 16:9 影片時，keep_aspect=True 應保留 16:9 完整畫面不被先裁成 9:16。"""
        from studio.preview_mixin import _AsyncPreviewVideoReader

        # 建立 16:9 測試影格：左側純紅、中央純綠、右側純藍
        frame_arr = np.zeros((720, 1280, 3), dtype=np.uint8)
        frame_arr[:, :320, 0] = 240
        frame_arr[:, 320:960, 1] = 240
        frame_arr[:, 960:, 2] = 240

        class _DummyClip:
            duration = 10.0

            def get_frame(self, t):
                return frame_arr

            def close(self):
                pass

        reader = _AsyncPreviewVideoReader.__new__(_AsyncPreviewVideoReader)
        import threading

        reader.video_path = "__dummy_16_9__.mp4"
        reader._async_open = False
        reader._target_w = 389
        reader._target_h = 691
        reader._clip = _DummyClip()
        reader.duration = 10.0
        reader._lock = threading.Lock()
        reader._clip_lock = threading.Lock()
        reader._wake = threading.Event()
        reader._closed = False
        reader._req_t = None
        reader._req_size = (389, 691)
        reader._req_keep_aspect = False
        reader._last_bucket = -1
        reader._last_frame = None
        reader._last_key = None
        reader._last_keep_aspect = False

        # keep_aspect=True：應保留 16:9 比例，左右紅藍區塊都在畫面內
        img_full, _ = reader.get_frame(1.0, 389, 691, is_playing=False, keep_aspect=True)
        self.assertIsNotNone(img_full)
        self.assertGreater(img_full.width, img_full.height)
        self.assertAlmostEqual(img_full.width / img_full.height, 16.0 / 9.0, places=2)
        arr_full = np.asarray(img_full)
        self.assertGreater(int(arr_full[arr_full.shape[0] // 2, 10, 0]), 200)
        self.assertGreater(int(arr_full[arr_full.shape[0] // 2, -10, 2]), 200)

        # keep_aspect=False：一般預覽維持 cover_resize 裁切為 (389, 691)
        img_crop, _ = reader.get_frame(1.0, 389, 691, is_playing=False, keep_aspect=False)
        self.assertEqual(img_crop.size, (389, 691))

    def test_luxury_card_cover_backdrop_and_outer_frame_glass_tint(self):
        """9:16 音樂卡片背景應等比例 Cover 填滿上下邊緣，且主外框內層疊加 rgba(10, 12, 18, 0.35) 半透明深色毛玻璃底框。"""
        # 純亮暖金色 16:9 圖片，若背景為 Fit Width 則上下會露出純暗色底
        bg_16_9 = Image.new("RGB", (640, 360), (220, 180, 120))
        out = render_remotion_live_preview(
            bg_image=bg_16_9,
            pw=432,
            ph=768,
            t=1.0,
            total_sec=120.0,
            template="luxury_card",
            enable_subtitles=False,
            enable_wave=False,
            bg_blur_px=12.0,
        )
        arr = np.asarray(out, dtype=np.float32)

        # 1. 上下最邊緣區域（原本 Fit Width 會留黑邊）必須充滿原圖暖金色調
        top_strip_mean = float(arr[8:24, 180:252].mean())
        bot_strip_mean = float(arr[744:760, 180:252].mean())
        self.assertGreater(top_strip_mean, 65.0)
        self.assertGreater(bot_strip_mean, 65.0)

        # 2. 主外框線位於 x=fx0..fx1, y=fy0..fy1（432x768 時 scale_k=0.4, fx0=22, fy0=56, fy1=712）
        # 外框外下方 vs 外框內下方（避開封面圖與文字）：內側應明顯較暗（~35% 深色底框）但仍保有通透亮度
        outside_luma = float(arr[724:734, 180:252].mean())
        inside_luma = float(arr[686:696, 180:252].mean())
        self.assertGreater(inside_luma, 35.0)
        self.assertLess(inside_luma, outside_luma * 0.80)

    def test_luxury_card_center_16_9_frame_shows_full_width_without_crop(self):
        """正中間 16:9 MV 取景框應完整顯示原始 16:9 畫面左右兩側（不裁切），同時背景維持 9:16 滿版 Cover。"""
        # 16:9 測試圖：最左 15% 純紅、中間 70% 純綠、最右 15% 純藍
        src = np.zeros((360, 640, 3), dtype=np.uint8)
        src[:, :96, 0] = 240
        src[:, 96:544, 1] = 220
        src[:, 544:, 2] = 240
        bg_16_9 = Image.fromarray(src)

        out = render_remotion_live_preview(
            bg_image=bg_16_9,
            pw=432,
            ph=768,
            t=1.0,
            total_sec=120.0,
            template="luxury_card",
            enable_subtitles=False,
            enable_wave=False,
            bg_blur_px=12.0,
        )
        arr = np.asarray(out)
        # 432x768 下 scale_k=0.4，中間 16:9 卡片位於 x=39..393, y=73..272
        card_mid_y = 172
        left_px = arr[card_mid_y, 50]
        center_px = arr[card_mid_y, 216]
        right_px = arr[card_mid_y, 382]
        self.assertGreater(int(left_px[0]), 200)
        self.assertGreater(int(center_px[1]), 180)
        self.assertGreater(int(right_px[2]), 200)

        # 上下背景應取自中央綠色區域並滿版填滿（無黑邊）
        top_bg = arr[16, 216]
        bot_bg = arr[752, 216]
        self.assertGreater(int(top_bg[1]), 80)
        self.assertGreater(int(bot_bg[1]), 80)


if __name__ == "__main__":
    unittest.main()
