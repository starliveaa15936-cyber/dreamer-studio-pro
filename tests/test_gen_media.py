import os
import socket
import tempfile
import threading
import unittest
from datetime import datetime
from unittest.mock import Mock, patch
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


KEY = "AIza" + "Q" * 35
MP4 = b"\0\0\0\x08ftypmoovmdat"  # Just enough to pass for a complete video.
VIDEO = {"status": "completed", "steps": [
    {"type": "model_output", "content": [{"type": "video", "data": base64.b64encode(MP4).decode()}]}]}


def gcloud(*args):
    """What the Google Cloud CLI prints for a project that is set up correctly."""
    if args[0] == "billing":
        return json.dumps({"billingEnabled": True, "billingAccountName": CFG["account"]})
    if args[0] == "auth":
        return "cloud-token"
    if args[2] == "list":
        return json.dumps([{"name": "projects/1/locations/global/keys/a", "displayName": "Gemini API Key",
                            "restrictions": {"apiTargets": [{"service": "generativelanguage.googleapis.com"}]}}])
    return KEY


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
            for _ in range(2):  # The first one may be on the bill, which leaves no room for a second.
                with self.assertRaises(g.Problem):
                    self.lib.run(j, 0.08, 1, True)
            req.assert_called_once()
            self.assertEqual(self.lib.total(), 0.0561)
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
            self.assertEqual(self.lib.total(), 0.1458)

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
        steps = [{"type": "model_output", "content": [{"type": "video", "data": data}]}]
        with patch.object(g, "connect"), patch.object(g.time, "sleep"), patch.object(g, "request") as req:
            req.side_effect = [
                {"steps": steps},
                {"id": "op1", "status": "in_progress"},
                {"id": "op1", "status": "in_progress"},
                g.Problem("offline"),
                {"id": "op1", "status": "completed", "steps": steps},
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
            self.assertEqual(self.lib.total(), 0.7)
            self.assertEqual(sum(len(c.args) == 3 for c in req.call_args_list), 2)  # Each video was ordered once.

    def google(self, run, *replies):
        """Run it with these replies from Google. Returns the result and [(method, address, headers, body)]."""
        calls, replies = [], list(replies)

        def answer(method, url, headers, json, **more):
            self.assertFalse(more["allow_redirects"])
            calls.append((method, url, headers, json))
            return Mock(status_code=200, json=lambda reply=replies.pop(0): reply)

        with patch.object(g, "cloud", side_effect=gcloud), patch.object(g.time, "sleep"), patch.object(
            g.requests, "request", side_effect=answer
        ):
            result = run()
        self.assertEqual(replies, [])
        return result, calls

    def test_addresses_and_bodies(self):
        """Written out as Google documents them, because the program's own constants would prove nothing."""
        gemini, cloud = "https://generativelanguage.googleapis.com/v1beta/", "https://aiplatform.googleapis.com/"
        publisher = "publishers/google/models/gemini-"
        by_key = {"x-goog-api-key": KEY}
        by_token = {"Authorization": "Bearer cloud-token", "x-goog-user-project": "vertex-test"}
        name = {"name": "found"}
        draw = {"contents": [{"role": "user", "parts": [{"text": "海浪"}]}],
                "generationConfig": {"responseModalities": ["IMAGE"],
                                     "imageConfig": {"aspectRatio": "16:9", "imageSize": "1K"}}}
        for provider, key, headers, found, sent in (
            ("studio", KEY, by_key, gemini + "models/gemini-nano-banana-3",
             gemini + "models/gemini-nano-banana-3:generateContent"),
            ("studio", None, by_key, gemini + "models/gemini-nano-banana-3",
             gemini + "models/gemini-nano-banana-3:generateContent"),
            ("vertex", None, by_token, cloud + "v1/" + publisher + "nano-banana-3",
             cloud + "v1/projects/vertex-test/locations/global/" + publisher + "nano-banana-3:generateContent"),
        ):
            job, args = g.Job(provider, "海浪"), dict(confirmed=True, personal_key=key)
            for run in (lambda: self.lib.run(job, 9, 9, **args), lambda: self.lib.run_all([job], 9, 9, **args)):
                _, calls = self.google(run, name, picture())
                self.assertEqual(calls, [("GET", found, headers, None), ("POST", sent, headers, draw)])

        path, calls = self.google(
            lambda: self.lib.run(g.Job("studio", "海浪", seconds=4), 9, 9, True, personal_key=KEY), name, VIDEO)
        self.assertEqual(Path(path).read_bytes(), MP4)
        self.assertEqual(calls, [
            ("GET", gemini + "models/gemini-omni-1.2-flash", by_key, None),
            ("POST", gemini + "interactions", by_key, {
                "model": "gemini-omni-1.2-flash", "input": "海浪",
                "response_format": {"type": "video", "duration": "4s", "aspect_ratio": "16:9"}})])

        interactions = cloud + "v1beta1/projects/vertex-test/locations/global/interactions"
        path, calls = self.google(lambda: self.lib.run(g.Job("vertex", "海浪", "9:16", seconds=8), 9, 9, True), name,
                                  {"id": "v1_a/b", "status": "in_progress"}, {"status": "queued"}, VIDEO)
        self.assertEqual(Path(path).read_bytes(), MP4)
        self.assertEqual(calls, [
            ("GET", cloud + "v1/" + publisher + "omni-1.2-flash", by_token, None),
            ("POST", interactions, by_token, {
                "model": "gemini-omni-1.2-flash", "background": True, "input": [{"type": "text", "text": "海浪"}],
                "response_format": [{"type": "video", "delivery": "inline", "aspect_ratio": "9:16",
                                     "resolution": "720p", "duration": "8s"}],
                "generation_config": {"video_config": {"task": "text_to_video"}}}),
            *[("GET", interactions + "/v1_a%2Fb", by_token, None)] * 2])
        self.assertNotIn(KEY, "\n".join(self.lib.db.iterdump()))

    def test_video_started_before_the_move_to_omni(self):
        """A record of the previous version: its model, its address and fewer fields."""
        veo, project = "veo-3.1-fast-generate-001", "projects/vertex-test/locations/us-central1/"
        operation = project + f"publishers/google/models/{veo}/operations/7"
        spec = {"provider": "vertex", "prompt": "waves", "ratio": "16:9", "size": "1K", "seconds": 6}
        with self.lib.db:
            self.lib.db.execute("INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?,?,?)", (
                "old", datetime.now().isoformat(), "vertex-test", veo, json.dumps(spec), 0.6, "可續查", operation, "", ""))
        self.lib.reserve_all([g.Job("studio", "later")] * 120, "p", 99, 99, status="完成")
        before = self.lib.total()
        done = {"done": True, "response": {"videos": [{"bytesBase64Encoded": base64.b64encode(MP4).decode()}]}}
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtTest import QTest
        from PyQt6.QtWidgets import QApplication, QWidget
        from studio import gen_dialog as d
        global _app
        _app = QApplication.instance() or QApplication([])
        owner, added = QWidget(), []
        owner.import_paths = added.extend

        def resume():
            w = d.Generator(owner)
            w.show()
            last = w.history.count() - 1  # 120 pictures came after it, and it can still be reached.
            self.assertIn("vertex  ·  可續查\n影片  $0.600   waves", w.history.item(last).text())
            w.history.setCurrentRow(last)
            w.resume_btn.click()
            w.worker.wait()  # The stand-ins must outlive the thread, whatever the checks below find.
            for _ in range(300):
                QTest.qWait(10)
                if w.worker is None:
                    break
            self.assertEqual(len(added), 1, w.status.text())
            w.close()

        with patch.object(d, "Library", side_effect=lambda: g.Library(self.root)), patch.object(
            d, "profile", return_value=CFG
        ), patch.object(d, "QSettings"):
            _, calls = self.google(resume, {"name": veo}, {"name": operation}, done)
        host = "https://us-central1-aiplatform.googleapis.com/v1/"
        self.assertEqual([(method, url, body) for method, url, _, body in calls], [
            ("GET", host + "publishers/google/models/" + veo, None),
            *[("POST", host + project + f"publishers/google/models/{veo}:fetchPredictOperation",
               {"operationName": operation})] * 2])
        self.assertEqual(Path(added[0]).read_bytes(), MP4)
        status, = self.lib.db.execute("SELECT status FROM jobs WHERE id='old'").fetchone()
        self.assertEqual((status, self.lib.total()), ("完成", before))

    def test_reference_pictures(self):
        photo = str(self.root / "photo.jpg")
        exif = Image.Exif()
        exif[0x0112] = 6  # Taken with the camera on its side.
        exif.get_ifd(0x8825)[1] = "N"  # Where it was taken.
        Image.new("RGB", (3000, 1500), "red").save(photo, exif=exif, comment=b"our house")
        with Image.open(photo) as image:
            self.assertTrue(image.getexif().get_ifd(0x8825) and image.info["comment"])
        job = g.Job("studio", "海浪", refs=[photo])
        self.assertEqual(job.estimate, 0.0578)
        _, calls = self.google(lambda: self.lib.run(job, 1, 1, True, personal_key=KEY), {"name": "found"}, picture())
        text, sent = calls[1][3]["contents"][0]["parts"]
        self.assertEqual((text, sent["inlineData"]["mimeType"]), ({"text": "海浪"}, "image/jpeg"))
        with Image.open(io.BytesIO(base64.b64decode(sent["inlineData"]["data"]))) as image:
            self.assertEqual((image.format, image.size, dict(image.getexif())), ("JPEG", (512, 1024), {}))
            self.assertNotIn("comment", image.info)
        row = self.lib.recent()[0]
        self.assertEqual(self.lib.job(row), job)
        # An earlier version reads the same file and would stop at a field that it does not know.
        self.assertEqual(json.loads(row["spec"]), dict(provider="studio", prompt="海浪", ratio="16:9", size="1K", seconds=0))
        for wrong in (dict(refs=[photo] * 15), dict(refs=[photo], seconds=4)):
            with self.assertRaises(g.Problem):
                g.Job("studio", "海浪", **wrong)
        with self.assertRaisesRegex(g.Problem, "gone.png"):
            self.google(lambda: self.lib.run(g.Job("studio", "海浪", refs=["gone.png"]), 1, 1, True, personal_key=KEY))
        self.assertEqual(len(self.lib.recent()), 1)

    def test_real_cost_replaces_the_estimate(self):
        """The first numbers are those of the first real picture, drawn on 2026-12-25 with one reference picture."""
        real = {"promptTokenCount": 1181, "candidatesTokenCount": 1120, "thoughtsTokenCount": 2740,
                "candidatesTokensDetails": [{"modality": "IMAGE", "tokenCount": 1120}]}
        words = {"promptTokenCount": 1000, "candidatesTokenCount": 1320,
                 "candidatesTokensDetails": [{"modality": "TEXT", "tokenCount": 200}, *real["candidatesTokensDetails"]]}
        for usage, cost in ((real, 0.0559), (words, 0.0366), ({"promptTokenCount": 1181}, 0.0561), (None, 0.0561)):
            for batch in (False, True):
                with self.subTest(usage=usage, batch=batch):
                    before, job = self.lib.total(), g.Job("studio", "海浪")
                    run = (lambda: self.lib.run_all([job], 9, 9, True, personal_key=KEY)) if batch else (
                        lambda: self.lib.run(job, 9, 9, True, personal_key=KEY))
                    self.google(run, {"name": "found"}, picture() | {"usageMetadata": usage})
                    self.assertEqual(self.lib.recent()[0]["status"], "完成")
                    self.assertAlmostEqual(self.lib.total() - before, cost, 6)

    def test_what_may_be_on_the_bill(self):
        """Real sockets, because the difference lies in what the network libraries raise."""
        job = g.Job("studio", "海浪")

        def attempt():
            with patch.dict(os.environ, NO_PROXY="*"), patch.object(g, "connect_personal", return_value={
                "x-goog-api-key": KEY
            }), self.assertRaises(g.Problem) as caught:
                self.lib.run(job, 1, 1, True, personal_key=KEY)
            self.assertNotIn(KEY, str(caught.exception))
            return self.lib.recent()[0]["status"], self.lib.total()

        def answer(server, reply):
            with server.accept()[0] as line, line.makefile("rb") as request:
                size = 0
                while header := request.readline().strip().lower():
                    if header.startswith(b"content-length:"):
                        size = int(header.split(b":")[1])
                request.read(size)  # Hanging up with unread data would reset the line and lose the reply.
                line.sendall(reply)

        with socket.create_server(("127.0.0.1", 0)) as server, patch.object(
            g, "STUDIO", "http://127.0.0.1:%d" % server.getsockname()[1]
        ):
            for reply, status, total in (
                (b"HTTP/1.1 503 Busy\r\nContent-Length: 0\r\n\r\n", "未計費", 0),
                (b"HTTP/1.1 429 Slow down\r\nContent-Length: 0\r\n\r\n", "未計費", 0),
                (b"HTTP/1.1 402 Pay\r\nContent-Length: 0\r\n\r\n", "付款遭拒", 0),
                (b"", "待核帳", 0.0561),  # The line went dead after the request was sent.
            ):
                with self.subTest(reply=reply[:12]):
                    thread = threading.Thread(target=answer, args=(server, reply))
                    thread.start()
                    self.assertEqual(attempt(), (status, total))
                    thread.join()
            server.close()
            self.assertEqual(attempt(), ("未計費", 0.0561))  # Nobody answered, so nothing was sent.

    def test_answers_without_a_picture(self):
        job = g.Job("studio", "海浪")
        sketch = {"thought": True, "inlineData": {"data": base64.b64encode(b"sketch").decode()}}
        for reply, reason in (
            ({"promptFeedback": {"blockReason": "PROHIBITED_CONTENT"}}, "（PROHIBITED_CONTENT）"),
            ({"candidates": [{"finishReason": "IMAGE_SAFETY"}]}, "（IMAGE_SAFETY）"),
            ({"candidates": [{"finishReason": "STOP", "content": {"parts": [sketch, {"text": "no"}]}}]}, "圖片，"),
        ):
            with self.subTest(reason), self.assertRaisesRegex(g.Problem, reason):
                g.unpack(job, reply)
        answer = picture()
        answer["candidates"][0]["content"]["parts"].insert(0, sketch)
        self.assertEqual(g.unpack(job, answer), g.unpack(job, picture()))
        with self.assertRaisesRegex(g.Problem, "影片（CONTENT_BLOCKED）"):
            g.unpack(g.Job("vertex", "海浪", seconds=4), {"status": "failed", "errors": [{"code": "CONTENT_BLOCKED"}]})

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
