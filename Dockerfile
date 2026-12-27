# syntax=docker/dockerfile:1
# Reconstructed from image config sha256:dbe27043c63409547b7b5d2ee50d0e80557f9e483ce1b8fa9447573aa27f3a30
# Pinned-release mode reproduces Codex 0.169.0; the default builds the local fork.
# Upstream source: https://github.com/sayem314/ai-agents/tree/1efd691294b852edae0200fc9c863cf8ccbe187f/docker
# Combines the original lang-full and Codex Dockerfiles into one build.
# Rust is installed with rustup on Bookworm independently of Rust image tags.
# Build: docker build --pull --platform=linux/amd64 -t ai-agents-codex:reconstructed .
# Pin Rust with --build-arg RUST_VERSION=1.100.0.
# Use --build-arg CODEX_SOURCE=pinned for the release instead of the fork.
# Recreates installed software/configuration; timestamps, apt packages and
# installer-generated state prevent a guarantee of the original image ID.
ARG CODEX_SOURCE=fork

FROM node:24-bookworm@sha256:9d266751ca3d7fdbe651c878ffd5ad0a42fed49a18c283509267c97f025b7496 AS node
ARG PNPM_VERSION=12.18.0
ARG BUN_VERSION=1.4.4
ENV PATH="/root/.bun/bin:${PATH}"
COPY install-node-tooling.sh /tmp/install-node-tooling.sh
RUN bash /tmp/install-node-tooling.sh && rm /tmp/install-node-tooling.sh

FROM golang:1.26-bookworm@sha256:dc40a13b61304647ed7e5d581d246b86413dfc29d63c6d018310feb93cd98fc0 AS go

FROM debian:bookworm-slim AS rust
ARG RUST_VERSION=stable
ENV RUSTUP_HOME=/usr/local/rustup \
    CARGO_HOME=/usr/local/cargo \
    PATH="/usr/local/cargo/bin:${PATH}"
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl \
    && rm -rf /var/lib/apt/lists/* \
    && curl --proto '=https' --tlsv1.2 -fsSLo /tmp/rustup-init.sh https://sh.rustup.rs \
    && sh /tmp/rustup-init.sh -y --no-modify-path --profile minimal \
        --default-toolchain "${RUST_VERSION}" \
        --component rustfmt --component clippy --component rust-src \
    && rm /tmp/rustup-init.sh \
    && rustc --version && cargo --version && rustfmt --version

FROM python:3.14-bookworm@sha256:3fe825da0a80fa8e2cd79baadeb76b03c0ddf3d6cdbc8346778a0208b9d6038c AS lang
ARG PLAYWRIGHT_VERSION=1.65.0

ENV DEBIAN_FRONTEND=noninteractive \
    LANG=C.UTF-8 \
    LC_ALL=C.UTF-8 \
    TERM=xterm-256color \
    UV_VERSION=0.11.18 \
    GOPATH=/go \
    RUSTUP_HOME=/usr/local/rustup \
    CARGO_HOME=/usr/local/cargo \
    PATH="/usr/local/bin:/usr/local/node-runtime/bin:/root/.bun/bin:/root/.local/bin:/usr/local/go/bin:/go/bin:/usr/local/cargo/bin:${PATH}"

COPY install-agent-deps.sh /tmp/install-agent-deps.sh
RUN bash /tmp/install-agent-deps.sh && rm /tmp/install-agent-deps.sh \
    && curl -LsSf "https://astral.sh/uv/${UV_VERSION}/install.sh" | sh \
    && apt-get update \
    && apt-get install -y --no-install-recommends clang lld \
    && rm -rf /var/lib/apt/lists/*

# Full Node tree under a separate prefix — partial bin/lib copies break npm/pnpm shims.
COPY --from=node /usr/local /usr/local/node-runtime
COPY --from=node /root/.bun /root/.bun

COPY --from=go /usr/local/go /usr/local/go
RUN mkdir -p /go/bin

COPY --from=rust /usr/local/cargo /usr/local/cargo
COPY --from=rust /usr/local/rustup /usr/local/rustup

COPY install-playwright.sh /tmp/install-playwright.sh
RUN bash /tmp/install-playwright.sh && rm /tmp/install-playwright.sh

RUN node --version && npm --version && pnpm --version && bun --version \
    && python3 --version | grep -qE '^Python 3\.14\.' \
    && go version \
    && rustc --version && cargo --version && rustfmt --version \
    && uv --version \
    && playwright --version

COPY install-login-path.sh /tmp/install-login-path.sh
RUN bash /tmp/install-login-path.sh && rm /tmp/install-login-path.sh \
    && bash -lc 'command -v node playwright go uv >/dev/null'

LABEL org.opencontainers.image.title="ai-agents-lang-full"

FROM lang AS codex-pinned

ARG TARGETARCH
ARG CODEX_VERSION=0.169.0

ENV PATH="/root/.local/bin:${PATH}"

COPY install-codex.sh /tmp/install-codex.sh
RUN chmod +x /tmp/install-codex.sh \
    && CODEX_VERSION="${CODEX_VERSION}" TARGETARCH="${TARGETARCH}" /tmp/install-codex.sh \
    && rm /tmp/install-codex.sh

FROM python:3.14-bookworm@sha256:3fe825da0a80fa8e2cd79baadeb76b03c0ddf3d6cdbc8346778a0208b9d6038c AS codex-compile

ENV RUSTUP_HOME=/usr/local/rustup \
    CARGO_HOME=/usr/local/cargo \
    PATH="/usr/local/cargo/bin:${PATH}"
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        build-essential pkg-config libssl-dev cmake libcap-dev git curl ca-certificates clang lld mold \
    && rm -rf /var/lib/apt/lists/* \
    && curl --proto '=https' --tlsv1.2 -fsSLo /tmp/rustup-init.sh https://sh.rustup.rs \
    && sh /tmp/rustup-init.sh -y --no-modify-path --default-toolchain none \
    && rm /tmp/rustup-init.sh

ARG TARGETARCH
ARG CODEX_BUILD_PROFILE=release
ARG CODEX_BUILD_JOBS
ARG CODEX_BUILD_LINKER=mold

COPY compile_codex_fork.py /tmp/
# Only compiler inputs affect this layer; snapshots and packaging helpers do not.
RUN --mount=type=bind,source=codex/codex-rs,target=/build/codex/codex-rs \
    --mount=type=bind,source=codex/MODULE.bazel,target=/build/codex/MODULE.bazel \
    --mount=type=cache,target=/usr/local/cargo/registry,sharing=locked \
    --mount=type=cache,target=/usr/local/cargo/git,sharing=locked \
    --mount=type=cache,id=codex-fork-rustup-${TARGETARCH},target=/usr/local/rustup,sharing=locked \
    --mount=type=cache,id=codex-fork-target-${TARGETARCH},target=/build/target,sharing=locked \
    --mount=type=cache,id=codex-fork-downloads-${TARGETARCH},target=/build/downloads,sharing=locked \
    CARGO_TARGET_DIR=/build/target python3 /tmp/compile_codex_fork.py \
        --source /build/codex --arch "${TARGETARCH}" \
        --profile "${CODEX_BUILD_PROFILE}" --jobs "${CODEX_BUILD_JOBS:-$(nproc)}" \
        --linker "${CODEX_BUILD_LINKER}" \
        --download-cache /build/downloads --output-dir /build/compiled

FROM lang AS codex-fork
ARG TARGETARCH
COPY build-codex-fork.py compile_codex_fork.py snapshot-archive.py /tmp/
# Executables are ordinary image-layer files, independent of Cargo cache mounts.
COPY --from=codex-compile /build/compiled /build/compiled
RUN --mount=type=bind,source=codex/scripts,target=/build/codex/scripts \
    --mount=type=bind,source=codex/codex-rs/Cargo.toml,target=/build/codex/codex-rs/Cargo.toml \
    --mount=type=bind,source=resources,target=/build/resources \
    CODEX_ARCHIVE_ROOT=/build python3 /tmp/build-codex-fork.py \
        --source /build/codex --arch "${TARGETARCH}" \
        --binaries-dir /build/compiled --download-cache /build/package-data

# BuildKit builds only the selected branch and its dependencies.
FROM codex-${CODEX_SOURCE} AS codex-selected

FROM lang AS final
ARG CODEX_SOURCE

ENV PATH="/root/.local/bin:${PATH}"

COPY --from=codex-selected /opt/codex /opt/codex
RUN apt-get update \
    && apt-get install -y --no-install-recommends libcap2 \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir -p /root/.local/bin \
    && ln -s /opt/codex/packages/standalone/current/bin/codex /root/.local/bin/codex \
    && codex --version

COPY install-login-path.sh /tmp/install-login-path.sh
RUN bash /tmp/install-login-path.sh && rm /tmp/install-login-path.sh

WORKDIR /workspace
ENTRYPOINT ["codex"]
CMD []

LABEL org.opencontainers.image.title="ai-agents-codex"
LABEL ai-agents.codex.source="${CODEX_SOURCE}"
