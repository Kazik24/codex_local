#!/usr/bin/env python3
"""Build and install a canonical Linux package from the adjacent Codex fork."""

import argparse
import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import tomllib
import urllib.request


TARGETS = {
    "amd64": "x86_64-unknown-linux-gnu",
    "arm64": "aarch64-unknown-linux-gnu",
}
BINARIES = ("codex", "codex-code-mode-host", "codex-exec-server", "bwrap")


def v8_artifacts(module: Path, target: str) -> dict:
    """Use the fork's pinned URLs and hashes rather than upstream defaults."""
    artifacts = {}
    suffix = target.replace("-", "_")
    for block in re.findall(r"^http_file\(\n(.*?)^\)", module.read_text(), re.M | re.S):
        name = re.search(r'name\s*=\s*"([^"]+)"', block)
        if not name or not name[1].startswith("rusty_v8_"):
            continue
        for kind in ("archive", "binding"):
            if not name[1].endswith(f"_{suffix}_{kind}"):
                continue
            filename = re.search(r'downloaded_file_path\s*=\s*"([^"/]+)"', block)
            digest = re.search(r'sha256\s*=\s*"([0-9a-f]{64})"', block)
            url = re.search(r'"(https://[^"\s]+)"', block)
            if kind in artifacts or not all((filename, digest, url)):
                raise ValueError(f"Ambiguous or incomplete V8 {kind} for {target}")
            artifacts[kind] = {
                "filename": filename[1], "sha256": digest[1], "url": url[1],
            }
    if set(artifacts) != {"archive", "binding"}:
        raise ValueError(f"No pinned V8 archive/binding pair for {target}")
    return artifacts


def download_verified(artifact: dict, cache: Path) -> Path:
    destination = cache / f"{artifact['sha256']}-{artifact['filename']}"
    if destination.is_file():
        with destination.open("rb") as payload:
            if hashlib.file_digest(payload, "sha256").hexdigest() == artifact["sha256"]:
                return destination
    cache.mkdir(parents=True, exist_ok=True)
    for attempt in range(3):
        try:
            with tempfile.NamedTemporaryFile(dir=cache, delete=False) as output:
                temporary = Path(output.name)
                with urllib.request.urlopen(artifact["url"], timeout=120) as response:
                    while chunk := response.read(1024 * 1024):
                        output.write(chunk)
            with temporary.open("rb") as payload:
                actual = hashlib.file_digest(payload, "sha256").hexdigest()
            if actual != artifact["sha256"]:
                raise ValueError(f"SHA-256 mismatch for {artifact['filename']}")
            temporary.replace(destination)
            return destination
        except (OSError, ValueError):
            if attempt == 2:
                raise
            time.sleep(attempt + 1)
        finally:
            if "temporary" in locals():
                temporary.unlink(missing_ok=True)
    raise AssertionError("unreachable")


def run(command, *, cwd=None, env=None, quiet=False):
    print("+", " ".join(map(str, command)), flush=True)
    subprocess.run(
        list(map(str, command)), cwd=cwd, env=env, check=True,
        stdout=subprocess.DEVNULL if quiet else None,
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path(__file__).resolve().parent / "codex")
    parser.add_argument("--arch", choices=TARGETS, default=os.environ.get("TARGETARCH"), required="TARGETARCH" not in os.environ)
    parser.add_argument("--profile", choices=("release", "dev", "dev-small"), default="release")
    parser.add_argument("--jobs", type=int, default=2)
    parser.add_argument("--download-cache", type=Path, default=Path(tempfile.gettempdir()) / "codex-fork-downloads")
    parser.add_argument("--install-root", type=Path, default=Path("/opt/codex/packages/standalone"))
    args = parser.parse_args(argv)
    if args.jobs < 1:
        parser.error("--jobs must be positive")

    source = args.source.resolve()
    workspace = source / "codex-rs"
    target = TARGETS[args.arch]
    release = args.install_root.resolve() / "releases" / f"fork-{target}"
    if release.exists():
        parser.error(f"Installation destination already exists: {release}")
    if not (workspace / "Cargo.toml").is_file():
        parser.error("Codex submodule is missing; run git submodule update --init --recursive")

    # Verify the checked-in snapshot before any dependency acquisition or build.
    frozen = args.download_cache.resolve() / "unpacked-resources/frozen/2026-12-17"
    if frozen.exists():
        import shutil
        shutil.rmtree(frozen)
    run([sys.executable, Path(__file__).resolve().with_name("snapshot-archive.py"), "--extract", frozen])
    toolchain = tomllib.loads((workspace / "rust-toolchain.toml").read_text())["toolchain"]["channel"]
    run(["rustup", "toolchain", "install", toolchain, "--profile", "minimal", "--no-self-update"])
    compiler = subprocess.check_output(["rustc", f"+{toolchain}", "-vV"], text=True)
    if f"host: {target}" not in compiler.splitlines():
        parser.error(f"Build on the {args.arch} GNU platform; cross compilation is not supported")

    artifacts = v8_artifacts(source / "MODULE.bazel", target)
    archive = download_verified(artifacts["archive"], args.download_cache.resolve())
    binding = download_verified(artifacts["binding"], args.download_cache.resolve())
    target_dir = Path(os.environ.get("CARGO_TARGET_DIR", workspace / "target")).resolve()
    env = {
        **os.environ,
        "CODEX_REPO_ROOT": str(source),
        "CODEX_FROZEN_RESOURCES": str(frozen.parent),
        "CARGO_TARGET_DIR": str(target_dir),
        "RUSTY_V8_ARCHIVE": str(archive),
        "RUSTY_V8_ARCHIVE_SHA256": artifacts["archive"]["sha256"],
        "RUSTY_V8_SRC_BINDING_PATH": str(binding),
    }
    env.pop("V8_FROM_SOURCE", None)
    env.pop("RUSTY_V8_SKIP_DOWNLOAD", None)
    command = ["cargo", f"+{toolchain}", "build", "--locked", "--profile", args.profile, "--jobs", args.jobs]
    for binary in BINARIES:
        command.extend(["--bin", binary])
    run(command, cwd=workspace, env=env)

    output = target_dir / ("debug" if args.profile == "dev" else args.profile)
    release.parent.mkdir(parents=True, exist_ok=True)
    run([
        sys.executable, source / "scripts/build_codex_package.py",
        "--target", target, "--package-dir", release,
        "--entrypoint-bin", output / "codex",
        "--code-mode-host-bin", output / "codex-code-mode-host",
        "--exec-server-bin", output / "codex-exec-server",
        "--bwrap-bin", output / "bwrap", "--strip", "all",
    ], env=env)
    run([sys.executable, source / "scripts/frozen_snapshot.py", source,
         "--verify", "--snapshot", release / "codex-resources/frozen/2026-12-17"])
    current = args.install_root.resolve() / "current"
    current.unlink(missing_ok=True)
    current.symlink_to(release, target_is_directory=True)
    run([release / "bin/codex", "--version"])
    with tempfile.TemporaryDirectory(prefix="codex-package-check-") as home:
        run([release / "bin/codex", "-c", "sync.enabled=false", "features", "list"],
            env={**env, "CODEX_HOME": home}, quiet=True)


if __name__ == "__main__":
    main()
