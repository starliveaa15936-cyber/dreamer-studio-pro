import os
import tempfile
import unittest
from unittest.mock import patch
import json
import io
from pathlib import Path
import base64
from PIL import Image
from core import gen_media as g

CFG = dict(
    account="billingAccounts/ABC-123", studio="studio-test", vertex="vertex-test"
)


def picture():
    buf = io.BytesIO()
    Image.new("RGB", (64, 36), "blue").save(buf, "PNG")
    return {
        "candidates": [
            {
                "content": {
                    "parts": [
                        {
                            "inlineData": {
                                "data": base64.b64encode(buf.getvalue()).decode()
                            }
                        }
                    ]
                }
            }
        ]
    }


class Generation(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / "projects.json").write_text(json.dumps(CFG))
        self.lib = g.Library(self.root)
        self.addCleanup(self.lib.db.close)

    def test_reject(self):
        for provider, prompt in [
            ("flow", "abc"),
            ("studio", " "),
            ("vertex", "a" * 4001),
        ]:
            with self.assertRaises(g.Problem):
                g.Job(provider, prompt)
        with self.assertRaises(g.Problem):
            g.Job("studio", "abc", "1:1", seconds=4)

    def test_billing_mismatch(self):
        with patch.object(
            g,
            "cloud",
            return_value='{"billingEnabled":true,"billingAccountName":"wrong"}',
        ), patch.object(g, "request") as req:
            with self.assertRaises(g.Problem):
                self.lib.run(g.Job("studio", "flower"), 1, 1, True)
            req.assert_not_called()

    def test_budget(self):
        j = g.Job("vertex", "雲")
        with patch.object(g, "connect"), patch.object(g, "request") as req:
            for args in [(1, 1, False), (0.01, 1, True), (1, 0, True)]:
                with self.assertRaises(g.Problem):
                    self.lib.run(j, *args)
            req.assert_not_called()
            req.side_effect = g.Problem("timeout")
            with self.assertRaises(g.Problem):
                self.lib.run(j, 0.1, 1, True)
            with self.assertRaises(g.Problem):
                self.lib.run(j, 0.1, 1, True)
            req.assert_called_once()
            self.assertEqual(self.lib.total(), 0.067)
            self.assertEqual(self.lib.recent()[0]["status"], "待核帳")

    def test_images(self):
        with patch.object(g, "connect"), patch.object(
            g, "request", return_value=picture()
        ) as req:
            for p in ("studio", "vertex"):
                j = g.Job(p, "海浪", "9:16", "2K")
                path = self.lib.run(j, 1, 1, True)
                with Image.open(path) as img:
                    self.assertEqual(img.getpixel((0, 0)), (0, 0, 255))
                url, _, body = req.call_args.args
                self.assertIn("generateContent", url)
                self.assertEqual(body["contents"][0]["parts"][0]["text"], "海浪")
                self.assertEqual(
                    body["generationConfig"]["imageConfig"]["imageSize"], "2K"
                )
            self.assertEqual(self.lib.total(), 0.202)

    def test_video_and_resume(self):
        import imageio_ffmpeg as ff

        src = self.root / "test.mp4"
        g.subprocess.run(
            [
                ff.get_ffmpeg_exe(),
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=blue:s=64x36:d=1",
                "-c:v",
                "libx264",
                str(src),
            ],
            check=True,
        )
        data = base64.b64encode(src.read_bytes()).decode()
        with patch.object(g, "connect"), patch.object(g, "request") as req:
            req.side_effect = [
                {
                    "steps": [
                        {
                            "type": "model_output",
                            "content": [{"type": "video", "data": data}],
                        }
                    ]
                },
                {"name": "op1"},
                g.Problem("offline"),
                {"done": True, "response": {"videos": [{"bytesBase64Encoded": data}]}},
            ]
            j = g.Job("studio", "waves", seconds=4)
            self.assertEqual(
                Path(self.lib.run(j, 1, 1, True)).read_bytes(), src.read_bytes()
            )
            self.assertEqual(req.call_args.args[2]["response_format"]["duration"], "4s")
            j = g.Job("vertex", "waves", seconds=6)
            with self.assertRaises(g.Problem):
                self.lib.run(j, 1, 1, True)
            row = self.lib.recent()[0]
            self.assertEqual(row["operation"], "op1")
            path = self.lib.run(j, 0, 0, resume=row["id"])
            self.assertEqual(Path(path).read_bytes(), src.read_bytes())
            self.assertEqual(self.lib.total(), 0.88)
            self.assertEqual(
                sum("predictLongRunning" in c.args[0] for c in req.call_args_list), 1
            )

    def test_personal_api(self):
        from unittest.mock import Mock
        key = "AIza" + "Q" * 35
        (self.root / "projects.json").unlink()
        job = g.Job("studio", "sunrise")
        with patch.object(g, "profile", side_effect=AssertionError), patch.object(
            g, "connect", side_effect=AssertionError
        ), patch.object(g.requests, "request") as send:
            with self.assertRaises(g.Problem):
                g.Job("studio", key)
            for candidate, value in [(job, ""), (g.Job("vertex", "sunrise"), key)]:
                with self.assertRaises(g.Problem):
                    self.lib.run(candidate, 1, 1, True, personal_key=value)
            send.assert_not_called()
            send.return_value = Mock(status_code=403)
            with self.assertRaisesRegex(g.Problem, "403"):
                self.lib.run(job, 1, 1, True, personal_key=key)
            self.assertEqual(send.call_count, 1)
            send.reset_mock()
            send.side_effect = [Mock(status_code=200, json=lambda: {"name": job.model}),
                                Mock(status_code=200, json=picture)]
            path = self.lib.run(job, 1, 1, True, personal_key=key)
            self.assertTrue(Path(path).is_file())
            self.assertEqual([c.args[0] for c in send.call_args_list], ["GET", "POST"])
            for c in send.call_args_list:
                self.assertEqual(c.kwargs["headers"]["x-goog-api-key"], key)
                self.assertFalse(c.kwargs["allow_redirects"])
                self.assertNotIn(key, str((c.args, c.kwargs["json"])))
            self.assertNotIn(key, str(list(self.lib.db.iterdump())))

    @unittest.skipUnless(os.name == "nt", "Windows DPAPI")
    def test_personal_key_ui(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication, QWidget, QMessageBox, QLineEdit
        from studio import gen_dialog as d
        global _app
        _app = QApplication.instance() or QApplication([])
        owner = QWidget()
        key = "AIza" + "Q" * 35
        with patch.dict(os.environ, DREAMER_CONFIG_DIR=str(self.root)), patch.object(
            d, "Library", return_value=self.lib
        ), patch.object(d, "profile", side_effect=g.Problem("missing")), patch.object(
            d, "QSettings"
        ), patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            w = d.Generator(owner)
            self.assertEqual(w.provider.currentIndex(), 2)
            self.assertEqual(w.key_input.echoMode(), QLineEdit.EchoMode.Password)
            w.key_input.setText(key)
            self.assertFalse(d.load_gemini_api_key_secret(encrypted_only=True))
            w.save_key()
            self.assertTrue(w.has_saved_key)
            self.assertNotIn(key.encode(), (self.root / "dreamer_secrets.json").read_bytes())
            w.provider.setCurrentIndex(0)
            self.assertFalse(w.key_input.text())
            w.provider.setCurrentIndex(2)
            self.assertEqual(w.key_input.text(), key)
            w.forget_key()
            w.restore_key()
            self.assertFalse(w.key_input.text())
            w.close()

    def test_personal_generation_window(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication, QWidget
        from PyQt6.QtTest import QTest
        from studio import gen_dialog as d
        global _app
        _app = QApplication.instance() or QApplication([])
        owner = QWidget()
        added = []
        owner.import_paths = added.extend
        with patch.dict(os.environ, DREAMER_CONFIG_DIR=str(self.root)), patch.object(
            d, "Library", side_effect=lambda: g.Library(self.root)
        ), patch.object(d, "profile", side_effect=g.Problem("missing")), patch.object(
            d, "QSettings"
        ), patch.object(g, "request", side_effect=[{"name":"test"}, {"name":"test"}, picture()]) as send:
            w = d.Generator(owner)
            w.show()
            w.key_input.setText("AIza" + "Q" * 35)
            for check in (True, False):
                if not check:
                    w.prompt.setPlainText("sunrise")
                    w.limit.setValue(1)
                    w.available.setValue(0.1)
                    w.confirm.setChecked(True)
                w.start(check=check)
                for _ in range(300):
                    QTest.qWait(10)
                    if w.worker is None:
                        break
                self.assertIsNone(w.worker)
                self.assertEqual(send.call_count, 1 if check else 3, w.status.text())
            self.assertEqual(len(added), 1)
            self.assertTrue(Path(added[0]).is_file())
            self.assertEqual(w.available.value(), 0)
            w.close()
            self.assertFalse(w.key_input.text())

    def test_dialog(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication, QMessageBox
        from PyQt6.QtTest import QTest
        from studio import gen_dialog as d

        global _app
        _app = QApplication.instance() or QApplication([])
        from studio_app import DreamerStudioWindow
        from PyQt6 import sip

        win = DreamerStudioWindow(prompt_session=False)
        win.save_session_state = win.save_last_config = lambda: None
        self.addCleanup(sip.delete, win)
        self.addCleanup(win.close)
        self.addCleanup(win.media_bin.pool.waitForDone)
        win.load_session_state({"media_paths": []})
        win.ent_visual.clear()
        win.audio_duration = 60
        shelf = win.media_bin
        library = g.Library
        with patch.object(
            d, "Library", side_effect=lambda: library(self.root)
        ), patch.object(d, "profile", return_value=CFG), patch.object(
            g, "connect"
        ), patch.object(
            g, "request", return_value=picture()
        ), patch.object(
            d, "QSettings"
        ):
            w = d.Generator(shelf)
            self.addCleanup(w.lib.db.close)
            w.show()
            self.assertEqual(w.spec(True).seconds, 0)
            w.prompt.setPlainText("日出")
            w.limit.setValue(1)
            w.kind.setCurrentIndex(1)
            w.confirm.setChecked(True)
            w.available.setValue(1)
            with patch.object(
                QMessageBox, "question", return_value=QMessageBox.StandardButton.No
            ):
                w.start()
                self.assertIsNone(w.worker)
            w.kind.setCurrentIndex(0)
            self.assertFalse(w.confirm.isChecked())
            w.confirm.setChecked(True)
            w.start()
            for _ in range(200):
                QTest.qWait(10)
                if not w.worker:
                    break
            generated = self.lib.recent()[0]["path"]
            self.assertIn(generated, shelf.paths, w.status.text())
            w.history.setCurrentRow(0)
            w.prompt.clear()
            w.reuse()
            self.assertEqual(w.prompt.toPlainText(), "日出")
            w.close()
            for t in [0, 10, 20]:
                win.place_media(generated, t)
            self.assertEqual(sum(not s.get("fill") for s in win.storyboard_items), 3)
            self.assertTrue(win.storyboard_items[-1].get("fill"))

    def test_backdrop_cache_isolation(self):
        from core.remotion_preview import _make_blurred_backdrop
        from PIL import Image
        src = Image.new("RGB", (128, 128), "red")
        original = _make_blurred_backdrop(src, 96, 96, 1)
        expected = original.tobytes()
        original.paste("blue", (0, 0, 96, 96))
        self.assertEqual(_make_blurred_backdrop(src, 96, 96, 1).tobytes(), expected)
        src.paste("green", (0, 0, 128, 128))
        self.assertNotEqual(_make_blurred_backdrop(src, 96, 96, 1).tobytes(), expected)
