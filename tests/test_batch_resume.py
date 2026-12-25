"""What a second batch run may leave alone, and what it has to make again."""

import json
import os
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

import cli
from core.audio_io import get_ffmpeg_exe
from core.render_engine import plays_to_the_end
from tests.test_batch_rules import TEXT, BatchCase, heard

MAIN, SHORT = "歌_MV.mp4", "歌_MV_shorts.mp4"
EVERYTHING, NOTHING = [MAIN, SHORT], []


def video(path, *, sound=True, seconds=4):
    """A real clip that starts with its index, as the finished videos do."""
    silence = ["-f", "lavfi", "-i", "sine=440", "-c:a", "aac"] if sound else []
    subprocess.run([get_ffmpeg_exe(), "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=s=160x90:r=10", *silence, "-t", str(seconds),
                    "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(path)], check=True)


class ResumeCase(BatchCase):
    def setUp(self):
        super().setUp()
        self.tone("in/歌.wav")
        (self.dir / "in/歌.txt").write_text(TEXT, encoding="utf-8")
        self.picture("in/歌.png", "red")
        self.short_bg, self.logo = self.picture("short.png", "red"), self.picture("logo.png", "red")
        self.preset = self.dir / "p.json"
        self.preset.write_text(json.dumps({"wave_color": "solar_gold", "short_visual_path": str(self.short_bg),
                                           "watermark_path": str(self.logo)}), encoding="utf-8")
        self.main, self.short = self.dir / "out" / MAIN, self.dir / "out" / SHORT

    def picture(self, name, color):
        path = self.dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (320, 180), color).save(path)
        return path

    def run_again(self, *flags, code=0):
        self.assertEqual(self.batch(heard(), "--short", "--preset", str(self.preset), *flags), code)
        made = [Path(call["output_path"]).name for call in self.renders]
        self.assertEqual(bool(self.asked), bool(made))  # Nothing is aligned unless a video is made.
        return made


class BrokenVideoTests(ResumeCase):
    def test_a_broken_video_is_made_again(self):
        self.assertEqual(self.run_again(), EVERYTHING)
        self.assertEqual(self.run_again(), NOTHING)
        for path in (self.main, self.short):
            for broken in (b"", b"not a video"):
                with self.subTest(path.name, broken=broken):
                    path.write_bytes(broken)
                    self.assertEqual(self.run_again(), EVERYTHING)
                    self.assertEqual(self.run_again(), NOTHING)

    def test_zeros_after_a_power_cut(self):
        self.run_again()
        st = self.main.stat()
        self.main.write_bytes(bytes(st.st_size))
        os.utime(self.main, ns=(st.st_atime_ns, st.st_mtime_ns))
        self.assertEqual(self.run_again(), EVERYTHING)

    def test_a_video_exported_again_in_the_studio_is_kept(self):
        self.run_again()
        for path in (self.main, self.short):
            video(path)
        theirs = self.main.read_bytes()
        self.assertEqual(self.run_again(), NOTHING)
        self.assertEqual(self.main.read_bytes(), theirs)
        self.main.write_bytes(theirs[: len(theirs) * 9 // 10])
        self.assertEqual(self.run_again(), EVERYTHING)

    def test_plays_to_the_end(self):
        path = self.dir / "a.mp4"
        video(path)
        whole = path.read_bytes()
        self.assertTrue(plays_to_the_end(str(path)))
        for part in (.99, .5):
            path.write_bytes(whole[: int(len(whole) * part)])
            self.assertFalse(plays_to_the_end(str(path)))
        video(path, sound=False)
        self.assertFalse(plays_to_the_end(str(path)))
        with mock.patch("core.render_engine.subprocess.run", side_effect=subprocess.TimeoutExpired("ffmpeg", 60)):
            self.assertTrue(plays_to_the_end(str(path)))  # Not checked is not the same as broken.


class ChangedFileTests(ResumeCase):
    def test_new_content_under_the_same_name(self):
        self.run_again()
        for path in (self.short_bg, self.logo):
            with self.subTest(path.name):
                Image.new("RGB", (200, 300), "blue").save(path)
                self.assertEqual(self.run_again(), EVERYTHING)
                self.assertEqual(self.run_again(), NOTHING)

    def test_a_file_that_was_missing_at_first(self):
        self.logo.unlink()
        self.run_again()
        os.utime(self.picture("logo.png", "blue"), (1, 1))  # Copied from somewhere, with its old date.
        self.assertEqual(self.run_again(), EVERYTHING)

    def ledger_of_the_previous_version(self):
        """Its fingerprint left out the files named in the settings."""
        real = cli.compute_job_fingerprint
        with mock.patch("cli.compute_job_fingerprint", lambda **kw: real(**{**kw, "pictures": ()})):
            self.run_again("--force")
        path = self.dir / "out/batch_manifest.json"
        doc = json.loads(path.read_text(encoding="utf-8"))
        for name in ("clip_marks", "thumbnail_recipe"):
            del doc["items"]["歌"][name]
        path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        video(self.short)

    def test_songs_of_the_previous_version(self):
        self.ledger_of_the_previous_version()
        self.assertEqual(self.run_again(), NOTHING)
        self.assertEqual(self.run_again(), NOTHING)
        self.ledger_of_the_previous_version()
        self.picture("short.png", "green")
        later = self.main.stat().st_mtime + 5
        os.utime(self.short_bg, (later, later))
        self.assertEqual(self.run_again(), EVERYTHING)


class MissingThumbnailTests(ResumeCase):
    def test_only_the_thumbnail_is_made(self):
        self.run_again()
        entry = self.entry()
        self.assertIsNone(entry["thumbnail"])
        self.assertEqual(self.run_again("--thumb"), NOTHING)  # Asked for later.
        self.assertIn("只補做縮圖", self.said)
        entry = self.entry()
        first = {key: Path(entry[key]).read_bytes() for key in ("thumbnail", "short_thumbnail")}
        for key, data in first.items():
            with self.subTest(key):
                Path(entry[key]).unlink()
                self.assertEqual(self.run_again("--thumb"), NOTHING)
                self.assertEqual(Path(entry[key]).read_bytes(), data)
        self.assertEqual(self.run_again("--thumb"), NOTHING)
        self.assertNotIn("只補做縮圖", self.said)

    def test_it_looks_like_the_one_made_with_the_video(self):
        self.run_again("--thumb", "--auto-theme")
        path = Path(self.entry()["thumbnail"])
        data = path.read_bytes()
        path.unlink()
        self.assertEqual(self.run_again("--thumb", "--auto-theme"), NOTHING)
        self.assertEqual(path.read_bytes(), data)

    def test_a_failure_does_not_touch_the_video(self):
        self.run_again()
        before = self.main.read_bytes()
        with mock.patch("cli.generate_youtube_thumbnail", side_effect=OSError("disk full")):
            self.assertEqual(self.run_again("--thumb"), NOTHING)
        self.assertIn("縮圖沒有補成功", self.errors)
        self.assertEqual(self.main.read_bytes(), before)
        self.assertEqual(self.run_again("--thumb"), NOTHING)
        self.assertTrue(Path(self.entry()["thumbnail"]).is_file())


if __name__ == "__main__":
    unittest.main()
