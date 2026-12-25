import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

import lyrics_aligner as la


def line(start, end, first_end):
    return dict(start=start, end=end, text="當窗", words=[
        dict(word="當", start=start, end=first_end),
        dict(word="窗", start=first_end, end=end),
    ])


class VocalStarts(unittest.TestCase):
    def setUp(self):
        self.voice = np.zeros(20 * 16000, dtype=np.float32)

    def sing(self, a, b, amplitude=.15, frequency=255):
        part = self.voice[round(a * 16000):round(b * 16000)]
        part[:] = amplitude * np.sin(np.arange(len(part)) * frequency * 2 * np.pi / 16000)

    def test_breath_then_unvoiced_consonant(self):
        self.sing(3, 3.22, .05, 3300)
        self.sing(3.28, 3.43, .09, 2100)
        self.sing(3.43, 5)
        rows = [line(3, 5, 3.7)]
        self.assertEqual(la._refine_vocal_starts(rows, self.voice), [])
        self.assertAlmostEqual(rows[0]["start"], 3.28, delta=.02)

    def test_echo_during_long_token_and_repeated_check(self):
        self.sing(1, 6)
        self.sing(6, 6.35, .036, 1300)
        self.sing(6.35, 9, .08)
        rows = [line(4, 9, 7)]
        la._refine_vocal_starts(rows, self.voice)
        start = rows[0]["start"]
        self.assertAlmostEqual(start, 6.35, delta=.04)
        la._refine_vocal_starts(rows, self.voice)
        self.assertEqual(rows[0]["start"], start)

    def test_no_jump_to_next_word_or_across_window_boundary(self):
        self.sing(3, 4)
        self.sing(5, 6)
        rows = [line(4.4, 6, 4.8)]
        self.assertEqual(la._refine_vocal_starts(rows, self.voice, window_start=4), [1])
        self.assertEqual(rows[0]["start"], 4.4)

    def test_short_first_word_is_confirmed_only_by_a_close_entrance(self):
        self.sing(4.03, 6)
        for start, doubted in ((4.0, []), (3.8, []), (3.48, [1]), (2.5, [1])):
            rows = [line(start, 6, start + .04)]
            self.assertEqual(la._refine_vocal_starts(rows, self.voice), doubted, start)
            self.assertEqual(rows[0]["start"], start)

    def test_collapsed_line_recovered_with_next_line_after_vocalise(self):
        self.sing(4, 6)
        self.sing(11, 16)
        rows = [line(4, 6, 5), line(11, 16, 13)]
        for r in rows:
            r["unmatched"] = False
        rows[0]["words"] = [dict(start=4, end=4.02)] * 6
        model = Mock()
        def segment(a, b):
            word = SimpleNamespace(start=a, end=b, word="當窗")
            return SimpleNamespace(start=a, end=b, words=[word])
        model.align.return_value.segments = [segment(.55, 2.5), segment(2.6, 5.55)]
        confirmed = la._repair_phrase_pairs(rows, self.voice, model, "zh", None)
        self.assertEqual(confirmed, {1})
        self.assertAlmostEqual(rows[0]["start"], 11, delta=.02)
        self.assertLess(rows[0]["end"], rows[1]["start"])
        self.assertAlmostEqual(rows[1]["end"], 16, delta=.02)

    def test_early_late_and_interior_line(self):
        self.sing(4, 8)
        self.sing(14, 16)
        self.sing(2.4, 2.46)  # isolated click
        rows = [line(2, 6, 5), line(6.15, 8, 7), line(14.35, 16, 15)]
        la._refine_vocal_starts(rows, self.voice)
        for row, expected in zip(rows, [4, 6.15, 14]):
            self.assertAlmostEqual(row["start"], expected, delta=.04)
            self.assertEqual(row["words"][0]["start"], row["start"])
        self.assertEqual(rows[0]["words"][1]["start"], 5)

    def test_sustained_note_before_new_phrase(self):
        self.sing(5, 11)
        self.sing(11.45, 15)
        rows = [line(2, 4, 3), line(10, 15, 13)]
        la._refine_vocal_starts(rows, self.voice)
        self.assertAlmostEqual(rows[1]["start"], 11.45, delta=.04)

    def test_keep_long_note_and_uncertain_or_unmatched_lines(self):
        self.sing(2, 7)
        self.sing(16, 18)
        rows = [line(2, 7, 6), line(10, 12, 11), dict(line(15, 18, 17), _unmatched=True)]
        la._refine_vocal_starts(rows, self.voice)
        self.assertEqual([r["start"] for r in rows], [2, 10, 15])

    def test_single_uses_separated_audio_and_absolute_times(self):
        self.sing(8, 10)
        model = Mock()
        word = SimpleNamespace(start=2, end=5, word="當")
        model.align.return_value.segments = [SimpleNamespace(start=2, end=5, words=[word])]
        with patch.object(la, "separate_vocals_demucs", return_value=self.voice), \
                patch.object(la, "_load_alignment_model", return_value=model), \
                patch.object(la, "load_audio_16k") as mixed:
            r = la.realign_single_line("song.wav", "當", 5, 11, vocal_separation=True)
        mixed.assert_not_called()
        self.assertFalse(model.align.call_args.kwargs["only_voice_freq"])
        self.assertAlmostEqual(r["start"], 8, delta=.04)
        self.assertEqual(r["words"][0]["start"], r["start"])
