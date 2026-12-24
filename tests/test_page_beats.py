"""The classic opening turns its pages on the beat and lands the name on the strongest hit."""

import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np

from core.cinematic import page_beats
from core.cinematic.graphics import create_renderer
from core.cinematic.op_beats import SR
from core.cinematic.prelude import HIT, IN_PLACE, TITLE_END, image_limit, page_edges, page_slots, timing
from tests.test_subject import person


def song(bpm, seconds, drop=None, first=.2):
    """Kick on the beat and bright hats in between. From the drop on everything is louder."""
    t = np.arange(int(SR * seconds)) / SR
    music = .04 * sum(np.sin(2 * np.pi * f * t) for f in (220, 277, 330))
    if drop is not None:
        music[t >= drop] *= 2.5
    noise = np.random.default_rng(1)
    for k, beat in enumerate(np.arange(first, seconds, 30 / bpm)):
        i = int(beat * SR)
        x = np.arange(min(2600, len(music) - i)) / SR
        loud = 1 if drop is None or beat >= drop - .01 else .4
        hit = (.5 * np.sin(2 * np.pi * 60 * x) * np.exp(-x * 28) if k % 2 == 0
               else .12 * noise.normal(size=len(x)) * np.exp(-x * 70))
        music[i:i + len(x)] += loud * hit
    return music.astype(np.float32)


class PageBeatTests(unittest.TestCase):
    def test_pages_and_name_land_on_the_beat(self):
        for bpm, seconds, bars in ((75, 20, 4), (96, 12, 3), (120, 12, 4), (150, 9, 4), (174, 20, 10)):
            drop = .2 + bars * 240 / bpm
            for fps in (24, 30, 60):
                count, music = seconds * fps, song(bpm, seconds, drop)
                for images in (1, 3, 20):
                    clock, pages, _ = page_beats.plan(count, fps, images, music)
                    self.assertEqual(len(clock), count)
                    self.assertTrue(np.all(np.diff(clock) > 0))
                    self.assertLessEqual(pages, min(images, image_limit(count, fps)))
                    frames = [int(np.searchsorted(clock, key - 1e-9)) for key in page_edges(pages)[1:]]
                    where = (np.array(frames) / fps - .2) / (60 / bpm)
                    off = abs((where * 4 + .5) % 1 - .5) / 4 * 60 / bpm
                    self.assertLess(off.max(), .5 / fps + .02, (bpm, fps, images))
                    self.assertTrue(np.all(np.diff([0, *frames]) >= 3))
                    name = np.searchsorted(clock, HIT) / fps
                    self.assertLess(abs(name - drop), .5 / fps + .02, (bpm, fps, images))
                    readable = np.sum((clock >= IN_PLACE) & (clock <= TITLE_END)) / fps
                    self.assertGreater(readable, 1.5)

    def test_kick_wins_over_bright_hats(self):
        for bpm in (75, 120, 174):
            clock, pages, _ = page_beats.plan(1200, 30, 20, song(bpm, 40))
            frames = np.array([np.searchsorted(clock, key - 1e-9) for key in page_edges(pages)[1:]])
            on = abs(((frames / 30 - .2) * bpm / 60 + .5) % 1 - .5) < .1
            self.assertGreater(on.mean(), .8, bpm)

    def test_music_without_a_beat_keeps_the_original_rhythm(self):
        t = np.arange(SR * 8) / SR
        for music in (np.zeros_like(t), np.sin(t * 2 * np.pi * 220), t[:100]):
            with patch.object(page_beats, "load_audio_pcm", return_value=music.astype(np.float32)):
                found = page_beats.beat_clock(240, 30, 30, "song", 0, Mock(), None)
            self.assertEqual(found, (timing(240, 30), image_limit(240, 30), False))
        with patch.object(page_beats, "load_audio_pcm", side_effect=RuntimeError), \
                self.assertLogs("core.cinematic.page_beats", "WARNING"):
            self.assertFalse(page_beats.beat_clock(240, 30, 5, "missing", 0, Mock(), None)[2])
        with patch.object(page_beats, "load_audio_pcm") as decode:
            self.assertEqual(page_beats.beat_clock(60, 30, 5, "song", 0, Mock(), None)[0], timing(60, 30))
            page_beats.beat_clock(240, 30, 5, None, 0, Mock(), None)
            decode.assert_not_called()

    def test_trim_point_and_cancel(self):
        with patch.object(page_beats, "load_audio_pcm", return_value=song(120, 8)) as decode:
            self.assertTrue(page_beats.beat_clock(240, 30, 5, "song", 4, Mock(), None)[2])
            decode.assert_called_once_with("song", SR, start=4, duration=8)
            stopped = threading.Event()
            stopped.set()
            with self.assertRaises(InterruptedError):
                page_beats.beat_clock(240, 30, 5, "song", 0, Mock(), stopped)

    def test_every_number_of_pages_closes_on_the_last(self):
        for count in range(1, 21):
            slots, edges = page_slots(count), page_edges(count)
            self.assertEqual((len(slots), slots[-1], len(edges)), (count, 19, count + 1))
            self.assertTrue(all(b > a for a, b in zip(edges, edges[1:])))

    def test_name_lights_up_with_the_hit(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "a.png")
            person(.5, .4).save(path)
            render, ctx = create_renderer([path], "夜航", 320, False, True)
            before, hit, later = (np.frombuffer(render(HIT + d), np.uint8).mean() for d in (-.05, .02, 1))
            self.assertEqual(ctx.error, "GL_NO_ERROR")
            ctx.release()
        self.assertGreater(hit, before * 1.3)
        self.assertGreater(hit, later * 1.2)


if __name__ == "__main__":
    unittest.main()
