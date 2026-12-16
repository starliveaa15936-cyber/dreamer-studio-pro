import io
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from core.video_reader import guard_reader


class Beta2Tests(unittest.TestCase):
    def test_sparse_full_song_retry(self):
        import lyrics_aligner as aligner

        row = {"start": 1, "end": 8, "text": "sample"}
        for level, window, expected in [(0.1, None, 2), (0, None, 1), (0.1, (1, 20), 1)]:
            audio = np.full(35 * 16000, level, dtype=np.float32)
            with self.subTest(level=level, window=window), patch.object(
                aligner, "load_audio_16k", return_value=audio
            ), patch.object(aligner, "_load_alignment_model"), patch.object(
                aligner, "_transcribe_gaps_with_model", side_effect=[([], "en"), ([row], "en")]
            ) as scan:
                result = aligner.detect_missing_lyrics("sample.wav", time_window=window)
                self.assertEqual(scan.call_count, expected)
                self.assertEqual(result["candidates"], [row] if expected == 2 else [])
                if expected == 2:
                    self.assertFalse(scan.call_args.kwargs["use_vad"])

    def test_exited_reader_closes_all_pipes(self):
        class Reader:
            __module__ = "moviepy.video.io.ffmpeg_reader"

            def close(self):
                self.proc = None

        reader = Reader()
        pipes = [io.BytesIO() for _ in range(3)]
        reader.proc = SimpleNamespace(stdin=pipes[0], stdout=pipes[1], stderr=pipes[2])
        guard_reader(SimpleNamespace(reader=reader))
        reader.close()
        reader.close()
        self.assertTrue(all(p.closed for p in pipes))
