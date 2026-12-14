# -*- coding: utf-8 -*-
import time
import unittest

import numpy as np
from PIL import Image

from core.remotion_preview import render_remotion_live_preview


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


if __name__ == "__main__":
    unittest.main()
