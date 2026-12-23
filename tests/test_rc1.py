"""Regression checks for the RC packaging contract."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


class ReleaseCandidate(unittest.TestCase):
    def test_beta_upgrade_stable_and_rollback(self):
        from core.updater import APP_VERSION, is_newer_version
        self.assertEqual(APP_VERSION, "4.0.0-rc.6")
        for earlier in ("4.0.0-rc.5", "4.0.0-rc.4", "4.0.0-rc.3", "4.0.0-rc.2", "4.0.0-rc.1", "3.1.0", "4.0.0-alpha.6", "v4.0.0-beta.3"):
            self.assertTrue(is_newer_version(APP_VERSION, earlier))
            self.assertFalse(is_newer_version(earlier, APP_VERSION))
        self.assertTrue(is_newer_version("4.0.0"))
        self.assertTrue(is_newer_version("4.0.0-rc.7"))
        self.assertFalse(is_newer_version(APP_VERSION))

    def test_model_cache_isolated_by_hub_settings(self):
        import os
        from lyrics_aligner import is_whisper_model_cached
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {}, clear=False):
            for name in ("HF_HUB_CACHE", "HUGGINGFACE_HUB_CACHE"):
                os.environ.pop(name, None)
            os.environ["HF_HOME"] = folder
            self.assertFalse(is_whisper_model_cached("small"))
            snap = Path(folder) / "hub/models--Systran--faster-whisper-small/snapshots/test"
            snap.mkdir(parents=True)
            (snap / "model.bin").write_bytes(b"test")
            self.assertTrue(is_whisper_model_cached("small"))
            os.environ["HF_HUB_CACHE"] = str(Path(folder) / "other")
            self.assertFalse(is_whisper_model_cached("small"))

    def test_packaged_node_is_local_only(self):
        from core import remotion_bridge as bridge
        with tempfile.TemporaryDirectory() as temp, patch("sys.frozen", True, create=True), patch.object(
            bridge, "__file__", str(Path(temp) / "core" / "remotion_bridge.py")
        ), patch.object(bridge.shutil, "which", side_effect=AssertionError("External PATH used")):
            root = Path(temp)
            self.assertFalse(bridge.is_remotion_available())
            for name in ("node/node.exe", "remotion_renderer/src/index.ts", "remotion_renderer/node_modules/@remotion/cli/remotion-cli.js"):
                file = root / name
                file.parent.mkdir(parents=True, exist_ok=True)
                file.touch()
            self.assertEqual(bridge._node_executable(), str(root/"node/node.exe"))
            self.assertTrue(bridge.is_remotion_available())
