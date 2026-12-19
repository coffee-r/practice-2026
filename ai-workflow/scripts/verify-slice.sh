#!/usr/bin/env bash
# スライスの検証（照合と PHPUnit）。使い方: scripts/verify-slice.sh <slice>|_shared [--http]
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
"$ROOT_DIR/scripts/prepare-test-db.sh" >/dev/null
exec python3 "$ROOT_DIR/scripts/verify_slice.py" "$@"
