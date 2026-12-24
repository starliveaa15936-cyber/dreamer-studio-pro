import threading
import unittest
from unittest.mock import Mock, patch

import numpy as np

from core.cinematic.anime import IMPACTS, timeline
from core.cinematic.op_beats import SR, detect_attacks, music_clock, sync_clock
from core.cinematic.prelude import style_options


class OpeningBeatTests(unittest.TestCase):
    def test_detects_kicks_and_changes_with_tempo(self):
        time = np.arange(SR * 14) / SR
        for period in (.4, .625):
            phase = (time - .18) % period
            samples = np.sin(2 * np.pi * 80 * phase) * np.exp(-phase * 30)
            peaks = detect_attacks(samples)
            hits = np.array([sec for sec, _ in peaks])
            self.assertAlmostEqual(np.median(np.diff(hits)), period, delta=.012)
            self.assertLess(max(abs(hits - (.18 + np.arange(len(hits)) * period))), .018)
            for style in ("op1", "op2"):
                for fps in (24, 30, 60):
                    initial = timeline(14 * fps, fps)
                    clock, matches = sync_clock(initial, fps, style, peaks, IMPACTS)
                    self.assertEqual(len(initial), len(clock))
                    self.assertEqual((clock[0], clock[-1]), (initial[0], initial[-1]))
                    self.assertTrue(np.all(np.diff(clock) > 0))
                    self.assertGreater(len(matches), 8)
                    self.assertFalse(np.array_equal(clock, initial))
                    for cue, frame, sec in matches:
                        self.assertEqual(np.searchsorted(clock, cue), frame)
                        self.assertLessEqual(abs(frame - sec * fps), .5)

    def test_no_rhythm_preserves_camera(self):
        time = np.arange(SR * 4) / SR
        for samples in (np.zeros_like(time), np.sin(time * 2 * np.pi * 220),
                        np.random.default_rng(777).normal(size=len(time))):
            self.assertFalse(detect_attacks(samples))
        clock = timeline(300, 30)
        self.assertIs(sync_clock(clock, 30, "op2", [], IMPACTS)[0], clock)
        with patch("core.cinematic.op_beats.load_audio_pcm", side_effect=RuntimeError), \
                self.assertLogs("core.cinematic.op_beats", "WARNING"):
            self.assertIs(music_clock(clock, 30, "op1", IMPACTS, "missing", 0, Mock(), None), clock)

    def test_clip_origin_and_cancel(self):
        self.assertEqual(style_options({}, "source", 5), {"style": "classic", "audio": "source", "start": 5})
        options = style_options({"prelude_style": "op2"}, "source", 5)
        self.assertEqual(options.pop("marks"), {})  # For the camera, not the clock.
        with patch("core.cinematic.op_beats.load_audio_pcm", return_value=np.zeros(SR)) as decode:
            music_clock(timeline(180, 30), 30, impacts=IMPACTS, report=Mock(), cancel=None, **options)
            decode.assert_called_once_with("source", SR, start=5, duration=6)
            stopped = threading.Event()
            stopped.set()
            with self.assertRaises(InterruptedError):
                music_clock(timeline(180, 30), 30, impacts=IMPACTS, report=Mock(), cancel=stopped, **options)
            self.assertEqual(decode.call_count, 1)

    def test_short_titles_stay_visible(self):
        clock = timeline(48, 24)
        with patch("core.cinematic.op_beats.load_audio_pcm") as decode:
            self.assertIs(music_clock(clock, 24, "op2", IMPACTS, "source", 0, Mock(), None), clock)
            decode.assert_not_called()
