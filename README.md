# Local Codex image

The Docker build defaults to compiling the checked-out `codex` fork. The
`CODEX_SOURCE` build argument selects either `fork` or `pinned`.

```sh
git submodule update --init --recursive
docker build -t no-sync-codex --progress=plain .
```

To install the pinned upstream release instead:

```sh
docker build --platform=linux/amd64 --progress=plain \
  --build-arg CODEX_SOURCE=pinned \
  --build-arg CODEX_VERSION=0.169.0 \
  -t no-sync-codex:pinned .
```

BuildKit builds only the selected branch. Pinned mode uses the existing
checksum-verified release installer and does not compile the fork.

| Build argument | Default | Applies to |
| --- | --- | --- |
| `CODEX_SOURCE` | `fork` | Selects the Codex installation |
| `CODEX_VERSION` | `0.169.0` | Pinned release |
| `CODEX_BUILD_PROFILE` | `release` | Fork Cargo profile: `release`, `dev` or the faster `dev-small` |
| `CODEX_BUILD_JOBS` | Available logical CPUs (`nproc`) | Fork compilation concurrency; override with `--build-arg CODEX_BUILD_JOBS=<num>` |
| `CODEX_BUILD_LINKER` | `mold` | Use mold or select `lld` for LLVM LLD |
| `RUST_VERSION` | `stable` | Rustup toolchain for the image's general Rust tooling; fork compilation uses its own `rust-toolchain.toml` |

The Rust stage uses `debian:bookworm-slim` and installs Rust through rustup,
so it does not depend on a matching `rust:<version>-bookworm` image being published.
`stable` selects the latest stable toolchain when the installation layer runs;
Docker can reuse a cached layer on subsequent builds. Refresh it explicitly with:

```sh
docker build -t no-sync-codex --progress=plain --pull --no-cache-filter rust .
```

To select an exact published Rust release, pass `--build-arg RUST_VERSION=1.100.0`.
The fork compiler remains pinned separately by `codex/codex-rs/rust-toolchain.toml`.

The independent `codex-compile` stage runs `compile_codex_fork.py` on a minimal
Bookworm builder. Its inputs are the compiler helper, `codex/codex-rs`,
`codex/MODULE.bazel` (the pinned V8 archive/bindings), architecture, build profile
and job count. It installs the fork's pinned Rust toolchain and uses
`cargo build --locked`. The four resulting executables are saved as regular
files in the compiled image layer, outside the Cargo cache mounts.

The `codex-fork` stage runs `build-codex-fork.py --binaries-dir` to package those
executables with the verified `resources/frozen/2026-12-17.tar.gz` snapshot and
checksum-verified ripgrep. This mode never invokes Cargo, rustc or rustup.
Changing snapshot data or packaging scripts reruns packaging while reusing the
compiled Docker layer, even if the Cargo target cache is empty. General Rust,
Node, Go and other runtime-image changes also leave compilation independent.
Compiler source/helper, native dependency, profile or architecture changes can
invalidate compilation; Rust toolchains, Cargo dependencies, build outputs and
V8 downloads still have BuildKit caches to accelerate that case. Removing the
compiled image-layer cache requires compiling again.

For native builds outside Docker, `build-codex-fork.py` without `--binaries-dir`
still compiles and packages the fork in one invocation.

Fork compilation uses mold by default. To use LLVM LLD instead:

```sh
docker build -t no-sync-codex --progress=plain --build-arg CODEX_BUILD_LINKER=lld .
```

The compiler stage installs Debian Bookworm's `mold` package. Selecting it uses
Clang as the linker driver, disables Rust's implicit LLD selection, and requests
mold explicitly. Existing Rust flags are preserved. The helper verifies mold's
signature in all four executables before publishing them. `lld` explicitly selects system LLD through Clang; native builds also accept `--linker mold`.
Switching linkers invalidates the compilation layer and changes Cargo's build
fingerprints. Snapshot packaging remains independent of linker selection.
Bookworm's packaged mold is older than the versions in recent mold benchmarks;
those benchmark speedups should not be assumed for this package.

The final image contains the selected package under
`/opt/codex/packages/standalone`, with `codex` on `PATH`. Source trees, Cargo build
outputs and builder-only dependencies are not copied into the final image.
The Docker context excludes the fork's Git metadata and generated build caches.

Fork builds preserve normal sync defaults. To freeze all configured remote sync
categories at launch:

```sh
docker run --rm -it \
  -v "$HOME/.codex:/root/.codex" \
  no-sync-codex -c sync.enabled=false
```

With this fork, `sync.enabled=false` also disables Codex analytics, built-in metrics,
custom OTEL exports and feedback uploads. `sync.telemetry=true` permits telemetry
as an explicit exception; `sync.force_disable=true` overrides that exception.

The packaged snapshot is available independently of the mounted Codex home.
See [the fork's sync documentation](codex/docs/FROZEN-SYNC.md) for individual
controls and frozen-data behavior.

Snapshots are stored as deterministic `.tar.gz` archives with SHA-256 sidecars
and readable manifests. The Docker helper extracts and verifies them in its
build cache; the installed package contains regular frozen files.

```sh
./snapshot-archive.py --verify
./snapshot-archive.py --create 2026-12-18
./snapshot-archive.py --extract resources/frozen/2026-12-17
```

Extraction is explicit for source builds. Extracted snapshot directories are
ignored by Git. Acquisition refuses to overwrite an existing archive.

## Launch Codex in the current directory

Add this alias to `~/.bashrc` to launch the `no-sync-codex` image in your current
working directory, sharing your Codex authentication and configuration:

```sh
alias codex='docker run -it --rm -w /workspace \
  -v "$PWD:/workspace" \
  -v "$HOME/.codex:/root/.codex" \
  -v "$HOME/.config/codex:/root/.config/codex" \
  no-sync-codex --sandbox danger-full-access'
```

Reload your shell configuration with `source ~/.bashrc`, then run `codex` from
any project directory. Additional arguments are forwarded to Codex, for example
`codex -c sync.enabled=false`.

To disable background syncs and telemetry for every launch while keeping model discovery and workspace routing enabled, add `-c sync.enabled=false`
to the alias command after the image name:

```sh
  no-sync-codex --sandbox danger-full-access -c sync.enabled=false'
```

## Clean up Docker build cache

Fork builds cache Rust toolchains, Cargo dependencies, V8 sources and compilation
outputs. This cache can grow to many gigabytes. Inspect Docker disk usage with:

```sh
docker system df
```

Remove unused build cache, including reusable compiler and download caches, with:

```sh
docker builder prune --all
```

Docker asks for confirmation. This leaves installed images and running containers
intact, but subsequent fork builds may need to download and compile dependencies
again. If you use a separate Buildx builder, prune its cache with
`docker buildx prune --all` instead.

With the fork, `-c sync.enabled=false` keeps model discovery and workspace routing
enabled by default. Add `-c sync.model_catalog=false` to freeze the model catalog.
Use `-c sync.force_disable=true`
for an unconditional kill switch that overrides all category exceptions.
