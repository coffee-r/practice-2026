#!/usr/bin/env bash
# 人間向け: docs/handoff/ の申し送り（判断待ち）を1件数行で一覧する。チケットを開かずに答えられる。
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
exec python3 "$ROOT_DIR/scripts/handoff.py" inbox
