"""The version check, for a public and for a private GitHub repository. Nothing here connects to GitHub."""
import contextlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import unittest
from unittest import mock
import urllib.error

from core import updater


def github(*answers):
    """Let GitHub give these answers in turn: a status code, an exception or the data of a good reply."""
    replies = []
    for answer in answers:
        if isinstance(answer, int):
            answer = urllib.error.HTTPError("https://api.github.com/", answer, "refused", {}, None)
            answer.close()  # There is nothing to read, and leaving it open brings a warning.
        elif not isinstance(answer, Exception):
            answer = io.BytesIO(json.dumps(answer).encode())
        replies.append(answer)
    return mock.patch("urllib.request.urlopen", side_effect=replies)


def git_finds(tags):
    return mock.patch.object(updater, "_tags_from_git", return_value=tags)


class UpdateCheck(unittest.TestCase):
    def test_public_release(self):
        page = "https://github.com/x/y/releases/tag/v4.1.0"
        with github({"tag_name": "v4.1.0", "html_url": page}), git_finds(None) as git:
            found = updater.check_github_update("4.0.0")
        self.assertEqual((found["ok"], found["has_update"], found["latest"], found["url"]), (True, True, "v4.1.0", page))
        self.assertNotIn("登入", found["message"])
        git.assert_not_called()

    def test_public_tags_without_a_release(self):
        tags = [{"name": name} for name in ("v4.0.0-rc.9", "notes", "v4.0.0-rc.10", "v3.5.0")]
        with github(404, tags), git_finds(None) as git:
            found = updater.check_github_update("4.0.0-rc.9")
        self.assertEqual((found["has_update"], found["latest"]), (True, "v4.0.0-rc.10"))
        git.assert_not_called()

    def test_private_repository(self):
        with github(404, 404), git_finds(["v3.5.0", "v4.0.0-rc.10", "v4.0.0-rc.9", "notes"]):
            newer = updater.check_github_update("4.0.0-rc.6")
        self.assertEqual((newer["ok"], newer["has_update"], newer["latest"]), (True, True, "v4.0.0-rc.10"))
        self.assertIn("瀏覽器要先登入 GitHub", newer["message"])  # The page is a 404 for everybody else.
        for tags in (["v3.5.0"], ["notes"], []):
            with self.subTest(tags), github(404, 404), git_finds(tags):
                same = updater.check_github_update("4.0.0-rc.6")
                self.assertEqual((same["ok"], same["has_update"]), (True, False))
                self.assertIn("目前已是最新版本", same["message"])

    def test_private_repository_git_cannot_read(self):
        with github(404, 404), git_finds(None):
            found = updater.check_github_update("4.0.0-rc.6")
        self.assertEqual((found["ok"], found["has_update"]), (False, False))
        self.assertIn("安裝 git", found["message"])
        self.assertNotIn("404", found["message"])

    def test_other_trouble_does_not_mean_private(self):
        for trouble in (urllib.error.URLError("offline"), TimeoutError("slow"), 403, 500):
            with self.subTest(trouble), github(404, trouble), git_finds(["v9.0.0"]) as git:
                found = updater.check_github_update("4.0.0-rc.6")
                self.assertEqual((found["ok"], found["has_update"]), (False, False))
                self.assertIn("無法連線", found["message"])
                git.assert_not_called()


@unittest.skipUnless(shutil.which("git"), "git is not installed")
class TagsFromGit(unittest.TestCase):
    """The real git, sent to this computer instead of GitHub."""

    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True)))

    def instead_of_github(self, base, *config):
        config = [(f"url.{base}.insteadOf", "https://github.com/"), *config]
        env = {"GIT_CONFIG_COUNT": str(len(config))}
        for n, (key, value) in enumerate(config):
            env |= {f"GIT_CONFIG_KEY_{n}": key, f"GIT_CONFIG_VALUE_{n}": value}
        return mock.patch.dict(os.environ, env)

    def test_reads_the_tags(self):
        repo = self.folder / f"{updater.GITHUB_REPO}.git"

        def git(*args):
            return subprocess.run(["git", *args], input=b"", capture_output=True, check=True).stdout.decode().strip()

        git("init", "--bare", str(repo))
        thing = git("-C", str(repo), "hash-object", "-w", "--stdin")
        for tag in ("v3.5.0", "v4.0.0-rc.10"):
            git("-C", str(repo), "tag", tag, thing)
        with self.instead_of_github(self.folder.as_posix() + "/"):
            self.assertEqual(updater._tags_from_git(), ["v3.5.0", "v4.0.0-rc.10"])
        with self.instead_of_github(self.folder.as_posix() + "/missing/"):
            self.assertIsNone(updater._tags_from_git())

    def test_silent_server(self):
        # Only git itself is ended at the time limit. Waiting for the helper it started would take much longer.
        with socket.create_server(("127.0.0.1", 0)) as server:
            with self.instead_of_github(f"http://127.0.0.1:{server.getsockname()[1]}/"):
                start = time.monotonic()
                self.assertIsNone(updater._tags_from_git(1))
                self.assertLess(time.monotonic() - start, 8)

    def test_nobody_is_asked_to_sign_in(self):
        class Locked(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(401)
                self.send_header("WWW-Authenticate", 'Basic realm="test"')
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *args):
                pass

        helper, window, shown = (self.folder / name for name in ("helper.txt", "window.sh", "shown.txt"))
        window.write_text(f"#!/bin/sh\necho x > '{shown.as_posix()}'\n")
        window.chmod(0o700)
        with ThreadingHTTPServer(("127.0.0.1", 0), Locked) as server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            with self.instead_of_github(
                f"http://127.0.0.1:{server.server_port}/",
                ("credential.helper", ""),  # Leave out the one of this computer.
                ("credential.helper", f"!echo $GCM_INTERACTIVE $GIT_TERMINAL_PROMPT > '{helper.as_posix()}'; :"),
                ("core.askPass", window.as_posix()),
            ):
                self.assertIsNone(updater._tags_from_git())
            server.shutdown()
        self.assertEqual(helper.read_text().split(), ["never", "0"])
        self.assertFalse(shown.exists())

    def test_git_in_the_current_folder_is_not_run(self):
        (self.folder / ("git.exe" if os.name == "nt" else "git")).write_bytes(b"")
        with mock.patch.dict(os.environ, {"PATH": str(self.folder)}), contextlib.chdir(self.folder), \
                mock.patch.object(subprocess, "run") as run:
            self.assertIsNone(updater._tags_from_git())
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
