"""The upload page and the confirmation page, against the stand-in server (fake_youtube.py)."""

import os
import sys
import threading
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).parent))

from PyQt6.QtCore import QDateTime, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QDialog, QLabel, QPlainTextEdit

from core import youtube_upload as y
from test_youtube_upload import Case

_app = QApplication.instance() or QApplication([])
LYRICS = "[00:12.50]雨中的月台\n[00:42.00]我在這裡等你"
WIDE = {"has_video": True, "duration": 213.0, "width": 1920, "height": 1080}
TALL = {"has_video": True, "duration": 33.0, "width": 1080, "height": 1920}


class PageCase(Case):
    def setUp(self):
        super().setUp()
        import studio.youtube_upload_page as page
        self.page_module, real = page, y.Uploader

        def uploader(service=None, report=None):  # Never the real YouTube.
            up = real(self.youtube.service, report)
            up.pace = 0.001
            return up
        self.info = dict(WIDE)
        for change in (patch.object(y, "Uploader", uploader), patch.object(page, "probe_compilation_clip", lambda path: self.info)):
            change.start()
            self.addCleanup(change.stop)
        self.file("海邊車站.srt", "1\n00:00:12,500 --> 00:00:16,000\n雨中的月台\n".encode())
        self.file("海邊車站_thumb.jpg", b"\xff\xd8\xff" + b"x" * 500)

    def window(self, lyrics=LYRICS):
        from ui_widgets import YouTubePublishDialog
        w = YouTubePublishDialog("海邊車站", lyrics, "", str(self.tmp), "white", duration=213.0, short_range=(42.0, 75.0))
        self.addCleanup(self.let_go, w)
        w.show()
        return w

    def let_go(self, w):
        if w.upload is not None:
            w.upload.up.stop.set()
            self.wait(w.upload)
        w.close()

    def ready(self, signed_in=True):
        """The upload page with everything filled in that has no default."""
        if signed_in:
            self.sign_in()
        w = self.window()
        w.btn_page_upload.click()
        self.wait(w.upload)
        w.upload.kids.button(0).click()
        return w.upload

    def wait(self, page, until=None):
        until, end = until or (lambda: not page.job), time.monotonic() + 15
        while not until():
            self.assertLess(time.monotonic(), end, page.status.text())
            _app.processEvents()
            time.sleep(0.002)
        _app.processEvents()

    def check(self, page, answer=None):
        """Presses "check", then does `answer` on the confirmation page. Returns what that page showed."""
        shown = []

        def exec_(confirm):
            confirm.show()
            _app.processEvents()
            shown.append("\n".join(label.text() for label in confirm.findChildren(QLabel)) + "\n" +
                         "\n".join(box.toPlainText() for box in confirm.findChildren(QPlainTextEdit)))
            (answer or (lambda c: c.back.click()))(confirm)
            confirm.close()
        with patch.object(self.page_module.ConfirmUpload, "exec", exec_):
            page.btn_check.click()
            self.wait(page)
        return shown[0] if shown else ""


class Confirming(PageCase):
    def test_nothing_connects_before_the_page_is_opened(self):
        self.sign_in()
        before = len(self.youtube.requests)
        w = self.window()
        w._copy_text("雨", "複製標題")
        self.assertIsNone(w.upload)
        self.assertEqual(len(self.youtube.requests), before)

    def test_only_the_upload_button_of_the_confirmation_sends(self):
        page = self.ready()

        def leave(confirm):
            self.assertTrue(confirm.back.isDefault())
            QTest.keyClick(confirm, Qt.Key.Key_Return)
            self.assertEqual((confirm.result(), confirm.approval), (QDialog.DialogCode.Rejected, None))

        def enter_on_upload(confirm):
            confirm.go.setFocus()
            QTest.keyClick(confirm.go, Qt.Key.Key_Return)
        for answer in (leave, enter_on_upload, lambda confirm: confirm.close(),
                       lambda confirm: QTest.keyClick(confirm, Qt.Key.Key_Escape)):
            self.check(page, answer)
            self.assertIn("還沒有送出", page.status.text())
        self.assertEqual((self.youtube.inserts, self.youtube.videos), ([], {}))
        self.assertFalse(self.youtube.asked("POST", "/upload/captions"))

    def test_what_is_shown_is_what_is_sent(self):
        page = self.ready()
        when = datetime.now().replace(second=0, microsecond=0) + timedelta(days=3)
        page.schedule.setChecked(True)
        page.when.setDateTime(QDateTime.fromString(when.strftime("%Y-%m-%d %H:%M"), "yyyy-MM-dd HH:mm"))
        page.playlist.setCurrentIndex(page.playlist.findText("雨夜歌單"))
        shown = self.check(page, lambda confirm: confirm.go.click())
        (about,), (video,) = self.youtube.inserts, self.youtube.videos.values()
        self.assertEqual(about["status"], {
            "privacyStatus": "private", "selfDeclaredMadeForKids": False, "containsSyntheticMedia": True,
            "publishAt": y.datetime.fromtimestamp(when.timestamp(), y.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")})
        self.assertEqual(video["data"], self.data)
        for part in ("雨夜錄音室", "海邊車站_rendered.mp4", "3:33，1920×1080", about["snippet"]["title"], about["snippet"]["description"],
                     "、".join(about["snippet"]["tags"]), "私人", when.strftime("%Y/%m/%d"), when.strftime("%H:%M"), "會標示",
                     "否，不是兒童專屬", "海邊車站_thumb.jpg", "海邊車站.srt（繁體中文，名稱「歌詞」）", "雨夜歌單", "影片 1 支、其他 500 單位",
                     "YouTube 服務條款（包括 YouTube 社群規範）", "https://www.youtube.com/t/terms"):
            self.assertIn(part, shown)
        self.assertEqual((len(self.youtube.captions), len(self.youtube.thumbnails), len(self.youtube.entries)), (1, 1, 1))
        self.assertIn(video["id"], page.status.text())
        self.assertIn(when.strftime("%H:%M"), page.status.text())
        self.assertTrue(page.btn_open.isVisible())

    def test_public_and_unlisted_cannot_be_chosen(self):
        page = self.ready()
        usable = [page.visibility.itemText(i) for i in range(page.visibility.count())
                  if page.visibility.model().item(i).isEnabled()]
        self.assertEqual(usable, ["私人"])

    def test_the_user_answers_for_children_each_time(self):
        self.file("海邊車站_short_42s-75s.mp4", b"short" * 500)
        page = self.ready()
        self.assertFalse(page.plan().made_for_kids)
        page.video.setCurrentIndex(1)
        self.assertIsNone(page.plan().made_for_kids)
        before = len(self.youtube.requests)
        self.assertEqual(self.check(page), "")
        self.assertIn("是否為兒童製作", page.status.text())
        self.assertEqual(len(self.youtube.requests), before)
        page.kids.button(1).click()
        self.assertTrue(page.plan().made_for_kids)

    def test_a_past_time_is_stopped(self):
        page = self.ready()
        page.schedule.setChecked(True)
        page.when.setDateTime(QDateTime.currentDateTime().addSecs(-60))
        self.assertIn("15 分鐘", page.left.text())
        self.assertEqual(self.check(page), "")
        self.assertIn("公開時間至少要在 15 分鐘之後", page.status.text())
        self.assertEqual(self.youtube.inserts, [])

    def test_the_same_file_needs_an_extra_yes(self):
        page = self.ready()
        self.check(page, lambda confirm: confirm.go.click())

        def answer(confirm):
            self.assertFalse(confirm.go.isEnabled())
            confirm.go.click()
            self.assertIsNone(confirm.approval)
            if again:
                confirm.again.click()
                confirm.go.click()
        for again in (False, True):
            shown = self.check(page, answer)
            self.assertIn("已經上傳過", shown)
            self.assertEqual(len(self.youtube.inserts), 1 + again)

    def test_a_copy_sent_while_this_one_was_being_confirmed(self):
        page = self.ready()

        def answer(confirm):
            self.send(self.plan(video=page.plan().video, title="另一個視窗的標題"), up=self.open())  # The program is open twice.
            confirm.go.click()
        for extras, told in ((True, "上次確認的標題"), (False, "沒有再傳一次")):
            with self.subTest(extras=extras):
                Path(self.video).write_bytes(self.data + bytes([extras]))
                if not extras:
                    page.captions.clear()
                    page.thumbnail.clear()
                self.assertNotIn("已經上傳過", self.check(page, answer))
                self.assertIn(told, page.status.text())
                self.assertEqual(len(self.youtube.inserts), 1 if extras else 2)

    def test_only_the_missing_part_is_sent_later(self):
        page = self.ready()
        self.youtube.fail("thumbnail", (403, "forbidden"))
        self.check(page, lambda confirm: confirm.go.click())
        self.assertIn("縮圖沒有送出", page.status.text())
        shown = self.check(page, lambda confirm: confirm.go.click())
        self.assertIn("只補送缺的部分", shown)
        self.assertNotIn("海邊車站.srt", shown)
        self.assertEqual(page.status.text(), "已送出：縮圖。")
        self.assertEqual((len(self.youtube.inserts), len(self.youtube.captions), len(self.youtube.thumbnails)), (1, 1, 1))

    def test_without_the_ai_label_there_is_a_reminder(self):
        page = self.ready()
        self.assertTrue(page.ai.isChecked())
        page.ai.click()
        self.assertIn("YouTube 要求揭露", self.check(page, lambda confirm: confirm.go.click()))
        self.assertIs(self.youtube.inserts[0]["status"]["containsSyntheticMedia"], False)

    def test_a_file_that_is_not_a_finished_video(self):
        page = self.ready()
        self.info["has_video"] = False
        self.assertEqual(self.check(page), "")
        self.assertIn("還沒輸出完成", page.status.text())


class Page(PageCase):
    def test_long_and_short_videos_bring_their_own_text_and_files(self):
        self.info = dict(TALL)
        self.file("海邊車站_short_42s-75s.mp4", b"short" * 500)
        self.file("海邊車站_short_42s-75s.srt", b"1\n00:00:00,500 --> 00:00:02,000\nx\n")
        self.file("海邊車站_short_cover.jpg", b"\xff\xd8\xff" + b"y" * 500)
        page = self.ready()
        names = [page.video.itemText(i) for i in range(page.video.count())]
        self.assertEqual(names, ["海邊車站_rendered.mp4", "海邊車站_short_42s-75s.mp4"])
        long = page.plan()
        self.assertEqual([Path(p).name for p in (long.captions, long.thumbnail)], ["海邊車站.srt", "海邊車站_thumb.jpg"])
        page.video.setCurrentIndex(1)
        short = page.plan()
        self.assertEqual([Path(p).name for p in (short.captions, short.thumbnail)],
                         ["海邊車站_short_42s-75s.srt", "海邊車站_short_cover.jpg"])
        first, rest = page.kit.txt_shorts.toPlainText().split("\n", 1)
        self.assertEqual((short.title, short.description), (first, rest))
        page.kids.button(0).click()
        self.assertIn("Shorts", self.check(page, lambda confirm: confirm.go.click()))
        self.assertTrue(self.youtube.asked("GET", "/api/videos"))  # Its thumbnail waited for processing.

    def test_text_is_edited_in_one_place(self):
        page = self.ready()
        w = page.kit
        page.btn_edit.click()
        self.assertTrue(w.kit_page.isVisible() and not page.isVisible() and not page.bar.isVisible())
        w.txt_title.setPlainText("我改過的標題")
        w._generate_thumb()
        w.btn_page_upload.click()
        self.wait(page)
        self.assertEqual((page.plan().title, page.lines["title"][0].full), ("我改過的標題", "我改過的標題"))
        self.assertEqual(Path(page.plan().thumbnail).name, "海邊車站_yt_thumb.jpg")  # The newer one is picked up.
        page.thumbnail.clear()
        page.arrive()
        self.assertEqual(page.plan().thumbnail, "")  # What the user removed stays away.

    def test_one_of_several_suggested_titles_is_chosen(self):
        page = self.ready()
        self.assertFalse(page.titles.isVisible())
        page.kit._apply_kit({"title": "雨夜的約定\n🌧 海邊車站\n末班車", "description": "x", "mode": "ollama:test"})
        self.assertTrue(page.titles.isVisible() and not page.lines["title"][0].isVisible())
        page.titles.setCurrentIndex(1)
        page.kit.txt_desc.setPlainText("新的說明")
        self.assertIn("🌧 海邊車站\n", self.check(page, lambda confirm: confirm.go.click()))
        self.assertEqual(self.youtube.inserts[0]["snippet"]["title"], "🌧 海邊車站")

    def test_a_description_that_is_too_long(self):
        self.sign_in()
        w = self.window("\n".join(f"[00:{i % 60:02d}.00]第 {i} 句雨中的月台等待著天亮" for i in range(200)))
        w.btn_page_upload.click()
        page = w.upload
        self.wait(page)
        page.kids.button(0).click()
        self.assertEqual(self.check(page), "")
        self.assertIn("說明有", page.status.text())
        page.btn_no_lyrics.click()
        self.assertFalse(page.btn_no_lyrics.isVisible())
        self.assertNotIn("雨中的月台", page.plan().description)
        self.assertIn("時間軸章節", page.plan().description)
        self.assertIn("說明", self.check(page))

    def test_an_expired_sign_in_keeps_what_was_filled_in(self):
        page = self.ready()
        page.kit.txt_title.setPlainText("我改過的標題")
        self.youtube.refresh.clear()
        self.youtube.access.clear()
        page.up.account._until = 0
        self.assertEqual(self.check(page), "")
        self.assertIn("登入已過期", page.status.text())
        self.assertTrue(page.btn_in.isVisible() and page.btn_in.isEnabled())
        self.assertFalse(page.btn_check.isEnabled())
        real = page.up.sign_in
        with patch.object(page.up, "sign_in", lambda: real(self.youtube.browser())):
            page.btn_in.click()
            self.wait(page)
        self.assertEqual((page.plan().title, page.plan().made_for_kids), ("我改過的標題", False))
        self.assertTrue(page.btn_check.isEnabled())

    def test_setting_up_and_signing_out(self):
        page = self.ready(signed_in=False)
        self.assertFalse(page.btn_in.isEnabled() or page.btn_check.isEnabled() or page.btn_out.isVisible())
        for path, text in ((self.srt_as_json(), "不是可用的用戶端檔案"), (self.client, "可以登入了")):
            with patch.object(self.page_module.QFileDialog, "getOpenFileName", return_value=(path, "")):
                page.btn_client.click()
            self.assertIn(text, page.status.text())
        self.sign_in(page.up)
        page.arrive()
        self.wait(page)
        self.assertEqual((page.who.full, page.playlist.count()), ("頻道：雨夜錄音室", 3))
        for answer, left in ((None, 3), (True, 1)):
            with patch.object(page, "_ask_sign_out", return_value=answer):
                page.btn_out.click()
                self.wait(page)
            self.assertEqual(page.playlist.count(), left)
        self.assertEqual(len(self.youtube.revoked), 1)
        self.assertFalse(y.config.load_json_safe(y.config.get_local_secrets_path()))
        self.assertTrue(page.btn_client.isVisible() and not page.btn_out.isVisible())

    def srt_as_json(self):
        return self.file("wrong.json", b'{"web": {"client_id": "x"}}')

    def test_waiting_for_the_browser_can_be_cancelled(self):
        page = self.ready(signed_in=False)
        page.up.account.use_client(self.client)
        real = page.up.sign_in
        with patch.object(page.up, "sign_in", lambda: real(lambda address: True)):
            page.sign_in()
            _app.processEvents()
            self.assertIn("瀏覽器", page.status.text())
            self.assertFalse(page.video.isEnabled())
            page.btn_stop.click()
            self.wait(page)
        self.assertEqual(page.status.text(), "已取消。")
        self.assertTrue(page.video.isEnabled())

    def test_an_upload_must_be_paused_before_closing(self):
        self.data = bytes(24_000_000)
        self.video = self.file("海邊車站_rendered.mp4", self.data)
        page, hold = self.ready(), threading.Event()
        self.addCleanup(hold.set)
        self.youtube.on_bytes = lambda count: hold.wait(10) if count > 200_000 else None
        w = page.kit

        def look(confirm):
            confirm.go.click()
        with patch.object(self.page_module.ConfirmUpload, "exec", look):
            page.btn_check.click()
            self.wait(page, lambda: page.job == "send" and "%" in page.status.text())
        self.assertEqual((page.btn_stop.text(), page.btn_stop.isVisible(), page.btn_check.isEnabled()), ("暫停", True, False))
        w.btn_page_kit.click()
        for leave in (w.close, w.accept, w.reject):
            leave()
            self.assertTrue(w.isVisible() and page.isVisible())
            self.assertIn("還在上傳", page.status.text())
        page.btn_stop.click()
        hold.set()
        self.wait(page)
        self.assertIn("已暫停", page.status.text())
        self.assertEqual(self.youtube.videos, {})
        self.youtube.on_bytes = None
        self.assertIn("會從中斷的地方接著傳", self.check(page, lambda confirm: confirm.go.click()))
        self.assertEqual((len(self.youtube.inserts), len(self.youtube.videos)), (1, 1))
        w.close()
        self.assertFalse(w.isVisible())

    def test_the_buttons_stay_in_view_on_a_small_screen(self):
        page = self.ready()
        w = page.kit
        for size in ((760, 620), (560, 400)):
            w.resize(*size)
            _app.processEvents()
            self.assertEqual((w.width(), w.height()), size)
            for button in (page.btn_check, page.btn_close):
                self.assertTrue(button.visibleRegion().contains(button.rect()))

    def test_enter_in_a_field_presses_nothing(self):
        page = self.ready()
        page.schedule.setChecked(True)
        before = len(self.youtube.requests)
        page.when.setFocus()
        QTest.keyClick(page.when, Qt.Key.Key_Return)
        _app.processEvents()
        self.assertEqual((page.job, len(self.youtube.requests)), ("", before))
        self.assertTrue(page.isVisible() and page.up.account.signed_in)


if __name__ == "__main__":
    unittest.main()
