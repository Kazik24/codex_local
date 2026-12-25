# Local Codex image

The Docker build defaults to compiling the checked-out `codex` fork. The
`CODEX_SOURCE` build argument selects either `fork` or `pinned`.

```sh
git submodule update --init --recursive
docker build --platform=linux/amd64 -t local-codex .
```

To install the pinned upstream release instead:

```sh
docker build --platform=linux/amd64 \
  --build-arg CODEX_SOURCE=pinned \
  --build-arg CODEX_VERSION=0.169.0 \
  -t local-codex:pinned .
```

BuildKit builds only the selected branch. Pinned mode uses the existing
checksum-verified release installer and does not compile the fork.

| Build argument | Default | Applies to |
| --- | --- | --- |
| `CODEX_SOURCE` | `fork` | Selects the Codex installation |
| `CODEX_VERSION` | `0.169.0` | Pinned release |
| `CODEX_BUILD_PROFILE` | `release` | Fork Cargo profile: `release`, `dev` or the faster `dev-small` |
| `CODEX_BUILD_JOBS` | `2` | Fork compilation concurrency |
| `RUST_VERSION` | `1` | Image's general Rust tooling; fork compilation uses its own `rust-toolchain.toml` |

`build-codex-fork.py` runs inside the fork builder stage. It verifies
`resources/frozen/2026-12-17.tar.gz`, installs the fork's pinned Rust toolchain, downloads
the V8 archive/bindings pinned in its `MODULE.bazel`, and builds with
`cargo build --locked`. The fork's package assembler installs the CLI, code-mode
host, executor, bubblewrap, checksum-verified ripgrep and frozen resources.
Rust toolchains, Cargo dependencies, build outputs and V8 downloads use BuildKit caches.

The final image contains the selected package under
`/opt/codex/packages/standalone`, with `codex` on `PATH`. Source trees, Cargo build
outputs and builder-only dependencies are not copied into the final image.
The Docker context excludes the fork's Git metadata and generated build caches.

Fork builds preserve normal sync defaults. To freeze all configured remote sync
categories at launch:

```sh
docker run --rm -it \
  -v "$HOME/.codex:/root/.codex" \
  local-codex -c sync.enabled=false
```

The packaged snapshot is available independently of the mounted Codex home.
See [the fork's sync documentation](codex/docs/FROZEN-SYNC.md) for individual
controls and frozen-data behavior.

Snapshots are stored as deterministic `.tar.gz` archives with SHA-256 sidecars
and readable manifests. The Docker helper extracts and verifies them in its
build cache; the installed package contains regular frozen files.

```sh
./snapshot-codex-data.sh --verify
./snapshot-codex-data.sh --create 2026-12-18
./snapshot-codex-data.sh --extract resources/frozen/2026-12-17
```

Extraction is explicit for source builds. Extracted snapshot directories are
ignored by Git. Acquisition refuses to overwrite an existing archive.

## Launch Codex in the current directory

Add this alias to `~/.bashrc` to launch the `local-codex` image in your current
working directory, sharing your Codex authentication and configuration:

```sh
alias codex='docker run -it --rm -w /workspace \
  -v "$PWD:/workspace" \
  -v "$HOME/.codex:/root/.codex" \
  -v "$HOME/.config/codex:/root/.config/codex" \
  local-codex --sandbox danger-full-access'
```

Reload your shell configuration with `source ~/.bashrc`, then run `codex` from
any project directory. Additional arguments are forwarded to Codex, for example
`codex -c sync.enabled=false`.

To freeze remote synchronization for every launch, add `-c sync.enabled=false`
to the alias command after the image name:

```sh
  local-codex --sandbox danger-full-access -c sync.enabled=false'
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

With the fork, `-c sync.enabled=false -c sync.model_catalog=true` freezes other
categories while allowing model discovery. Use `-c sync.force_disable=true`
for an unconditional kill switch that overrides all category exceptions.
