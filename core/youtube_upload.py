"""Sends one video at a time to the user's own YouTube channel, always as private.

The user signs in through their browser with their own Google Cloud client file and
confirms every video on its own page. `Uploader.run` does not start without the
`Approval` that page makes, and an approval covers one video, once.
A video only becomes public through `Plan.publish_at`, or by the user on YouTube.
"""

import base64
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import email.utils
import hashlib
import hmac
import http.client
import http.server
import json
import os
import random
import re
import secrets
import socket
import socketserver
import sqlite3
import ssl
import threading
import time
from typing import Optional
import urllib.error
import urllib.parse
import urllib.request
import webbrowser

from core import config
from core.credential_guard import TOKEN
from core.logging_utils import get_logger

logger = get_logger("youtube_upload")

SCOPE = "https://www.googleapis.com/auth/youtube.force-ssl"  # The narrowest one that also covers captions.
VIDEO_ID = re.compile(r"[\w-]{6,32}")
UPLOADS_A_DAY, UNITS_A_DAY = 100, 10_000
UNITS = {"upload": 1, "thumbnail": 50, "captions": 400, "playlist": 50, "read": 1}  # Uploads have their own bucket.
TITLE_CHARS, DESCRIPTION_BYTES, TAG_CHARS = 100, 5000, 500
MAX_VIDEO, MAX_IMAGE, MAX_CAPTIONS = 256 << 30, 50 << 20, 20 << 20
LEAD = 15 * 60  # A schedule must be this far ahead when it is confirmed,
MARGIN = 5 * 60  # and the upload must be complete this long before it.
KEEP = 30 * 86400  # YouTube's policy: what its API returned may be stored for 30 days.
TRIES = 8
STEPS = ("captions", "playlist", "thumbnail")  # The thumbnail of a Short has to wait, so it goes last.
TRACKS = {"zh-Hant": "歌詞", "zh-Hans": "歌词", "en": "Lyrics", "ja": "歌詞", "ko": "가사"}  # YouTube wants a name. Viewers see it.


class Problem(Exception):
    """Something the user can read and act on."""


class SignInNeeded(Problem):
    pass


class QuotaUsedUp(Problem):
    pass


class ConnectionLost(Problem):
    pass


class TooLate(Problem):
    """The video would arrive too close to, or after, its public time."""


class AlreadyUploaded(Problem):
    pass


class VideoGone(Problem):
    """The video of an earlier upload is no longer on YouTube."""


class Unclear(Problem):
    """Everything was sent but YouTube never confirmed it, so sending again could make a second copy."""


class Paused(Exception):
    pass


class _Gone(Exception):
    """YouTube no longer knows this upload session."""


# ---- one video ---------------------------------------------------------------
@dataclass(frozen=True)
class Plan:
    """Everything that is sent for one video, exactly as the confirmation page shows it."""

    video: str
    title: str
    description: str = ""
    tags: tuple = ()
    category: str = "10"  # Music
    made_for_kids: Optional[bool] = None  # Only the user can answer this, so there is no default.
    synthetic: bool = False
    publish_at: Optional[datetime] = None
    thumbnail: str = ""
    captions: str = ""
    language: str = "zh-Hant"
    playlist: str = ""
    playlist_title: str = ""
    short: bool = False

    def wants(self):
        return [step for step in STEPS if getattr(self, step)]

    def seen(self):
        """Changes when any value or file changes, so an approval cannot be used for something else."""
        values = {name: str(value) for name, value in vars(self).items()}
        for name in ("video", "thumbnail", "captions"):
            if values[name]:
                info = os.stat(values[name])
                values[name] += f"|{info.st_size}|{info.st_mtime_ns}"
        return _digest(values)


@dataclass(frozen=True)
class Approval:
    """Made when the user presses upload on the confirmation page."""

    file: str
    seen: str
    channel: str
    again: bool = False  # They were told that this makes a second copy.
    at: float = field(default_factory=time.monotonic)
    key: str = field(default_factory=lambda: secrets.token_hex(8))


@dataclass(frozen=True)
class Standing:
    """What YouTube already has of a file: new, resume, extras, done or unclear."""

    state: str
    video: str = ""
    left: tuple = ()
    when: float = 0.0


@dataclass
class Result:
    video: str
    private: bool = True
    earlier: bool = False  # An earlier attempt had finished, so the details are the ones confirmed then.
    added: list = field(default_factory=list)
    failed: dict = field(default_factory=dict)  # Step: why


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def video_resource(plan):
    """What videos.insert receives. This is the only place that sets the visibility, and it is always private:
    YouTube makes a video public when the field is missing."""
    status = {
        "privacyStatus": "private",
        "selfDeclaredMadeForKids": bool(plan.made_for_kids),
        "containsSyntheticMedia": bool(plan.synthetic),
    }
    if plan.publish_at:
        status["publishAt"] = plan.publish_at.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "snippet": {"title": plan.title, "description": plan.description,
                    "tags": list(plan.tags), "categoryId": plan.category},
        "status": status,
    }


def split_tags(text):
    seen, tags = set(), []
    for tag in re.split(r"[,，、\n]", text or ""):
        tag = tag.strip()
        if tag and tag.casefold() not in seen:
            seen.add(tag.casefold())
            tags.append(tag)
    return tuple(tags)


def title_length(title):
    return len(title.encode("utf-16-le")) // 2  # Counts an emoji as two, the stricter reading of the limit.


def tags_length(tags):
    return sum(len(tag) + 2 * (" " in tag) for tag in tags) + max(0, len(tags) - 1)


def problems(plan, now=None, state="new"):
    """What must be fixed before this video can be confirmed. `state` is its Standing."""
    found = []
    size = _size(plan.video)
    if not size:
        found.append("找不到影片檔，或檔案是空的。")
    elif size > MAX_VIDEO:
        found.append("影片超過 YouTube 的 256 GB 上限。")
    if not plan.title.strip():
        found.append("請填標題。")
    elif title_length(plan.title) > TITLE_CHARS:
        found.append(f"標題有 {title_length(plan.title)} 字，上限 {TITLE_CHARS} 字。")
    if "\n" in plan.title:
        found.append("標題只能有一行。")
    length = len(plan.description.encode("utf-8"))
    if length > DESCRIPTION_BYTES:
        found.append(f"說明有 {length} 位元組，上限 {DESCRIPTION_BYTES}（一個中文字算 3）。")
    for name, value in (("標題", plan.title), ("說明", plan.description)):
        if "<" in value or ">" in value:
            found.append(f"{name}不能有 < 或 > 符號。")
    if tags_length(plan.tags) > TAG_CHARS:
        found.append(f"標籤合計 {tags_length(plan.tags)} 字，上限 {TAG_CHARS} 字。")
    if any(len(tag) > 100 for tag in plan.tags):
        found.append("單一標籤不能超過 100 字。")
    if TOKEN.search("\n".join((plan.title, plan.description, *plan.tags))):
        found.append("文字裡疑似有金鑰或憑證，請先移除。")
    if plan.made_for_kids is None:
        found.append("請選擇是否為兒童製作。")
    lead = MARGIN if state == "resume" else LEAD
    if plan.publish_at and state != "extras" and plan.publish_at.timestamp() - (now or time.time()) < lead:
        found.append(f"公開時間至少要在 {lead // 60} 分鐘之後。時間若已經過去，YouTube 會立刻公開影片。")
    if plan.thumbnail:
        size = _size(plan.thumbnail)
        if not size or size > MAX_IMAGE or not _image_type(plan.thumbnail):
            found.append("縮圖必須是 50 MB 以內的 JPG 或 PNG。")
    if plan.captions:
        size = _size(plan.captions)
        if not size or size > MAX_CAPTIONS or not _is_srt(plan.captions):
            found.append("字幕必須是 20 MB 以內、UTF-8 編碼的 .srt。")
    return found


def _size(path):
    try:
        return os.path.getsize(path) if os.path.isfile(path) else 0
    except OSError:
        return 0


def _image_type(path):
    try:
        with open(path, "rb") as f:
            head = f.read(8)
    except OSError:
        return ""
    return "image/jpeg" if head[:3] == b"\xff\xd8\xff" else "image/png" if head == b"\x89PNG\r\n\x1a\n" else ""


def _is_srt(path):
    try:
        with open(path, encoding="utf-8-sig") as f:
            return "-->" in f.read()
    except (OSError, ValueError):
        return False


# ---- requests ----------------------------------------------------------------
@dataclass(frozen=True)
class Service:
    """The only addresses that may receive the sign-in."""

    sign_in: str = "https://accounts.google.com/o/oauth2/v2/auth"
    token: str = "https://oauth2.googleapis.com/token"
    revoke: str = "https://oauth2.googleapis.com/revoke"
    api: str = "https://youtube.googleapis.com/youtube/v3/"
    upload: str = "https://youtube.googleapis.com/upload/youtube/v3/"

    @classmethod
    def local(cls, port):
        """A stand-in on this computer, for the tests."""
        base = f"http://127.0.0.1:{int(port)}/"
        return cls(base + "auth", base + "token", base + "revoke", base + "api/", base + "upload/")

    @property
    def is_local(self):
        return self.api.startswith("http://127.0.0.1:")

    def trusts(self, url):
        """The address of an upload session comes from a reply, so it is checked like any other."""
        if url in (self.token, self.revoke) or url.startswith((self.api, self.upload)):
            return True
        try:
            parts = urllib.parse.urlsplit(url)
            return (not self.is_local and parts.scheme == "https" and parts.port in (None, 443)
                    and parts.username is None and (parts.hostname or "").endswith(".googleapis.com")
                    and parts.path.startswith("/upload/youtube/v3/"))
        except ValueError:
            return False


@dataclass
class Reply:
    status: int = 0  # 0: no answer
    headers: dict = field(default_factory=dict)
    body: bytes = b""

    @property
    def data(self):
        try:
            value = json.loads(self.body)
        except ValueError:
            return {}
        return value if isinstance(value, dict) else {}

    @property
    def reason(self):
        error = self.data.get("error")
        if isinstance(error, str):  # The sign-in addresses answer like this.
            return error
        if not isinstance(error, dict):
            return ""
        for key in ("errors", "details"):
            for item in error.get(key) or ():
                if isinstance(item, dict) and item.get("reason"):
                    return str(item["reason"])
        return str(error.get("status") or "")

    @property
    def out_of_quota(self):
        # The daily upload limit is reported as a rate limit whose text names the day.
        return self.reason in ("quotaExceeded", "dailyLimitExceeded") or (
            self.status in (403, 429) and re.search(rb"per\s?day", self.body, re.I) is not None)

    @property
    def busy(self):
        """Worth trying again in a moment."""
        return not self.out_of_quota and (self.status in (0, 408, 500, 502, 503, 504) or self.reason in (
            "rateLimitExceeded", "userRateLimitExceeded", "userRequestsExceedRateLimit", "RATE_LIMIT_EXCEEDED"))


class _Stay(urllib.request.HTTPRedirectHandler):
    """308 means "send the rest" here, and a sign-in must not follow a redirect."""

    def redirect_request(self, *args, **kwargs):
        return None


def _tls():
    context = ssl.create_default_context()
    try:  # Windows adds a root certificate when its own software first needs it, which Python does not trigger.
        import certifi
        context.load_verify_locations(certifi.where())
    except (ImportError, OSError):
        pass
    return context


class Web:
    def __init__(self, service):
        self.service, self.skew = service, 0.0
        self._opener = urllib.request.build_opener(_Stay(), (
            urllib.request.ProxyHandler({}) if service.is_local else urllib.request.HTTPSHandler(context=_tls())))

    def now(self):
        """Google's time. A wrong clock on this computer must not turn a schedule into "at once"."""
        return time.time() + self.skew

    def send(self, method, url, headers, body=None, timeout=60):
        if not self.service.trusts(url):
            raise Problem("已拒絕把登入資料送往非指定的 Google 位址。")
        request = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            try:
                answer = self._opener.open(request, timeout=timeout)
            except urllib.error.HTTPError as error:  # Everything but 2xx, including 308.
                answer = error
            with answer:
                reply = Reply(answer.status, answer.headers, answer.read(1 << 20))
        except (OSError, http.client.HTTPException) as error:
            logger.warning("YouTube：沒有收到回應（%s）", type(getattr(error, "reason", error)).__name__)
            return Reply()
        try:
            self.skew = email.utils.parsedate_to_datetime(reply.headers["Date"]).timestamp() - time.time()
        except (TypeError, ValueError, KeyError):
            pass
        if reply.status >= 400:
            logger.warning("YouTube：HTTP %s %s", reply.status, reply.reason[:60])
        return reply

    def form(self, url, timeout=60, **fields):
        return self.send("POST", url, {"Content-Type": "application/x-www-form-urlencoded"},
                         urllib.parse.urlencode(fields).encode(), timeout)


# ---- signing in --------------------------------------------------------------
class _SignInPage(http.server.BaseHTTPRequestHandler):
    timeout = 10

    def do_GET(self):
        address = urllib.parse.urlsplit(self.path)
        query = {key: value[0] for key, value in urllib.parse.parse_qs(address.query).items()}
        if address.path != "/" or not hmac.compare_digest(query.get("state", "").encode(), self.server.state.encode()):
            self.send_error(404)
            return
        done = "code" in query
        text = "登入完成。請關閉這個分頁，回到 Dreamer Studio。" if done else "沒有取得授權。請回到 Dreamer Studio 再試一次。"
        page = f'<!doctype html><html lang="zh-Hant"><meta charset="utf-8"><title>Dreamer Studio</title><p>{text}</p></html>'
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(page.encode())
        self.server.answer = query

    def log_message(self, *args):
        pass  # The request line contains the sign-in code.


class _SignInServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    """Receives the browser's answer on this computer. A thread per connection, because browsers open spare ones."""

    daemon_threads = True
    timeout = 0.1  # How long one look for a connection takes, so that waiting can be stopped.
    answer = None

    def __init__(self, state):
        self.state = state
        super().__init__(("127.0.0.1", 0), _SignInPage)

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):  # Keeps other programs off this port.
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def handle_error(self, request, client_address):
        pass


class Account:
    """The sign-in. It stays on this computer, encrypted for the current Windows user."""

    SLOT = "youtube_sign_in_enc"

    def __init__(self, web):
        self.web = web
        self._lock = threading.RLock()
        self._access, self._until = "", 0.0
        self._kept = self._load()

    @property
    def has_client(self):
        return bool(self._kept.get("client_id"))

    @property
    def signed_in(self):
        return bool(self._kept.get("refresh_token"))

    @property
    def channel(self):
        """(id, title), or empty strings until YouTube has been asked."""
        return self._kept.get("channel", ""), self._kept.get("channel_title", "")

    def _load(self):
        kept = config.load_json_safe(config.get_local_secrets_path()) or {}
        locked = str(kept.get(self.SLOT) or "")
        if not locked.startswith("dpapi:"):
            return {}
        try:
            kept = json.loads(config._unprotect_secret_str(locked))
        except ValueError:
            return {}
        if not isinstance(kept, dict):
            return {}
        if time.time() - kept.get("checked", 0) > KEEP:
            kept.pop("channel", None)
            kept.pop("channel_title", None)
        return kept

    def _save(self, kept):
        path = config.get_local_secrets_path()
        data = config.load_json_safe(path) or {}
        data.pop(self.SLOT, None)
        if kept:
            locked = config._protect_secret_str(json.dumps(kept))
            if not locked.startswith("dpapi:"):
                raise Problem("無法用這個 Windows 帳號加密登入資料，所以沒有儲存。")
            data[self.SLOT] = locked
        if not config.save_json_atomic(path, data, _private=True):
            raise Problem("無法儲存登入資料，請檢查磁碟空間與權限。")
        self._kept = kept

    def _client(self):
        return {key: self._kept[key] for key in ("client_id", "client_secret") if key in self._kept}

    def use_client(self, path):
        """Takes the ID and secret from the file downloaded from Google Cloud, and nothing else."""
        if self.signed_in:
            raise Problem("請先登出，再更換用戶端檔案。")
        try:
            if os.path.getsize(path) > 20_000:
                raise ValueError
            with open(path, encoding="utf-8-sig") as f:
                app = json.load(f)["installed"]
            client, secret = app["client_id"], app["client_secret"]
            if not re.fullmatch(r"[\w-]+\.apps\.googleusercontent\.com", client) or not re.fullmatch(r"[\w-]{6,200}", secret):
                raise ValueError
        except (OSError, ValueError, KeyError, TypeError):
            raise Problem("這不是可用的用戶端檔案。請在 Google Cloud 建立類型為「電腦版應用程式」（Desktop app）"
                          "的 OAuth 用戶端，下載 JSON 後再選一次。") from None
        self._save({"client_id": client, "client_secret": secret})

    def sign_in(self, stop, open_browser=webbrowser.open, wait=300):
        if not self.has_client:
            raise Problem("請先選擇用戶端檔案。")
        verifier, state = secrets.token_urlsafe(64), secrets.token_urlsafe(32)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        with _SignInServer(state) as server:
            back = f"http://127.0.0.1:{server.server_address[1]}"
            address = self.web.service.sign_in + "?" + urllib.parse.urlencode({
                "client_id": self._kept["client_id"], "redirect_uri": back, "response_type": "code",
                "scope": SCOPE, "state": state, "code_challenge": challenge, "code_challenge_method": "S256",
                "prompt": "consent"})
            if not open_browser(address):
                raise Problem("無法開啟瀏覽器，請確認 Windows 已設定預設瀏覽器。")
            end = time.monotonic() + wait
            while server.answer is None:
                if stop.is_set():
                    raise Paused
                if time.monotonic() > end:
                    raise Problem("等待登入逾時，請再按一次登入。")
                server.handle_request()
            answer = server.answer
        if "code" not in answer:
            raise Problem("你在 Google 頁面取消了授權，沒有登入。" if answer.get("error") == "access_denied"
                          else "Google 沒有完成授權，請再試一次。")
        reply = self.web.form(self.web.service.token, **self._client(), code=answer["code"], code_verifier=verifier,
                              grant_type="authorization_code", redirect_uri=back)
        given = reply.data
        if reply.status != 200 or not given.get("access_token") or not given.get("refresh_token"):
            raise _client_problem(reply) or Problem("Google 沒有回傳登入資料，請再試一次。")
        with self._lock:
            if SCOPE not in str(given.get("scope", "")).split():
                self.web.form(self.web.service.revoke, token=given["refresh_token"])
                raise Problem("沒有取得 YouTube 權限。請再登入一次，並勾選管理 YouTube 影片的項目。")
            try:
                self._save({**self._client(), "refresh_token": given["refresh_token"]})
            except Problem:
                self.web.form(self.web.service.revoke, token=given["refresh_token"])
                raise
            self._remember(given)

    def _remember(self, given):
        self._access = given["access_token"]
        self._until = time.monotonic() + int(given.get("expires_in") or 0) - 300

    def token(self, renew=False):
        with self._lock:
            if not self.signed_in:
                raise SignInNeeded("請先登入 YouTube。")
            if self._access and not renew and time.monotonic() < self._until:
                return self._access
            reply = self.web.form(self.web.service.token, **self._client(),
                                  refresh_token=self._kept["refresh_token"], grant_type="refresh_token")
            if reply.status == 200 and reply.data.get("access_token"):
                self._remember(reply.data)
                return self._access
            if reply.reason == "invalid_grant":
                self._access = ""
                self._save(self._client())
                raise SignInNeeded("登入已過期或已被撤銷，請重新登入。填好的內容都還在。")
            raise _client_problem(reply) or ConnectionLost("連不上 Google，請檢查網路後再試。")

    def set_channel(self, channel, title):
        with self._lock:
            self._save({**self._kept, "channel": channel, "channel_title": title, "checked": time.time()})

    def sign_out(self, forget_client=True):
        """Withdraws the access at Google and deletes what is kept here. False if Google did not confirm it."""
        with self._lock:
            token, self._access = self._kept.get("refresh_token"), ""
            reply = self.web.form(self.web.service.revoke, timeout=20, token=token) if token else None
            self._save({} if forget_client else self._client())
        return reply is None or reply.status == 200 or reply.reason == "invalid_token"


def _client_problem(reply):
    if reply.reason in ("invalid_client", "deleted_client", "unauthorized_client"):
        return Problem("Google 不接受這個用戶端檔案，它可能已被刪除或停用。請重新下載並選擇。")
    return None


# ---- what was sent, kept on this computer --------------------------------------
class Store:
    """Which files were sent and how much of today's quota this program used.

    It sits next to the sign-in and is never part of a project. What YouTube returned
    is deleted after 30 days; that a file was sent, and when, is this program's own record.
    """

    def __init__(self, path=None):
        self.path = path or os.path.join(os.path.dirname(config.get_local_secrets_path()), "youtube_uploads.sqlite")
        try:
            with self._open() as db:
                db.execute("""CREATE TABLE IF NOT EXISTS uploads (file TEXT PRIMARY KEY, details TEXT, session TEXT,
                    whole INTEGER, video TEXT, channel TEXT, steps TEXT, started REAL, finished REAL)""")
                db.execute("CREATE TABLE IF NOT EXISTS used (day TEXT, what TEXT, times INTEGER, PRIMARY KEY (day, what))")
                db.execute("UPDATE uploads SET video='', channel='', session='' WHERE started<?", (time.time() - KEEP,))
        except sqlite3.Error:
            logger.exception("YouTube 上傳紀錄無法建立")
            raise Problem("無法建立上傳紀錄。沒有紀錄就無法避免重複上傳，請檢查磁碟空間與設定資料夾的權限。") from None

    @contextmanager
    def _open(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    @contextmanager
    def alone(self):
        """One upload at a time, also when the program is open twice. Windows frees the lock if it crashes."""
        lock = sqlite3.connect(self.path + ".lock", timeout=0, isolation_level=None)
        try:
            try:
                lock.execute("BEGIN EXCLUSIVE")
            except sqlite3.OperationalError:
                raise Problem("程式的另一個視窗正在上傳，請等它完成。") from None
            yield
        finally:
            lock.close()

    def get(self, file):
        with self._open() as db:
            row = db.execute("SELECT * FROM uploads WHERE file=?", (file,)).fetchone()
        if row is None:
            return None
        row = dict(row)
        row["steps"] = json.loads(row["steps"])
        row["session"] = config._unprotect_secret_str(row["session"]) if row["session"].startswith("dpapi:") else ""
        return row

    def begin(self, file, details, session, channel):
        # Whoever has the session address can add to the upload, so it is encrypted like the sign-in.
        with self._open() as db:
            db.execute("INSERT OR REPLACE INTO uploads VALUES (?,?,?,0,'',?,'[]',?,NULL)",
                       (file, details, config._protect_secret_str(session), channel, time.time()))

    def whole(self, file):
        """Noted before the last bytes leave: from here on the video may exist without an answer."""
        with self._open() as db:
            db.execute("UPDATE uploads SET whole=1 WHERE file=?", (file,))

    def lose_session(self, file):
        with self._open() as db:
            db.execute("UPDATE uploads SET session='' WHERE file=?", (file,))

    def forget_video(self, file):
        with self._open() as db:
            db.execute("UPDATE uploads SET video='' WHERE file=?", (file,))

    def finish(self, file, video):
        with self._open() as db:
            db.execute("UPDATE uploads SET video=?, session='', finished=? WHERE file=?", (video, time.time(), file))

    def step(self, file, name):
        with self._open() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT steps FROM uploads WHERE file=?", (file,)).fetchone()
            if row:
                steps = sorted({*json.loads(row["steps"]), name})
                db.execute("UPDATE uploads SET steps=? WHERE file=?", (json.dumps(steps), file))

    def scrub(self):
        """On sign-out: forget everything that came from YouTube."""
        with self._open() as db:
            db.execute("UPDATE uploads SET video='', channel='', session=''")

    def spend(self, what, now):
        with self._open() as db:
            db.execute("INSERT INTO used VALUES (?,?,1) ON CONFLICT(day, what) DO UPDATE SET times=times+1",
                       (quota_day(now)[0], what))

    def used(self, now):
        """(uploads today, units today), as counted by this program."""
        with self._open() as db:
            rows = dict(db.execute("SELECT what, times FROM used WHERE day=?", (quota_day(now)[0],)).fetchall())
        return rows.pop("upload", 0), sum(UNITS[what] * times for what, times in rows.items())


def quota_day(now):
    """The day YouTube counts quota by, and when the next one starts. It uses Pacific Time,
    which Windows' Python has no data for, so the daylight saving rule is written out."""
    moment = datetime.fromtimestamp(now, timezone.utc)
    march = datetime(moment.year, 3, 8, 10, tzinfo=timezone.utc)
    november = datetime(moment.year, 11, 1, 9, tzinfo=timezone.utc)
    summer = march + timedelta(days=(6 - march.weekday()) % 7) <= moment < november + timedelta(days=(6 - november.weekday()) % 7)
    zone = timezone(timedelta(hours=-7 if summer else -8))
    today = moment.astimezone(zone).replace(hour=0, minute=0, second=0, microsecond=0)
    return today.strftime("%Y-%m-%d"), (today + timedelta(days=1)).timestamp()


# ---- sending -----------------------------------------------------------------
DONE_BEFORE = ("captionExists", "videoAlreadyInPlaylist")  # An earlier attempt got through; only its answer was lost.
UNCLEAR = ("上次影片全部送出後就斷線，YouTube 也不再保留那次上傳的紀錄，所以無法確定有沒有成功。"
           "請先到 YouTube 工作室查看，確定沒有這支影片再重傳。")
MESSAGES = {
    "uploadLimitExceeded": "這個頻道今天能上傳的影片數已滿。這是 YouTube 對頻道的限制，與 API 用量無關，請明天再試。",
    "youtubeSignupRequired": "這個 Google 帳號還沒有 YouTube 頻道，請先到 YouTube 建立頻道。",
    "accessNotConfigured": "你的 Google Cloud 專案還沒啟用 YouTube Data API v3，啟用後等幾分鐘再試。",
    "SERVICE_DISABLED": "你的 Google Cloud 專案還沒啟用 YouTube Data API v3，啟用後等幾分鐘再試。",
    "invalidTitle": "YouTube 不接受這個標題。",
    "invalidDescription": "YouTube 不接受這段說明。",
    "invalidTags": "YouTube 不接受這些標籤。",
    "invalidCategoryId": "YouTube 不接受這個分類。",
    "invalidPublishAt": "YouTube 不接受這個公開時間。",
    "invalidImage": "YouTube 不接受這張縮圖。",
    "uploadRateLimitExceeded": "最近送出太多縮圖，請稍後再補送。",
    "playlistNotFound": "找不到這個播放清單，可能已被刪除。",
    "videoNotFound": "YouTube 上找不到這支影片，可能已被刪除。",
}
FORBIDDEN = {
    "upload": "YouTube 目前不讓這個頻道上傳影片，請到 YouTube 工作室查看頻道狀態。",
    "thumbnail": "這個頻道還不能放自訂縮圖。請先在 YouTube 驗證電話號碼，再補送。",
}


def _refusal(reply, what, now):
    reason = reply.reason
    if not reply.status:
        return ConnectionLost("連不上 YouTube，請檢查網路。進度有保留，恢復後可以接著傳。")
    if reply.out_of_quota:
        back = datetime.fromtimestamp(quota_day(now)[1]).strftime("%m/%d %H:%M")
        return QuotaUsedUp(f"今天的 YouTube API 額度用完了，{back} 重置後可以接著做。")
    if reason in MESSAGES:
        return (VideoGone if reason == "videoNotFound" else Problem)(MESSAGES[reason])
    if reply.status == 401 or reason in ("insufficientPermissions", "ACCESS_TOKEN_SCOPE_INSUFFICIENT"):
        return SignInNeeded("YouTube 不接受目前的登入，請登出後重新登入。填好的內容都還在。")
    if reply.busy:
        return ConnectionLost("YouTube 暫時沒有回應。進度有保留，請過幾分鐘再繼續。")
    if reply.status == 403 and what in FORBIDDEN:
        return Problem(FORBIDDEN[what])
    return Problem(f"YouTube 拒絕了這個要求（HTTP {reply.status}{'，' + reason if reason else ''}）。")


class _Rest:
    """What is left of the file, as one request body. `look` runs before every block and may stop it."""

    def __init__(self, file, left, look):
        self.file, self.left, self.look = file, left, look

    def read(self, size=-1):
        if not self.left:
            return b""
        size = self.left if size < 0 else min(size, self.left)
        self.look(self.left, size == self.left)
        try:
            data = self.file.read(size)
        except OSError:  # Not a lost connection, so there is no point in trying again.
            raise Problem("讀不到影片檔，已經停止。進度有保留，請確認檔案所在的磁碟還連著，再接著傳。") from None
        self.left -= len(data)
        return data


class Uploader:
    """The upload area's connection to YouTube. Slow methods belong in a worker thread; `stop` ends them early."""

    def __init__(self, service=None, report=None):
        self.web = Web(service or Service())
        self.account, self.store = Account(self.web), Store()
        self.report = report or (lambda text, part=None: None)
        self.stop = threading.Event()
        self.pace = 1.0  # Seconds before the first new attempt. Tests make it shorter.
        self._used, self._hashes = set(), {}

    # -- account
    def sign_in(self, open_browser=webbrowser.open):
        self.account.sign_in(self.stop, open_browser)
        try:
            self.check()
        except BaseException:
            self.account.sign_out(forget_client=False)
            raise

    def check(self):
        """Makes sure the sign-in still works and reads which channel it belongs to."""
        items = self._call("GET", "channels", {"part": "snippet", "mine": "true"}).get("items") or []
        if not items:
            raise Problem(MESSAGES["youtubeSignupRequired"])
        self.account.set_channel(str(items[0]["id"]), str(items[0].get("snippet", {}).get("title") or ""))

    def sign_out(self, forget_client=True):
        confirmed = self.account.sign_out(forget_client)
        self.store.scrub()
        return confirmed

    def playlists(self):
        found, page = [], ""
        while True:
            query = {"part": "snippet", "mine": "true", "maxResults": 50, **({"pageToken": page} if page else {})}
            data = self._call("GET", "playlists", query)
            found += [(str(item["id"]), str(item.get("snippet", {}).get("title") or "")) for item in data.get("items") or ()]
            page = data.get("nextPageToken")
            if not page or len(found) >= 500:
                return found

    # -- one video
    def fingerprint(self, path):
        """SHA-256 of the video, so a renamed or copied file is still the same one."""
        info = os.stat(path)
        key = (os.path.abspath(path), info.st_size, info.st_mtime_ns)
        if key not in self._hashes:
            total, done = hashlib.sha256(), 0
            with open(path, "rb") as f:
                while block := f.read(4 << 20):
                    if self.stop.is_set():
                        raise Paused
                    total.update(block)
                    done += len(block)
                    self.report("正在核對檔案", done / max(1, info.st_size))
            self._hashes[key] = total.hexdigest()
        return self._hashes[key]

    def standing(self, plan, file):
        row = self.store.get(file)
        if row is None:
            return Standing("new")
        mine = row["channel"] and row["channel"] == self.account.channel[0]
        if row["finished"]:
            left = tuple(step for step in plan.wants() if step not in row["steps"]) if mine and row["video"] else ()
            return Standing("extras" if left else "done", row["video"], left, row["finished"])
        if row["session"] and mine:
            return Standing("resume", when=row["started"])
        return Standing("unclear" if row["whole"] else "new", when=row["started"])

    def run(self, plan, approval):
        """Sends one confirmed video, then its captions, playlist entry and thumbnail."""
        if approval.key in self._used or time.monotonic() - approval.at > 600:
            raise Problem("這次確認已經用過或太久了，請重新確認。")
        self._used.add(approval.key)
        try:
            with self.store.alone():
                self.account.token()  # Also tells us Google's time.
                if not approval.channel or (approval.seen, approval.channel, approval.file) != (
                        plan.seen(), self.account.channel[0], self.fingerprint(plan.video)):
                    raise Problem("內容在確認之後變了，請重新確認。")
                standing = self.standing(plan, approval.file)
                faults = problems(plan, self.web.now(), standing.state)
                if faults:
                    raise Problem(faults[0])
                old = standing.state == "extras"
                result = Result(standing.video, earlier=old)
                if not old:
                    result = self._video(plan, approval, standing)
                return self._extras(plan, approval.file, result, old)
        except sqlite3.Error:
            logger.exception("YouTube 上傳紀錄無法讀寫")
            raise Problem("上傳紀錄無法寫入，為了避免重複上傳已經停止。請檢查磁碟空間。") from None
        except OSError:
            raise Problem("讀不到要上傳的檔案，請確認它還在原來的位置。") from None

    def _video(self, plan, approval, standing):
        file, details, size = approval.file, _digest(video_resource(plan)), os.path.getsize(plan.video)
        if standing.state == "done" and not approval.again:
            raise AlreadyUploaded("這個檔案已經上傳過，沒有再傳一次。")
        if standing.state == "unclear" and not approval.again:
            raise Unclear(UNCLEAR)
        row = self.store.get(file) if standing.state == "resume" else None
        changed = row is not None and row["details"] != details
        video = None
        if row:
            try:
                # Details are fixed when a session starts. If they changed, only ask whether that upload finished.
                video = self._send(plan, file, row["session"], size, resume=True, only_ask=changed)
            except _Gone:
                self._lost(file, row)
        earlier = changed and video is not None
        if video is None:
            session = self._start(plan, size)
            self.store.begin(file, details, session, self.account.channel[0])
            try:
                video = self._send(plan, file, session, size)
            except _Gone:
                self._lost(file, self.store.get(file))
                raise ConnectionLost("YouTube 結束了這次上傳，影片沒有建立。請再試一次。") from None
        name = str(video.get("id") or "")
        if not VIDEO_ID.fullmatch(name):
            self.store.lose_session(file)
            raise Unclear("YouTube 說收到影片，但沒有給影片代碼。請到 YouTube 工作室查看。")
        self.store.finish(file, name)
        logger.info("YouTube：影片已傳完")
        private = (video.get("status") or {}).get("privacyStatus", "private") == "private"
        return Result(name, private, earlier)

    def _lost(self, file, row):
        """After a session disappeared: sending again is only safe if the last bytes never left."""
        self.store.lose_session(file)
        if row["whole"]:
            raise Unclear(UNCLEAR) from None

    def _start(self, plan, size):
        self._in_time(plan)
        reply = self._ask("POST", self.web.service.upload + "videos?uploadType=resumable&part=snippet,status", {
            "Content-Type": "application/json; charset=UTF-8",
            "X-Upload-Content-Length": str(size),
            "X-Upload-Content-Type": "application/octet-stream",
        }, json.dumps(video_resource(plan), ensure_ascii=False).encode(), "upload")
        session = reply.headers.get("Location") or ""
        if not self.web.service.trusts(session):
            raise Problem("YouTube 回傳的上傳位址不正確，已經停止。")
        return session

    def _in_time(self, plan, seconds=0.0):
        """A public time in the past would publish the video at once, so stop well before it."""
        if plan.publish_at and plan.publish_at.timestamp() - self.web.now() - seconds < MARGIN:
            raise TooLate("以目前的速度來不及在公開時間前傳完，已經停止，影片沒有公開。請把公開時間往後移，再確認一次。")

    def _send(self, plan, file, session, size, resume=False, only_ask=False):
        """Sends what YouTube does not have yet and returns the finished video.
        With only_ask, returns None when the upload is not finished."""
        start, best, tries, renew = None if resume else 0, 0, 0, False
        with open(plan.video, "rb") as f:
            before = os.fstat(f.fileno())
            while True:
                headers = {"Authorization": "Bearer " + self.account.token(renew), "Content-Type": "application/octet-stream"}
                if start is None:  # A finished upload answers with its video, so asking first never makes a copy.
                    headers.update({"Content-Range": f"bytes */{size}", "Content-Length": "0"})
                    body = b""
                else:
                    headers.update({"Content-Range": f"bytes {start}-{size - 1}/{size}", "Content-Length": str(size - start)})
                    f.seek(start)
                    body = _Rest(f, size - start, self._watch(plan, file, f, before, size))
                reply = self.web.send("PUT", session, headers, body, timeout=120)
                asked, wait = start is None, False
                if reply.status in (200, 201):
                    return reply.data
                if reply.status == 401 and not renew:
                    start, renew = None, True
                    continue
                renew = False
                if reply.status == 308:
                    if only_ask:
                        return None
                    got = re.fullmatch(r"bytes=0-(\d+)", reply.headers.get("Range") or "")
                    start = min(size, int(got[1]) + 1) if got else 0
                    if start > best:
                        best, tries = start, 0
                    elif not asked:
                        wait = True
                    if start == size:
                        start, wait = None, True
                elif reply.status in (404, 410):
                    raise _Gone
                elif reply.busy:
                    start, wait = None, True
                else:
                    raise _refusal(reply, "upload", self.web.now())
                if wait:
                    tries += 1
                    if tries > TRIES:
                        raise _refusal(reply if reply.busy else Reply(), "upload", self.web.now())
                    self._rest(tries, reply)

    def _watch(self, plan, file, f, before, size):
        began, first, shown = time.monotonic(), None, 0.0

        def look(left, last):
            nonlocal first, shown
            if self.stop.is_set():
                raise Paused
            now = time.monotonic()
            first = left if first is None else first
            if not last and now - shown < 0.25:
                return
            shown = now
            speed = (first - left) / (now - began) if now - began > 5 else 0
            self._in_time(plan, left / speed if speed else 0)
            info = os.fstat(f.fileno())
            if (info.st_size, info.st_mtime_ns) != (before.st_size, before.st_mtime_ns):
                raise Problem("影片檔在上傳途中被改動，已經停止。請確認檔案完成後再試一次。")
            if last:
                self.store.whole(file)
                self.report("影片已送出，等 YouTube 確認", None)
            else:
                self.report("正在上傳影片", (size - left) / size)

        return look

    def _rest(self, tries, reply):
        after = str(reply.headers.get("Retry-After") or "")
        seconds = min(300, int(after)) if after.isdigit() else min(60, 2 ** (tries - 1)) + random.random()
        self.report("連線中斷，稍後自動接續", None)
        if self.stop.wait(seconds * self.pace):
            raise Paused

    def _ask(self, method, url, headers, body, what, tries=TRIES):
        """One API request, repeated only while YouTube is busy or out of reach."""
        renew, attempt = False, 0
        while True:
            self.store.spend(what, self.web.now())
            reply = self.web.send(method, url, {**headers, "Authorization": "Bearer " + self.account.token(renew)}, body)
            if 200 <= reply.status < 300 or reply.reason in DONE_BEFORE:
                return reply
            if reply.status == 401 and not renew and reply.reason not in MESSAGES:
                renew = True
                continue
            attempt += 1
            if not reply.busy or attempt >= tries:
                raise _refusal(reply, what, self.web.now())
            self._rest(attempt, reply)

    def _call(self, method, path, query, body=None, what="read", upload=False, kind="application/json", tries=4):
        base = self.web.service.upload if upload else self.web.service.api
        return self._ask(method, base + path + "?" + urllib.parse.urlencode(query),
                         {"Content-Type": kind} if body is not None else {}, body, what, tries).data

    # -- what goes with the video
    def _extras(self, plan, file, result, old):
        done = self.store.get(file)["steps"]
        for step in plan.wants():
            if step in done:
                continue
            try:
                getattr(self, "_add_" + step)(plan, result.video)
            except Paused:
                result.failed[step] = "已暫停，還沒送出。"
            except Problem as fault:
                result.failed[step] = str(fault)
                if isinstance(fault, VideoGone) and old:
                    self.store.forget_video(file)  # The user deleted it, so the whole video may be sent again.
                if isinstance(fault, (SignInNeeded, QuotaUsedUp, VideoGone)):
                    left = plan.wants()
                    result.failed.update({name: str(fault) for name in left[left.index(step):] if name not in done})
                    break
            else:
                self.store.step(file, step)
                result.added.append(step)
        return result

    def _add_captions(self, plan, video):
        self.report("正在送出字幕", None)
        mark = secrets.token_hex(16)
        about = json.dumps({"snippet": {"videoId": video, "language": plan.language, "name": TRACKS[plan.language]}})
        with open(plan.captions, "rb") as f:
            text = f.read()
        body = (f"--{mark}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n{about}\r\n"
                f"--{mark}\r\nContent-Type: application/octet-stream\r\n\r\n").encode() + text + f"\r\n--{mark}--\r\n".encode()
        self._call("POST", "captions", {"uploadType": "multipart", "part": "snippet"}, body, "captions",
                   upload=True, kind=f"multipart/related; boundary={mark}")

    def _add_playlist(self, plan, video):
        self.report("正在加入播放清單", None)
        place = {"playlistId": plan.playlist, "videoId": video}
        if self._call("GET", "playlistItems", {"part": "id", **place}).get("items"):
            return  # Sent by an earlier attempt. YouTube would otherwise list the video twice.
        body = {"snippet": {"playlistId": plan.playlist, "resourceId": {"kind": "youtube#video", "videoId": video}}}
        self._call("POST", "playlistItems", {"part": "snippet"}, json.dumps(body).encode(), "playlist", tries=1)

    def _add_thumbnail(self, plan, video):
        if plan.short:
            self._processed(video)
        self.report("正在送出縮圖", None)
        with open(plan.thumbnail, "rb") as f:
            image = f.read()
        self._call("POST", "thumbnails/set", {"uploadType": "media", "videoId": video}, image, "thumbnail",
                   upload=True, kind=_image_type(plan.thumbnail))

    def _processed(self, video):
        """YouTube ignores the thumbnail of a Short that it is still processing."""
        for look in range(40):
            self.report("等 YouTube 處理完短片，再放縮圖", None)
            items = self._call("GET", "videos", {"part": "processingDetails", "id": video}).get("items") or []
            if not items and look > 1:  # A new video can take a moment to be listed.
                raise VideoGone(MESSAGES["videoNotFound"])
            state = (items[0].get("processingDetails") or {}).get("processingStatus") if items else ""
            if state == "succeeded":
                return
            if state in ("failed", "terminated"):
                raise Problem("YouTube 無法處理這支影片，請到 YouTube 工作室查看原因。")
            if self.stop.wait(30 * self.pace):
                raise Paused
        raise Problem("YouTube 還在處理影片，縮圖還沒放上去。過一陣子再補送。")
