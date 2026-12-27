#!/usr/bin/env python3
"""Build and install a canonical Linux package from the adjacent Codex fork."""

import argparse
import os
from pathlib import Path
import sys
import tempfile

from compile_codex_fork import BINARIES, TARGETS, compile_fork, run


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path(__file__).resolve().parent / "codex")
    parser.add_argument("--arch", choices=TARGETS, default=os.environ.get("TARGETARCH"), required="TARGETARCH" not in os.environ)
    parser.add_argument("--profile", choices=("release", "dev", "dev-small"), default="release")
    parser.add_argument("--jobs", type=int, default=2)
    parser.add_argument("--linker", choices=("lld", "mold"), default="lld")
    parser.add_argument("--download-cache", type=Path, default=Path(tempfile.gettempdir()) / "codex-fork-downloads")
    parser.add_argument("--install-root", type=Path, default=Path("/opt/codex/packages/standalone"))
    parser.add_argument("--binaries-dir", type=Path, help="Package prebuilt executables without invoking Rust or Cargo")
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
    output = args.binaries_dir
    if output is None:
        output = compile_fork(source, args.arch, args.profile, args.jobs,
                              args.download_cache, args.download_cache.resolve() / "compiled",
                              linker=args.linker)
    output = output.resolve()
    for binary in BINARIES:
        if not (output / binary).is_file():
            parser.error(f"Missing prebuilt executable: {output / binary}")
    env = {
        **os.environ,
        "CODEX_REPO_ROOT": str(source),
        "CODEX_FROZEN_RESOURCES": str(frozen.parent),
    }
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
