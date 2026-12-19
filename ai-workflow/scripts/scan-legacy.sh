#!/usr/bin/env bash
# 現行コードの地図（ファイル単位の被参照数と、関数単位の行の範囲と呼び出し）。結果は var/inventory/legacy-map.json。
# 構文解析は scripts/legacy_index.php（nikic/php-parser。target の vendor を借りる）。ホストに PHP がなければ target-app のコンテナで流す。
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
exec python3 "$ROOT_DIR/scripts/scan_legacy.py"
