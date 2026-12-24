"""A stand-in for Google's sign-in and for YouTube, on this computer. No test talks to the real ones."""

import base64
import hashlib
import json
import re
import socketserver
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler

from core.youtube_upload import SCOPE, Service

CLIENT = {"client_id": "123-test.apps.googleusercontent.com", "client_secret": "test-secret"}


class FakeYouTube(socketserver.ThreadingMixIn, socketserver.TCPServer):
    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), _Handler)
        self.service = Service.local(self.server_address[1])
        self.requests = []  # (method, path, query, headers, body)
        self.sessions, self.videos = {}, {}
        self.captions, self.thumbnails, self.entries = [], [], []
        self.codes, self.access, self.refresh, self.revoked = {}, set(), set(), []
        self.scope, self.channel = SCOPE, ("UC-test-channel", "雨夜錄音室")
        self.lists = [("PL-rain", "雨夜歌單"), ("PL-late", "深夜 MV")]
        self.faults = {}  # What to answer next: {"insert": [(403, "quotaExceeded")]}
        self.drop_at = None  # Cut the connection after this many bytes of the next video request.
        self.lose_answer = False  # Take the whole video, then cut the connection without a word.
        self.on_bytes = None  # Called while a video is arriving.
        self.location = None  # Overrides the session address.
        self.redirect = ""  # Where a 3xx fault points to.
        self.processing = 0  # How often a video is still being processed when asked.
        self.ahead = 0  # Seconds between Google's clock and this one.
        self.count = 0
        threading.Thread(target=self.serve_forever, args=(0.02,), daemon=True).start()

    def close(self):
        self.shutdown()
        self.server_close()

    def handle_error(self, request, client_address):
        pass

    def number(self):
        self.count += 1
        return self.count

    def fail(self, what, *answers):
        self.faults.setdefault(what, []).extend(answers)

    @property
    def inserts(self):
        """The details of every videos.insert."""
        return [json.loads(body) for method, path, _, _, body in self.requests
                if method == "POST" and path == "/upload/videos"]

    def asked(self, method, path):
        return [entry for entry in self.requests if entry[:2] == (method, path)]

    def browser(self, grant=True, state=None):
        """Returns what stands in for the user signing in with their own browser."""
        def open_address(address):
            query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(address).query))
            self.requests.append(("BROWSER", address.split("?")[0], query, {}, b""))
            code = f"code-{self.number()}"
            self.codes[code] = query
            answer = {"code": code} if grant else {"error": "access_denied"}
            back = query["redirect_uri"] + "/?" + urllib.parse.urlencode({**answer, "state": state or query["state"]})
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

            def visit():
                try:
                    opener.open(back, timeout=5).close()
                except urllib.error.HTTPError as refused:
                    refused.close()
                except OSError:
                    pass
            threading.Thread(target=visit, daemon=True).start()
            return True
        return open_address


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def date_time_string(self, timestamp=None):
        return super().date_time_string(time.time() + self.server.ahead)

    def reply(self, status, value=None, **headers):
        body = b"" if value is None else json.dumps(value).encode()
        self.send_response(status)
        for name, text in headers.items():
            self.send_header(name.replace("_", "-"), str(text))
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def refuse(self, status, reason="", text="refused"):
        self.reply(status, {"error": {"code": status, "message": text, "errors": [{"reason": reason, "message": text}]}},
                   **({"Location": self.server.redirect} if status < 400 else {}))

    def cut(self):
        self.close_connection = True
        self.connection.close()

    def do_GET(self):
        self.answer("GET")

    def do_POST(self):
        self.answer("POST")

    def do_PUT(self):
        self.answer("PUT")

    def answer(self, method):
        server = self.server
        address = urllib.parse.urlsplit(self.path)
        path, query = address.path, dict(urllib.parse.parse_qsl(address.query))
        if method == "PUT":
            server.requests.append((method, path, query, dict(self.headers), b""))
            return self.receive(query)
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        server.requests.append((method, path, query, dict(self.headers), body))
        if path in ("/token", "/revoke"):
            return getattr(self, path[1:])(dict(urllib.parse.parse_qsl(body.decode())))
        if not self.allowed():
            return self.refuse(401, "authError")
        name = {"/upload/videos": "insert", "/upload/captions": "captions", "/upload/thumbnails/set": "thumbnail"}.get(
            path, method.lower() + "_" + path.rsplit("/", 1)[-1])
        if server.faults.get(name):
            status, *rest = server.faults[name].pop(0)
            return self.refuse(status, *rest) if status else self.cut()
        getattr(self, name)(query, body)

    def allowed(self):
        return self.headers.get("Authorization", "").removeprefix("Bearer ") in self.server.access

    # -- signing in
    def token(self, form):
        server = self.server
        if {key: form.get(key) for key in CLIENT} != CLIENT:
            return self.reply(401, {"error": "invalid_client"})
        given = {"expires_in": 3600, "token_type": "Bearer", "scope": server.scope}
        if form["grant_type"] == "authorization_code":
            asked = server.codes.pop(form["code"], {})
            proof = base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest()).rstrip(b"=").decode()
            if proof != asked.get("code_challenge") or form["redirect_uri"] != asked["redirect_uri"]:
                return self.reply(400, {"error": "invalid_grant"})
            given["refresh_token"] = f"refresh-{server.number()}-kept-secret"
            server.refresh.add(given["refresh_token"])
        elif form["refresh_token"] not in server.refresh:
            return self.reply(400, {"error": "invalid_grant"})
        given["access_token"] = f"access-{server.number()}-kept-secret"
        server.access.add(given["access_token"])
        self.reply(200, given)

    def revoke(self, form):
        self.server.revoked.append(form["token"])
        self.server.refresh.discard(form["token"])
        self.reply(200, {})

    # -- the video
    def insert(self, query, body):
        name = f"session{self.server.number()}"
        self.server.sessions[name] = {"about": json.loads(body), "data": bytearray(), "video": None,
                                      "size": int(self.headers["X-Upload-Content-Length"])}
        self.reply(200, Location=self.server.location or f"{self.server.service.upload}videos?upload_id={name}")

    def receive(self, query):
        server, length = self.server, int(self.headers["Content-Length"])
        session = server.sessions.get(query.get("upload_id"))
        span = re.fullmatch(r"bytes (?:\*|(\d+)-(\d+))/(\d+)", self.headers["Content-Range"])
        fault = server.faults["put"].pop(0) if server.faults.get("put") else None
        if fault or not self.allowed() or session is None:
            self.rfile.read(length)
            status, *rest = fault or ((401, "authError") if session else (404, "notFound"))
            return self.refuse(status, *rest) if status else self.cut()
        data = session["data"]
        if length:
            assert int(span[1]) == len(data) and int(span[2]) - int(span[1]) + 1 == length
            limit, server.drop_at = server.drop_at, None
            left = length if limit is None else min(length, limit)
            while left:
                block = self.rfile.read(min(left, 8192))
                if not block:
                    return None  # The program stopped sending.
                data += block
                left -= len(block)
                if server.on_bytes:
                    server.on_bytes(len(data))
            if limit is not None and limit < length:
                return self.cut()
        if len(data) == session["size"] and not session["video"]:
            video = {"id": f"video{server.number():06d}", "kind": "youtube#video", **session["about"]}
            session["video"] = server.videos[video["id"]] = video
            video["data"] = bytes(data)
            if server.lose_answer:
                server.lose_answer = False
                return self.cut()
        if session["video"]:
            return self.reply(200, {key: value for key, value in session["video"].items() if key != "data"})
        self.reply(308, **({"Range": f"bytes=0-{len(data) - 1}"} if data else {}))

    # -- everything else
    def get_channels(self, query, body):
        name, title = self.server.channel
        self.reply(200, {"items": [{"id": name, "snippet": {"title": title}}] if name else []})

    def get_playlists(self, query, body):
        self.reply(200, {"items": [{"id": name, "snippet": {"title": title}} for name, title in self.server.lists]})

    def get_playlistItems(self, query, body):
        there = (query["playlistId"], query["videoId"]) in self.server.entries
        self.reply(200, {"items": [{"id": "entry"}] if there else []})

    def post_playlistItems(self, query, body):
        about = json.loads(body)["snippet"]
        self.server.entries.append((about["playlistId"], about["resourceId"]["videoId"]))
        self.reply(200, {"id": "entry"})

    def get_videos(self, query, body):
        self.server.processing -= 1
        state = "processing" if self.server.processing >= 0 else "succeeded"
        self.reply(200, {"items": [{"id": name, "processingDetails": {"processingStatus": state}}
                                   for name in self.server.videos if name == query["id"]]})

    def captions(self, query, body):
        mark = re.search(r"boundary=(\S+)", self.headers["Content-Type"])[1].encode()
        about, text = (part.split(b"\r\n\r\n", 1)[1].removesuffix(b"\r\n") for part in body.split(b"--" + mark)[1:3])
        about = json.loads(about)["snippet"]
        if set(about) != {"videoId", "language", "name"} or not all(about.values()):
            return self.refuse(400, "invalidMetadata")
        if any(other["videoId"] == about["videoId"] for other, _ in self.server.captions):
            return self.refuse(409, "captionExists")
        self.server.captions.append((about, text))
        self.reply(200, {"id": "track"})

    def thumbnail(self, query, body):
        self.server.thumbnails.append((query["videoId"], self.headers["Content-Type"], body))
        self.reply(200, {"items": [{}]})
