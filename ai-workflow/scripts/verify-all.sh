#!/usr/bin/env bash
# 全スライスの検証と集計。使い方: scripts/verify-all.sh [--mutation off|full] [--summary-only]
#   既定は --mutation off（照合と PHPUnit だけ）。結果は var/reports/status.tsv。
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
exec python3 "$ROOT_DIR/scripts/verify_all.py" "$@"
