#!/usr/bin/env bash
# スライスの検証。使い方: scripts/verify-slice.sh <slice> [--mutation off|full|recheck]
#   既定は --mutation off（照合と PHPUnit だけ）。変異の全体（full）は夜に scripts/migrate/z-golden-mutate.sh が流す。
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
"$ROOT_DIR/scripts/prepare-test-db.sh" >/dev/null
exec python3 "$ROOT_DIR/scripts/verify_slice.py" "$@"
