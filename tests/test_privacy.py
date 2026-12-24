import json
import logging
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
import zipfile


class Privacy(unittest.TestCase):
    def test_export_and_log(self):
        from core.config import save_json_atomic
        from core.credential_guard import SafeFormatter
        from core.projects import export_project_bundle_zip
        from core.gen_media import Job, Problem
        from check_secrets import RULES

        token = "AIza" + "Z" * 35
        self.assertTrue(RULES["Google API"].search(token.encode()))
        with self.assertRaises(Problem):
            Job("studio", "oops " + token)
        record = logging.LogRecord("test", 30, "", 1, "Authorization: Bearer %s %s",
                                   ("example-only", token), None)
        message = SafeFormatter().format(record)
        self.assertNotIn("example-only", message)
        self.assertNotIn(token, message)
        doc = {"session": {"extra": [{"apiKey": "secret", "note": token}]},
               "settings": {"gemini_api_key_enc": "secret", "fps": 24}}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "project.json"
            self.assertTrue(save_json_atomic(path, doc))
            out = Path(tmp) / "project.zip"
            export_project_bundle_zip(doc, str(out))
            with zipfile.ZipFile(out) as z:
                for data in (path.read_text("utf8"), z.read("project.dsp.json").decode()):
                    self.assertNotIn(token, data)
                    self.assertNotIn("secret", data)
                    self.assertEqual(json.loads(data)["settings"], {"fps": 24})
            doc["session"]["media_paths"] = [str(path)]
            with self.assertRaises(ValueError):
                export_project_bundle_zip(doc, str(out))

    def test_youtube_sign_in_is_never_exported_or_logged(self):
        from core.credential_guard import public_data, redact
        secret = "GOCSPX-" + "k" * 28
        doc = {"youtube_sign_in_enc": "dpapi:secret", "refresh_token": "secret", "note": secret, "title": "雨夜"}
        self.assertEqual(public_data(doc), {"note": public_data(secret), "title": "雨夜"})
        self.assertNotIn(secret, json.dumps(public_data(doc)))
        for line in (f"client_secret={secret}", "GET /?state=x&code=4/secret-code", "PUT /upload?upload_id=secret-session",
                     "code_verifier=secret-proof", f"oops {secret}"):
            self.assertNotRegex(redact(line), "secret-|kkkk", line)

    def test_no_plaintext_fallback_or_redirect(self):
        from core import config, gen_media as g
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, {"DREAMER_CONFIG_DIR": d}):
            with patch.object(config, "_protect_secret_str", return_value=""):
                self.assertFalse(config.save_gemini_api_key_secret("example"))
                self.assertFalse(Path(config.get_local_secrets_path()).exists())
        with patch.object(g.requests, "request") as req:
            headers = {"x-goog-api-key": "sample"}
            with self.assertRaises(g.Problem):
                g.request("https://generativelanguage.googleapis.com.invalid/", headers)
            req.assert_not_called()
            req.return_value.status_code = 302
            with self.assertRaises(g.Problem):
                g.request(g.STUDIO + "/models", headers)
            self.assertFalse(req.call_args.kwargs["allow_redirects"])

    def test_alignment_is_exclusive(self):
        from studio import align_mixin as am
        win = Mock()
        win.is_aligning = True
        with patch.object(am, "HAS_ALIGNER", True), patch.object(win, "_start_bg_thread") as worker:
            am.AlignMixin.start_missing_lyrics_thread(win)
            am.AlignMixin.start_ai_align_thread(win)
            worker.assert_not_called()
        with patch.object(am.lyrics_aligner, "align_lyrics") as align:
            am.AlignMixin._run_ai_align(win, "sample", "line", "en", "small", False, False)
            self.assertIs(align.call_args.kwargs["detect_missing"], False)
