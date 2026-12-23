import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

import lyrics_aligner as la


class AlignmentWindows(unittest.TestCase):
    def align_across_boundary(self, next_start):
        # The ASR estimate for line six ends at 12.0, but refinement
        # finds that its last syllable actually continues until 12.6.
        audio = np.arange(22 * 16000, dtype=np.float32)
        anchors = [
            dict(text=f"line {i}", start=2 * i, end=2 * i + 2, words=[])
            for i in range(6)
        ]
        anchors.append(dict(text="last line", start=next_start, end=next_start + 2, words=[]))
        windows = []

        def align(samples, text, **kwargs):
            if "progress_callback" in kwargs:
                return SimpleNamespace(segments=[])
            windows.append(int(samples[0]) / 16000)
            segments = []
            for i, lyric in enumerate(text.splitlines()):
                end = 12.6 if i == 5 else 2 * i + 2
                word = SimpleNamespace(word=lyric, start=2 * i, end=end)
                segments.append(SimpleNamespace(start=word.start, end=end, words=[word]))
            return SimpleNamespace(segments=segments)

        model = Mock(align=align)
        with patch.object(la, "load_audio_16k", return_value=audio), \
                patch.object(la, "_load_alignment_model", return_value=model), \
                patch.object(la, "_recover_tail_with_asr_anchors", return_value=(anchors, [])):
            result = la.align_lyrics("test.wav", "\n".join(r["text"] for r in anchors))
        self.assertTrue(result["recovered"])
        return windows, result["lines"]

    def test_seventh_line_cannot_reuse_sixth_lines_audio(self):
        windows, rows = self.align_across_boundary(13)
        self.assertEqual(windows, [0, 12.6])
        self.assertEqual(rows[5]["end"], 12.6)
        self.assertEqual(rows[6]["start"], 12.6)
        self.assertEqual(rows[6]["words"][0]["start"], 12.6)

    def test_instrumental_gap_keeps_context_for_soft_attack(self):
        windows, rows = self.align_across_boundary(18)
        self.assertEqual(windows, [0, 16.8])
        self.assertGreater(rows[6]["start"], rows[5]["end"])

    def test_shared_onsets_and_trailing_punctuation_stay_inside_line(self):
        words = [
            dict(word="夜", start=1, end=1.02),
            dict(word="色", start=1, end=1.4),
            dict(word="微", start=1.4, end=1.7),
            dict(word="涼", start=1.7, end=2),
            dict(word="……", start=2, end=2.02),
        ]
        row = dict(start=1, end=2, words=words)
        la._fit_word_times([row])
        self.assertEqual((row["start"], row["end"]), (1, 2))
        self.assertEqual(words[1]["start"], 1.2)
        self.assertEqual(words[2], dict(word="微", start=1.4, end=1.7))
        self.assertTrue(all(1 <= w["start"] < w["end"] <= 2 for w in words))
        self.assertTrue(all(a["end"] <= b["start"] for a, b in zip(words, words[1:])))
