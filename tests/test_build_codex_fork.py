"""Offline checks for the Docker fork builder's pinned native inputs."""

import hashlib
import importlib.util
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("build_codex_fork", ROOT / "build-codex-fork.py")
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)


class ForkBuilderTests(unittest.TestCase):
    def test_selects_both_pinned_inputs_for_each_supported_architecture(self):
        for target in builder.TARGETS.values():
            inputs = builder.v8_artifacts(ROOT / "codex/MODULE.bazel", target)
            self.assertEqual(set(inputs), {"archive", "binding"})
            for artifact in inputs.values():
                self.assertIn(target, artifact["filename"])
                self.assertTrue(artifact["url"].startswith("https://github.com/openai/codex/releases/"))
                self.assertRegex(artifact["sha256"], r"^[0-9a-f]{64}$")

    def test_verified_cache_is_offline_and_corrupted_cache_is_replaced(self):
        payload = b"pinned native input"
        artifact = {"filename": "v8.a.gz", "sha256": hashlib.sha256(payload).hexdigest(), "url": "https://example.invalid/v8"}
        with tempfile.TemporaryDirectory() as temporary:
            cache = Path(temporary)
            with patch.object(builder.urllib.request, "urlopen", return_value=io.BytesIO(payload)):
                destination = builder.download_verified(artifact, cache)
            with patch.object(builder.urllib.request, "urlopen", side_effect=AssertionError("offline cache")):
                self.assertEqual(builder.download_verified(artifact, cache), destination)
            destination.write_bytes(b"corrupted cache")
            with patch.object(builder.urllib.request, "urlopen", return_value=io.BytesIO(payload)) as fetch:
                self.assertEqual(builder.download_verified(artifact, cache).read_bytes(), payload)
                fetch.assert_called_once()

    def test_bad_digest_never_publishes_an_artifact(self):
        artifact = {"filename": "v8.a.gz", "sha256": "0" * 64, "url": "https://example.invalid/v8"}
        with tempfile.TemporaryDirectory() as temporary:
            cache = Path(temporary)
            with patch.object(builder.urllib.request, "urlopen", side_effect=lambda *a, **k: io.BytesIO(b"wrong")), patch.object(builder.time, "sleep"):
                with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
                    builder.download_verified(artifact, cache)
            self.assertEqual(list(cache.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
