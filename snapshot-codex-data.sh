#!/usr/bin/env bash
# Verify by default; acquisition is an explicit --create operation.
set -euo pipefail
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
exec python3 "$SCRIPT_DIR/snapshot-archive.py" "$@"
