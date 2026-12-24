"""Uploading to YouTube, against a stand-in on this computer (fake_youtube.py)."""

import json
import logging
import os
import sys
import tempfile
import time
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).parent))

from core import config, youtube_upload as y
from fake_youtube import CLIENT, FakeYouTube

BYTES = 700_001


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tmp = Path(folder.name)
        (self.tmp / "config").mkdir()
        env = patch.dict(os.environ, DREAMER_CONFIG_DIR=str(self.tmp / "config"))
        env.start()
        self.addCleanup(env.stop)
        self.youtube = FakeYouTube()
        self.addCleanup(self.youtube.close)
        self.data = os.urandom(BYTES)
        self.video = self.file("海邊車站_rendered.mp4", self.data)
        self.client = self.file("client.json", json.dumps({"installed": CLIENT}).encode())
        self.up = self.open()

    def file(self, name, data):
        path = self.tmp / name
        path.write_bytes(data)
        return str(path)

    def open(self):
        """The program as it is after a fresh start."""
        up = y.Uploader(self.youtube.service)
        up.pace = 0.001
        return up

    def sign_in(self, up=None):
        up = up or self.up
        if not up.account.has_client:
            up.account.use_client(self.client)
        up.sign_in(self.youtube.browser())
        return up

    def plan(self, **values):
        return y.Plan(**{"video": self.video, "title": "《海邊車站》動態歌詞 MV", "description": "雨中的月台",
                         "tags": ("海邊車站", "Lyric Video"), "made_for_kids": False, "synthetic": True, **values})

    def approve(self, plan, up=None, **values):
        """What the confirmation page does when the user presses upload."""
        up = up or self.up
        return y.Approval(up.fingerprint(plan.video), plan.seen(), up.account.channel[0], **values)

    def send(self, plan=None, up=None, **values):
        up, plan = up or self.up, plan or self.plan()
        return up.run(plan, self.approve(plan, up, **values))


class Sending(Case):
    def test_details_arrive_as_confirmed(self):
        self.sign_in()
        at = datetime(2099, 1, 2, 20, 0, tzinfo=timezone(timedelta(hours=8)))
        result = self.send(self.plan(publish_at=at, made_for_kids=True))
        sent = self.youtube.videos[result.video]
        self.assertEqual(sent["data"], self.data)
        self.assertEqual(sent["snippet"], {"title": "《海邊車站》動態歌詞 MV", "description": "雨中的月台",
                                           "tags": ["海邊車站", "Lyric Video"], "categoryId": "10"})
        self.assertEqual(sent["status"], {"privacyStatus": "private", "publishAt": "2099-01-02T12:00:00Z",
                                          "selfDeclaredMadeForKids": True, "containsSyntheticMedia": True})
        self.assertTrue(result.private)
        _, _, query, headers, _ = self.youtube.asked("POST", "/upload/videos")[0]
        self.assertEqual(query, {"uploadType": "resumable", "part": "snippet,status"})
        self.assertEqual(headers["X-Upload-Content-Length"], str(BYTES))

    def test_every_request_that_makes_a_video_says_private(self):
        self.sign_in()
        later = datetime.now(timezone.utc) + timedelta(days=2)
        self.send()
        self.send(self.plan(publish_at=later), again=True)
        self.youtube.drop_at = 100_000
        self.send(self.plan(video=self.file("短片.mp4", b"short" * 9000), title="短片", made_for_kids=True))
        self.youtube.fail("insert", (503, "backendError"), (0,))
        self.send(self.plan(title="再傳一次"), again=True)
        inserts = self.youtube.inserts
        self.assertEqual(len(inserts), 6)
        self.assertEqual({about["status"]["privacyStatus"] for about in inserts}, {"private"})
        # Nothing else changes a video afterwards.
        self.assertFalse([entry for entry in self.youtube.requests if entry[1] == "/api/videos" and entry[0] != "GET"])

    def test_a_dropped_connection_continues_where_it_stopped(self):
        self.sign_in()
        self.youtube.drop_at = 300_000
        result = self.send()
        self.assertEqual(self.youtube.videos[result.video]["data"], self.data)
        self.assertEqual((len(self.youtube.inserts), len(self.youtube.videos)), (1, 1))
        spans = [entry[3]["Content-Range"] for entry in self.youtube.asked("PUT", "/upload/videos")]
        self.assertEqual(spans, [f"bytes 0-{BYTES - 1}/{BYTES}", f"bytes */{BYTES}", f"bytes 300000-{BYTES - 1}/{BYTES}"])

    def test_a_lost_answer_does_not_make_a_second_copy(self):
        self.sign_in()
        self.youtube.lose_answer = True
        first = self.send()
        self.assertEqual(list(self.youtube.videos), [first.video])
        with self.assertRaises(y.AlreadyUploaded):
            self.send(up=self.open())  # The same file, after a restart.
        copy = self.file("改了名字.mp4", self.data)
        with self.assertRaises(y.AlreadyUploaded):
            self.send(self.plan(video=copy, title="別的標題"))
        self.assertEqual((len(self.youtube.inserts), len(self.youtube.videos)), (1, 1))

    def test_a_long_outage_keeps_the_progress(self):
        self.sign_in()
        self.youtube.drop_at = 200_000
        up = self.up
        real, calls = up.web.send, []

        def send(method, url, *args, **kwargs):
            calls.append(method)
            if method == "PUT" and calls.count("PUT") > 1:
                return y.Reply()
            return real(method, url, *args, **kwargs)
        with patch.object(up.web, "send", send), self.assertRaises(y.ConnectionLost):
            self.send()
        self.assertEqual(self.youtube.videos, {})
        plan, again = self.plan(), self.open()
        self.assertEqual(again.standing(plan, again.fingerprint(plan.video)).state, "resume")
        self.send(up=again)
        self.assertEqual((len(self.youtube.inserts), len(self.youtube.videos)), (1, 1))
        self.assertEqual(self.youtube.asked("PUT", "/upload/videos")[-1][3]["Content-Range"],
                         f"bytes 200000-{BYTES - 1}/{BYTES}")

    def test_pause_and_continue_after_a_restart(self):
        self.sign_in()
        self.youtube.on_bytes = lambda count: count > 100_000 and self.up.stop.set()
        with self.assertRaises(y.Paused):
            self.send()
        self.youtube.on_bytes = None
        self.assertEqual(self.youtube.videos, {})
        result = self.send(up=self.open())
        self.assertEqual(self.youtube.videos[result.video]["data"], self.data)
        self.assertEqual(len(self.youtube.inserts), 1)
        _, ask, rest = [entry[3]["Content-Range"] for entry in self.youtube.asked("PUT", "/upload/videos")]
        self.assertEqual(ask, f"bytes */{BYTES}")  # What arrived is asked first, never assumed.
        self.assertGreater(int(rest.split()[1].split("-")[0]), 100_000)

    def test_a_drive_that_is_unplugged_is_not_taken_for_a_lost_connection(self):
        self.sign_in()
        real, gone = y._Rest.__init__, []

        def init(rest, file, left, look):
            real(rest, file, left, look)
            read = file.read
            rest.file = Mock(read=lambda size: read(size) if gone or rest.left > BYTES // 2 else gone.append(1) or fail())

        def fail():
            raise OSError("The device is not ready")
        with patch.object(y._Rest, "__init__", init), self.assertRaisesRegex(y.Problem, "讀不到影片檔"):
            self.send()
        self.assertEqual((self.youtube.videos, len(self.youtube.asked("PUT", "/upload/videos"))), ({}, 1))
        self.send()
        self.assertEqual((len(self.youtube.inserts), len(self.youtube.videos)), (1, 1))

    def test_a_vanished_session_starts_over_only_if_nothing_can_exist(self):
        self.sign_in()
        self.youtube.on_bytes = lambda count: self.up.stop.set()
        with self.assertRaises(y.Paused):
            self.send()
        self.youtube.on_bytes = None
        self.youtube.sessions.clear()
        self.up = self.open()
        self.send()
        self.assertEqual((len(self.youtube.inserts), len(self.youtube.videos)), (2, 1))

        # This time all of it left before the session vanished.
        self.video = self.file("第二首.mp4", self.data[::-1])
        self.youtube.lose_answer = True
        real = self.up.web.send

        def send(method, url, headers, body=None, timeout=60):
            if method == "PUT" and not body:
                self.youtube.sessions.clear()
            return real(method, url, headers, body, timeout)
        with patch.object(self.up.web, "send", send), self.assertRaises(y.Unclear):
            self.send()
        self.assertEqual(len(self.youtube.inserts), 3)
        self.up = self.open()
        with self.assertRaises(y.Unclear):
            self.send()
        self.assertEqual(len(self.youtube.inserts), 3)
        self.send(again=True)  # The user looked in YouTube 工作室 and said so.
        self.assertEqual(len(self.youtube.inserts), 4)

    def test_new_details_after_an_unfinished_upload(self):
        self.sign_in()
        self.youtube.on_bytes = lambda count: self.up.stop.set()
        with self.assertRaises(y.Paused):
            self.send()
        self.youtube.on_bytes, self.up = None, self.open()
        result = self.send(self.plan(title="改過的標題"))
        self.assertEqual([video["snippet"]["title"] for video in self.youtube.videos.values()], ["改過的標題"])
        self.assertFalse(result.earlier)

        # The earlier upload turns out to be complete: no second one, and the user is told.
        self.video = self.file("第二首.mp4", self.data[::-1])
        self.youtube.lose_answer = True
        real, asked = self.up.web.send, []

        def send(method, url, headers, body=None, timeout=60):
            if method == "PUT" and not body:
                asked.append(url)
                raise y.Paused  # The program is closed before it can ask.
            return real(method, url, headers, body, timeout)
        with patch.object(self.up.web, "send", send), self.assertRaises(y.Paused):
            self.send(self.plan(title="當時的標題"))
        result = self.send(self.plan(title="後來的標題"), up=self.open())
        self.assertTrue(asked and result.earlier)
        self.assertEqual(self.youtube.videos[result.video]["snippet"]["title"], "當時的標題")
        self.assertEqual(len(self.youtube.videos), 2)

    def test_a_file_that_changes_is_not_sent(self):
        self.sign_in()
        plan = self.plan()
        approval = self.approve(plan)
        Path(self.video).write_bytes(self.data + b"more")
        with self.assertRaisesRegex(y.Problem, "確認之後變了"):
            self.up.run(plan, approval)
        self.assertEqual(self.youtube.inserts, [])

    def test_one_upload_at_a_time(self):
        self.sign_in()
        with self.open().store.alone(), self.assertRaisesRegex(y.Problem, "另一個視窗"):
            self.send()
        self.send()

    def test_busy_answers_are_repeated_and_refusals_are_not(self):
        self.sign_in()
        self.youtube.fail("put", (503, "backendError"), (500,), (403, "rateLimitExceeded"))
        self.send()
        self.youtube.fail("insert", (400, "uploadLimitExceeded"))
        with self.assertRaisesRegex(y.Problem, "頻道今天能上傳的影片數已滿"):
            self.send(self.plan(video=self.file("b.mp4", b"b" * 5000)))
        self.assertEqual((len(self.youtube.inserts), len(self.youtube.videos)), (2, 1))


class Confirming(Case):
    def test_nothing_is_sent_without_a_fresh_confirmation(self):
        self.sign_in()
        plan = self.plan()
        approval = self.approve(plan)
        cases = {
            "other details": (replace(plan, title="沒有確認過的標題"), approval),
            "made public later than shown": (replace(plan, publish_at=datetime.now(timezone.utc) + timedelta(days=1)), approval),
            "other file": (replace(plan, video=self.file("b.mp4", b"b" * 5000)), approval),
            "confirmed for another file": (plan, replace(approval, file="0" * 64)),
            "other channel": (plan, replace(approval, channel="UC-other")),
            "no channel": (plan, replace(approval, channel="")),
            "too old": (plan, replace(approval, at=time.monotonic() - 601, key="old")),
        }
        for name, (changed, given) in cases.items():
            with self.subTest(name), self.assertRaisesRegex(y.Problem, "重新確認"):
                self.up.run(changed, replace(given, key=name))
        self.assertEqual(self.youtube.inserts, [])
        self.up.run(plan, approval)
        with self.assertRaisesRegex(y.Problem, "重新確認"):
            self.up.run(plan, approval)  # Each one covers a single upload.
        self.assertEqual(len(self.youtube.inserts), 1)

    def test_a_past_time_is_blocked(self):
        self.sign_in()
        now = datetime.now(timezone.utc)
        for minutes in (-60, 0, 14):
            plan = self.plan(publish_at=now + timedelta(minutes=minutes))
            self.assertIn("公開時間", "".join(y.problems(plan)))
            with self.subTest(minutes), self.assertRaisesRegex(y.Problem, "公開時間"):
                self.send(plan)
        self.assertEqual(y.problems(self.plan(publish_at=now + timedelta(minutes=16))), [])
        self.assertEqual(self.youtube.requests[-1][1], "/api/channels")

    def test_a_wrong_clock_does_not_let_a_past_time_through(self):
        self.youtube.ahead = 86400
        self.sign_in()
        plan = self.plan(publish_at=datetime.now(timezone.utc) + timedelta(hours=3))
        self.assertEqual(y.problems(plan), [])  # It looks fine on this computer.
        with self.assertRaisesRegex(y.Problem, "公開時間"):
            self.send(plan)
        self.assertEqual(self.youtube.inserts, [])

    def test_an_upload_that_would_finish_too_late_never_finishes(self):
        self.sign_in()
        plan = self.plan(publish_at=datetime.now(timezone.utc) + timedelta(minutes=30))

        def later(count):
            if count > 200_000:
                self.up.web.skew = 26 * 60
        self.youtube.on_bytes = later
        with patch.object(self.up.web, "now", lambda: time.time() + self.up.web.skew), self.assertRaises(y.TooLate):
            self.send(plan)
        self.assertEqual(self.youtube.videos, {})
        self.youtube.on_bytes, self.up = None, self.open()
        result = self.send(self.plan(publish_at=datetime.now(timezone.utc) + timedelta(hours=9)))
        self.assertEqual(list(self.youtube.videos), [result.video])
        self.assertNotEqual(*[about["status"]["publishAt"] for about in self.youtube.inserts])

    def test_what_has_to_be_fixed_first(self):
        fine = self.plan()
        self.assertEqual(y.problems(fine), [])
        self.assertEqual(y.problems(replace(fine, title="字" * 100, description="字" * 1666)), [])
        token = "AIza" + "Z" * 35
        for changes, text in (
            ({"title": " "}, "請填標題"),
            ({"title": "字" * 101}, "101 字"),
            ({"title": "🎵" * 51}, "102 字"),
            ({"title": "一\n二"}, "一行"),
            ({"title": "a<b"}, "標題不能有"),
            ({"description": "字" * 1667}, "5001 位元組"),
            ({"description": "a>b"}, "說明不能有"),
            ({"tags": ("字" * 90,) * 6}, "545 字"),
            ({"tags": ("字" * 101,)}, "單一標籤"),
            ({"description": token}, "憑證"),
            ({"made_for_kids": None}, "兒童"),
            ({"video": str(self.tmp / "missing.mp4")}, "找不到影片檔"),
            ({"thumbnail": self.file("a.jpg", b"not a picture")}, "縮圖"),
            ({"captions": self.file("a.srt", "大海".encode("big5"))}, "字幕"),
        ):
            with self.subTest(changes=list(changes)):
                found = y.problems(replace(fine, **changes))
                self.assertEqual(len(found), 1, found)
                self.assertIn(text, found[0])
        self.assertEqual(y.tags_length(("Foo-Baz", "Foo Baz")), 7 + 9 + 1)
        self.assertEqual(y.split_tags("海, Lyric Video，海、 ,lyric video,AI音樂"), ("海", "Lyric Video", "AI音樂"))


class Extras(Case):
    def setUp(self):
        super().setUp()
        self.sign_in()
        self.srt = self.file("海邊車站.srt", "1\n00:00:01,000 --> 00:00:02,000\n雨中的月台\n".encode())
        self.image = self.file("海邊車站_yt_thumb.jpg", b"\xff\xd8\xff" + b"x" * 500)

    def full(self, **values):
        return self.plan(captions=self.srt, thumbnail=self.image, playlist="PL-rain", playlist_title="雨夜歌單", **values)

    def test_captions_thumbnail_and_playlist(self):
        self.assertEqual(self.up.playlists(), self.youtube.lists)
        before = self.up.store.used(time.time())
        result = self.send(self.full())
        self.assertEqual((sorted(result.added), result.failed), (["captions", "playlist", "thumbnail"], {}))
        about, text = self.youtube.captions[0]
        self.assertEqual(about, {"videoId": result.video, "language": "zh-Hant", "name": "歌詞"})
        self.assertEqual(text, Path(self.srt).read_bytes())
        self.assertEqual(self.youtube.thumbnails, [(result.video, "image/jpeg", Path(self.image).read_bytes())])
        self.assertEqual(self.youtube.entries, [("PL-rain", result.video)])
        after = self.up.store.used(time.time())
        self.assertEqual((after[0] - before[0], after[1] - before[1]), (1, 400 + 50 + 50 + 1))

    def test_only_what_is_missing_is_sent_again(self):
        self.youtube.fail("captions", (403, "quotaExceeded"))
        result = self.send(self.full())
        self.assertEqual(result.added, [])
        self.assertEqual(set(result.failed), {"captions", "playlist", "thumbnail"})
        self.assertIn("額度用完", result.failed["thumbnail"])

        self.youtube.fail("thumbnail", (403, "forbidden"))
        self.up = self.open()
        plan = self.full(publish_at=datetime.now(timezone.utc) - timedelta(hours=1))  # Public by now: that is fine here.
        standing = self.up.standing(plan, self.up.fingerprint(plan.video))
        self.assertEqual((standing.state, standing.video, len(standing.left)), ("extras", result.video, 3))
        again = self.send(plan)
        self.assertEqual((again.video, again.added), (result.video, ["captions", "playlist"]))
        self.assertIn("驗證電話號碼", again.failed["thumbnail"])

        last = self.send(self.full())
        self.assertEqual((last.added, last.failed), (["thumbnail"], {}))
        with self.assertRaises(y.AlreadyUploaded):
            self.send(self.full())
        self.assertEqual((len(self.youtube.inserts), len(self.youtube.captions), len(self.youtube.entries)), (1, 1, 1))

    def test_a_video_deleted_on_youtube_can_be_sent_again(self):
        for short in (False, True):  # With a Short, asking whether it is processed finds out.
            with self.subTest(short=short):
                plan = self.full(short=short, video=self.file(f"{short}.mp4", str(short).encode() * 5000))
                self.youtube.fail("thumbnail", (403, "forbidden"))
                first = self.send(plan)
                self.assertEqual(set(first.failed), {"thumbnail"})
                self.youtube.videos.clear()  # Deleted by the user in YouTube 工作室.
                if not short:
                    self.youtube.fail("thumbnail", (404, "videoNotFound"))
                self.assertIn("找不到這支影片", self.send(plan).failed["thumbnail"])
                self.assertEqual(self.up.standing(plan, self.up.fingerprint(plan.video)).state, "done")
                second = self.send(plan, again=True)
                self.assertNotEqual(second.video, first.video)
                self.assertEqual(second.failed, {})

    def test_a_lost_answer_does_not_repeat_an_extra(self):
        real, lost = self.up.web.send, []

        def send(method, url, *args, **kwargs):
            reply = real(method, url, *args, **kwargs)
            step = url.split("?")[0].rsplit("/", 1)[-1]
            if method == "POST" and step in ("captions", "playlistItems") and step not in lost:
                lost.append(step)
                return y.Reply()
            return reply
        with patch.object(self.up.web, "send", send):
            result = self.send(self.full())
            self.assertEqual(set(result.failed), {"playlist"})
            self.assertEqual(self.send(self.full()).added, ["playlist"])
        self.assertEqual((len(self.youtube.captions), len(self.youtube.entries)), (1, 1))

    def test_the_thumbnail_of_a_short_waits_for_processing(self):
        self.youtube.processing = 3
        result = self.send(self.full(short=True))
        self.assertEqual(result.failed, {})
        order = [path for method, path, *_ in self.youtube.requests if path in ("/api/videos", "/upload/thumbnails/set")]
        self.assertEqual(order, ["/api/videos"] * 4 + ["/upload/thumbnails/set"])


class Quota(Case):
    def test_used_up(self):
        self.sign_in()
        for answer in ((403, "quotaExceeded"), (429, "rateLimitExceeded", "Quota exceeded for limit 'Video Uploads per day'")):
            self.youtube.fail("insert", answer)
            with self.subTest(answer[1]), self.assertRaisesRegex(y.QuotaUsedUp, "額度用完了，.*重置"):
                self.send()
        self.assertEqual((len(self.youtube.inserts), self.youtube.videos), (2, {}))
        self.send()  # The next day.
        self.assertEqual(self.open().store.used(time.time())[0], 3)

    def test_days_follow_pacific_time(self):
        def day(*moment):
            return y.quota_day(datetime(*moment, tzinfo=timezone.utc).timestamp())
        self.assertEqual(day(2026, 12, 25, 7, 59), ("2026-12-24", datetime(2026, 12, 25, 8, tzinfo=timezone.utc).timestamp()))
        self.assertEqual(day(2026, 12, 25, 8, 0)[0], "2026-12-25")
        self.assertEqual(day(2026, 7, 1, 7, 0)[0], "2026-07-01")
        # 2026: summer time from 8 March to 1 November.
        self.assertEqual(day(2026, 3, 8, 7, 30)[0], "2026-03-07")
        self.assertEqual(day(2026, 3, 9, 7, 30)[0], "2026-03-09")
        self.assertEqual(day(2026, 11, 1, 7, 30)[0], "2026-11-01")
        self.assertEqual(day(2026, 11, 2, 7, 30)[0], "2026-11-01")


class SigningIn(Case):
    def kept(self):
        return config.load_json_safe(config.get_local_secrets_path()) or {}

    def test_in_and_out(self):
        config.save_gemini_api_key_secret("unrelated-key")
        self.assertFalse(self.up.account.has_client)
        self.sign_in()
        _, address, asked, _, _ = self.youtube.asked("BROWSER", self.youtube.service.sign_in)[0]
        self.assertEqual((asked["scope"], asked["code_challenge_method"], asked["response_type"]), (y.SCOPE, "S256", "code"))
        self.assertRegex(asked["redirect_uri"], r"^http://127\.0\.0\.1:\d+$")
        self.assertNotIn("client_secret", asked)
        self.assertEqual(self.open().account.channel, self.youtube.channel)

        self.send()
        plan, token = self.plan(), next(iter(self.youtube.refresh))
        self.assertTrue(self.up.sign_out())
        self.assertEqual(self.youtube.revoked, [token])
        self.assertEqual(list(self.kept()), ["gemini_api_key_enc"])
        self.assertFalse(self.open().account.has_client)
        row = self.up.store.get(self.up.fingerprint(plan.video))
        self.assertEqual((row["video"], row["channel"], row["session"]), ("", "", ""))
        self.assertEqual(self.up.standing(plan, row["file"]).state, "done")  # Still known, so no second copy.
        with self.assertRaises(y.SignInNeeded):
            self.send()

    def test_nothing_secret_is_readable_on_disk_or_in_the_log(self):
        lines = []

        class Keep(logging.Handler):
            def emit(self, record):
                lines.append(logging.Formatter("%(message)s").format(record))  # Before anything is masked.
        handler = Keep()
        logging.getLogger("dreamer").addHandler(handler)
        self.addCleanup(logging.getLogger("dreamer").removeHandler, handler)
        self.sign_in()
        self.youtube.drop_at = 100_000
        self.youtube.fail("put", (503,), (401, "authError"))
        self.send()
        self.youtube.on_bytes = lambda count: self.up.stop.set()
        with self.assertRaises(y.Paused):
            self.send(self.plan(video=self.file("b.mp4", self.data[::-1])))
        self.assertTrue(lines)
        secret = (CLIENT["client_secret"], "kept-secret", "code-", "upload_id", *self.youtube.sessions)
        kept = {path.name: path.read_bytes() for path in (self.tmp / "config").iterdir()}
        for text in secret:
            self.assertNotIn(text, "\n".join(lines))
            for name, data in kept.items():
                self.assertNotIn(text.encode(), data, name)
        self.assertTrue(self.kept()[y.Account.SLOT].startswith("dpapi:"))

    def test_expired_while_uploading(self):
        self.sign_in()
        # An access token lasts an hour; a new one is fetched and the upload goes on.
        self.youtube.drop_at = 100_000
        self.youtube.on_bytes = lambda count: self.youtube.access.clear() if count == 98_304 else None
        self.send()
        self.assertEqual((len(self.youtube.inserts), len(self.youtube.videos)), (1, 1))

        # The sign-in itself ends: seven days in a project that is still in testing, or withdrawn by the user.
        self.video = self.file("第二首.mp4", self.data[::-1])
        self.youtube.drop_at = 100_000

        def end(count):
            if count == 98_304:
                self.youtube.access.clear()
                self.youtube.refresh.clear()
        self.youtube.on_bytes = end
        with self.assertRaisesRegex(y.SignInNeeded, "填好的內容都還在"):
            self.send()
        self.youtube.on_bytes = None
        up = self.open()
        self.assertEqual((up.account.signed_in, up.account.has_client), (False, True))
        self.sign_in(up)
        self.send(up=up)
        self.assertEqual((len(self.youtube.inserts), len(self.youtube.videos)), (2, 2))

    def test_another_channel_does_not_continue_the_upload(self):
        self.sign_in()
        self.youtube.on_bytes = lambda count: self.up.stop.set()
        with self.assertRaises(y.Paused):
            self.send()
        self.youtube.on_bytes, self.up = None, self.open()
        self.youtube.channel = ("UC-second", "第二個頻道")
        self.up.check()
        self.assertEqual(self.up.standing(self.plan(), self.up.fingerprint(self.video)).state, "new")
        self.send()
        self.assertEqual((len(self.youtube.inserts), len(self.youtube.videos)), (2, 1))

    def test_refused_or_incomplete(self):
        account = self.up.account
        with self.assertRaisesRegex(y.Problem, "用戶端檔案"):
            self.up.sign_in(self.youtube.browser())
        for name, found in (("web.json", {"web": CLIENT}), ("other.json", {"installed": {"client_id": "x"}}), ("list.json", [])):
            with self.subTest(name), self.assertRaisesRegex(y.Problem, "電腦版應用程式"):
                account.use_client(self.file(name, json.dumps(found).encode()))
        account.use_client(self.client)
        with self.assertRaisesRegex(y.Problem, "取消了授權"):
            self.up.sign_in(self.youtube.browser(grant=False))
        with patch.object(account, "sign_in", lambda stop, browser: y.Account.sign_in(account, stop, browser, wait=0.5)):
            with self.assertRaisesRegex(y.Problem, "逾時"):  # An answer without our state is not ours.
                self.up.sign_in(self.youtube.browser(state="forged"))
        self.youtube.scope = "https://www.googleapis.com/auth/youtube.readonly"
        with self.assertRaisesRegex(y.Problem, "權限"):
            self.up.sign_in(self.youtube.browser())
        self.youtube.scope = y.SCOPE
        self.youtube.channel = ("", "")
        with self.assertRaisesRegex(y.Problem, "還沒有 YouTube 頻道"):
            self.up.sign_in(self.youtube.browser())
        self.youtube.channel = ("UC-test", "頻道")
        with patch.object(config, "_protect_secret_str", return_value=""), self.assertRaisesRegex(y.Problem, "加密"):
            self.up.sign_in(self.youtube.browser())
        self.assertFalse(self.open().account.signed_in)
        self.assertEqual((len(self.youtube.revoked), self.youtube.refresh), (3, set()))

    def test_stops_waiting_when_asked(self):
        self.up.account.use_client(self.client)

        def open_browser(address):
            self.up.stop.set()
            return True
        with self.assertRaises(y.Paused):
            self.up.sign_in(open_browser)

    def test_the_sign_in_only_goes_to_google(self):
        google = y.Service()
        for url in (google.token, google.api + "videos", google.upload + "videos?upload_id=1",
                    "https://youtube.googleapis.com/upload/youtube/v3/videos?upload_id=1"):
            self.assertTrue(google.trusts(url), url)
        for url in ("http://www.googleapis.com/upload/youtube/v3/videos", "https://www.googleapis.com.invalid/upload/youtube/v3/x",
                    "https://evil.invalid/upload/youtube/v3/videos", "https://user@www.googleapis.com/upload/youtube/v3/videos",
                    "https://www.googleapis.com:8443/upload/youtube/v3/videos", "http://127.0.0.1:80/upload/videos", ""):
            self.assertFalse(google.trusts(url), url)
        self.sign_in()
        other = FakeYouTube()
        self.addCleanup(other.close)
        self.youtube.location = other.service.upload + "videos?upload_id=1"
        with self.assertRaisesRegex(y.Problem, "上傳位址不正確"):
            self.send()
        self.youtube.location, self.youtube.redirect = None, other.service.upload + "videos"
        for status in (301, 302, 307, 308):
            self.youtube.fail("insert", (status,))
            with self.subTest(status), self.assertRaises(y.Problem):
                self.send()
        self.assertEqual((other.requests, self.youtube.videos), ([], {}))

    def test_what_youtube_returned_is_forgotten_after_30_days(self):
        self.sign_in()
        self.send()
        with self.up.store._open() as db:
            db.execute("UPDATE uploads SET started=started-?", (31 * 86400,))
        up = self.open()
        file = up.fingerprint(self.video)
        self.assertEqual((up.store.get(file)["video"], up.store.get(file)["channel"]), ("", ""))
        self.assertEqual(up.standing(self.plan(), file).state, "done")
        with patch.object(y.time, "time", lambda now=time.time(): now + 31 * 86400):
            self.assertEqual(self.open().account.channel, ("", ""))


class Text(unittest.TestCase):
    """What core/youtube_kit.py writes for the upload."""

    LYRICS = "[00:12.50]雨中的月台\n[00:42.00]我在這裡等你"

    def test_every_pack_reminds_of_the_ai_label_outside_the_public_text(self):
        from core import youtube_kit as kit
        answer = json.dumps({"choices": [{"message": {"content": '{"titles": ["甲", "乙"], "hook": "雨", "tags": "雨"}'}}]})
        with patch.object(kit, "detect_local_llm_endpoint", return_value=None), \
                patch.object(kit.urllib.request, "urlopen") as urlopen:
            urlopen.return_value.__enter__.return_value.read.return_value = answer.encode()
            polished = kit.generate_youtube_kit_with_ollama("海邊車站", self.LYRICS)
            urlopen.side_effect = OSError
            fallback = kit.generate_youtube_kit_with_ollama("海邊車站", self.LYRICS)
        self.assertTrue(polished["mode"].startswith("ollama:") and "fallback" in fallback["mode"])
        for pack in (kit.build_offline_youtube_kit("海邊車站", self.LYRICS), polished, fallback):
            self.assertIn("YouTube 要求上傳時揭露", pack["ai_disclosure"])
            for name in ("title", "description", "tags", "shorts_caption"):
                self.assertNotIn("揭露", pack[name])

    def test_only_the_lyrics_leave_the_description(self):
        from core.youtube_kit import build_offline_youtube_kit, drop_lyrics
        text = build_offline_youtube_kit("海邊車站", self.LYRICS)["description"].replace("如果喜歡這首歌", "我自己寫的開頭")
        shorter = drop_lyrics(text, self.LYRICS)
        self.assertNotIn("雨中的月台", shorter)
        for part in ("我自己寫的開頭", "00:12 主歌", "#海邊車站"):
            self.assertIn(part, shorter)
        self.assertEqual(drop_lyrics("沒有歌詞的說明", self.LYRICS), "沒有歌詞的說明")


if __name__ == "__main__":
    unittest.main()
