#!/usr/bin/env bash
# スライスの検証。使い方: scripts/verify-slice.sh <slice> [--mutation off|diff|full] [--base <ref>]
#   既定は --mutation diff（base からの変更ファイルだけを変異させる）。全体は夜間に full で流す。
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
"$ROOT_DIR/scripts/prepare-test-db.sh" >/dev/null
exec python3 "$ROOT_DIR/scripts/verify_slice.py" "$@"
