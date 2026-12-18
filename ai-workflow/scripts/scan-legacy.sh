#!/usr/bin/env bash
# 現行コードの被参照数の調査。結果は var/inventory/legacy-map.json。
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
exec python3 "$ROOT_DIR/scripts/scan_legacy.py"
