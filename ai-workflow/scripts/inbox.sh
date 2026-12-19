#!/usr/bin/env bash
# 人間向け: inbox/ の判断待ちを1件数行で一覧する。チケットを開かずに答えられる。
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
exec python3 "$ROOT_DIR/scripts/tasks.py" inbox
