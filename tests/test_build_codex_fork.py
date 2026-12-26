"""Offline checks for the Docker fork builder's pinned native inputs."""

import hashlib
import importlib.util
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("build_codex_fork", ROOT / "compile_codex_fork.py")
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


class SeparateLayerTests(unittest.TestCase):
    def test_compilation_publishes_files_independent_of_target_cache(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            workspace = source / "codex-rs"
            workspace.mkdir(parents=True)
            (workspace / "rust-toolchain.toml").write_text('[toolchain]\nchannel = "1.95.0"\n')
            target = root / "target"
            output = root / "compiled"

            def compile_command(command, **kwargs):
                if command[0] == "cargo":
                    for binary in builder.BINARIES:
                        executable = target / "release" / binary
                        executable.parent.mkdir(parents=True, exist_ok=True)
                        executable.write_bytes(binary.encode())
                        executable.chmod(0o755)

            artifacts = {kind: {"sha256": "0" * 64} for kind in ("archive", "binding")}
            with patch.dict(builder.os.environ, {"CARGO_TARGET_DIR": str(target)}), \
                 patch.object(builder, "run", side_effect=compile_command), \
                 patch.object(builder, "v8_artifacts", return_value=artifacts), \
                 patch.object(builder, "download_verified", return_value=root / "v8"), \
                 patch.object(builder.subprocess, "check_output", return_value="host: x86_64-unknown-linux-gnu\n"):
                builder.compile_fork(source, "amd64", "release", 2, root / "downloads", output)
            import shutil
            shutil.rmtree(target)
            for binary in builder.BINARIES:
                self.assertEqual((output / binary).read_bytes(), binary.encode())
                self.assertTrue((output / binary).stat().st_mode & 0o111)

    def test_packaging_prebuilt_files_never_invokes_compiler(self):
        spec = importlib.util.spec_from_file_location("package_fork", ROOT / "build-codex-fork.py")
        packager = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(packager)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            (source / "codex-rs").mkdir(parents=True)
            (source / "codex-rs/Cargo.toml").write_text("[workspace]\n")
            binaries = root / "binaries"
            binaries.mkdir()
            for binary in packager.BINARIES:
                (binaries / binary).write_bytes(b"prebuilt")
            with patch.object(packager, "compile_fork", side_effect=AssertionError("packaging must not compile")), \
                 patch.object(packager, "run") as run:
                packager.main(["--source", str(source), "--arch", "amd64",
                               "--binaries-dir", str(binaries), "--download-cache", str(root / "downloads"),
                               "--install-root", str(root / "package")])
            commands = [call.args[0] for call in run.call_args_list]
            self.assertFalse(any(str(command[0]) in ("cargo", "rustc", "rustup") for command in commands))
            self.assertTrue(any("build_codex_package.py" in str(arg) for command in commands for arg in command))


if __name__ == "__main__":
    unittest.main()
