#!/usr/bin/env bash
# Node tooling versions observed in the target image.
set -euo pipefail

npm install -g pnpm@"${PNPM_VERSION:?PNPM_VERSION is required}"
curl -fsSL https://bun.sh/install | bash -s -- "bun-v${BUN_VERSION:?BUN_VERSION is required}"

export PATH="/root/.bun/bin:${PATH}"

command -v node >/dev/null
command -v npm >/dev/null
command -v pnpm >/dev/null
command -v bun >/dev/null
node --version
npm --version
pnpm --version
bun --version
