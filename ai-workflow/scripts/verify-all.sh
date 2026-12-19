#!/usr/bin/env bash
# 全スライスの検証と集計。使い方: scripts/verify-all.sh [--mutation off|diff|full] [--summary-only]
#   既定は --mutation full（夜間向け）。結果は var/reports/status.tsv。
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
exec python3 "$ROOT_DIR/scripts/verify_all.py" "$@"
