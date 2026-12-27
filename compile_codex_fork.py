#!/usr/bin/env python3
"""Compile Codex and publish executables without reading or packaging frozen data."""

import argparse
import hashlib
import os
from pathlib import Path
import re
import shlex
import shutil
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


def linker_environment(env, linker):
    env = dict(env)
    if linker not in ("lld", "mold"):
        raise ValueError(f"Unsupported linker: {linker}")
    driver = "ld.lld" if linker == "lld" else "mold"
    for executable in (driver, "clang", "readelf"):
        if not shutil.which(executable, path=env.get("PATH")):
            raise ValueError(f"The {linker} build requires {executable} on PATH")
    run([driver, "--version"], env=env)
    # Cargo gives encoded flags precedence. Preserve either form of user flags.
    if "CARGO_ENCODED_RUSTFLAGS" in env:
        flags = env["CARGO_ENCODED_RUSTFLAGS"].split("\x1f") if env["CARGO_ENCODED_RUSTFLAGS"] else []
    else:
        flags = shlex.split(env.get("RUSTFLAGS", ""))
    # Rust >=1.90 selects bundled LLD by default on x86_64 GNU targets.
    flags.extend(["-C", "linker=clang", "-C", "linker-features=-lld",
                  "-C", f"link-arg=-fuse-ld={linker}"])
    env.pop("RUSTFLAGS", None)
    env["CARGO_ENCODED_RUSTFLAGS"] = "\x1f".join(flags)
    return env


def verify_mold(executable):
    comments = subprocess.check_output(["readelf", "-p", ".comment", executable], text=True)
    if "mold" not in comments.lower():
        raise ValueError(f"Executable was not linked with mold: {executable}")
    print(f"Verified mold linker: {executable}", flush=True)


def compile_fork(source, arch, profile, jobs, download_cache, output_dir, linker="lld"):
    build_env = linker_environment(os.environ, linker)
    source = source.resolve()
    workspace = source / "codex-rs"
    target = TARGETS[arch]
    toolchain = tomllib.loads((workspace / "rust-toolchain.toml").read_text())["toolchain"]["channel"]
    run(["rustup", "toolchain", "install", toolchain, "--profile", "minimal", "--no-self-update"])
    compiler = subprocess.check_output(["rustc", f"+{toolchain}", "-vV"], text=True)
    if f"host: {target}" not in compiler.splitlines():
        raise ValueError(f"Build on the {arch} GNU platform; cross compilation is not supported")

    artifacts = v8_artifacts(source / "MODULE.bazel", target)
    archive = download_verified(artifacts["archive"], download_cache.resolve())
    binding = download_verified(artifacts["binding"], download_cache.resolve())
    target_dir = Path(os.environ.get("CARGO_TARGET_DIR", workspace / "target")).resolve()
    env = {
        **build_env,
        "CODEX_REPO_ROOT": str(source),
        "CARGO_TARGET_DIR": str(target_dir),
        "RUSTY_V8_ARCHIVE": str(archive),
        "RUSTY_V8_ARCHIVE_SHA256": artifacts["archive"]["sha256"],
        "RUSTY_V8_SRC_BINDING_PATH": str(binding),
    }
    env.pop("V8_FROM_SOURCE", None)
    env.pop("RUSTY_V8_SKIP_DOWNLOAD", None)
    command = ["cargo", f"+{toolchain}", "build", "--locked", "--profile", profile, "--jobs", jobs]
    for binary in BINARIES:
        command.extend(["--bin", binary])
    run(command, cwd=workspace, env=env)

    output = target_dir / ("debug" if profile == "dev" else profile)
    output_dir.mkdir(parents=True, exist_ok=True)
    for binary in BINARIES:
        if linker == "mold":
            verify_mold(output / binary)
        shutil.copy2(output / binary, output_dir / binary)
    return output_dir


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--arch", choices=TARGETS, required=True)
    parser.add_argument("--profile", choices=("release", "dev", "dev-small"), default="release")
    parser.add_argument("--jobs", type=int, default=2)
    parser.add_argument("--linker", choices=("lld", "mold"), default="lld")
    parser.add_argument("--download-cache", type=Path, default=Path("/build/downloads"))
    parser.add_argument("--output-dir", type=Path, default=Path("/build/compiled"))
    args = parser.parse_args(argv)
    if args.jobs < 1:
        parser.error("--jobs must be positive")
    compile_fork(args.source, args.arch, args.profile, args.jobs, args.download_cache, args.output_dir,
                 linker=args.linker)


if __name__ == "__main__":
    main()
