#!/usr/bin/env bash
# いまの作業ツリーのスロット（target のコンテナ、ポート、DB）を操作する。
# 使い方: scripts/slot.sh up | down | info
#   up    コンテナを起動し、DB を初期化し、テスト DB を用意する。worktree で作業を始めるときに1回
#   down  コンテナと DB を消し、スロットの番号を返す
#   info  スロット番号、compose のプロジェクト名、ポートを表示する
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

case "${1:-info}" in
  up)
    if [ "$EA_SLOT" = 0 ]; then dc up -d --no-build >/dev/null 2>&1 || dc up -d >/dev/null
    else dc up -d --no-build target-app >/dev/null 2>&1 || dc up -d target-app >/dev/null; fi
    for _ in $(seq 1 60); do
      curl -s -o /dev/null "http://localhost:$TARGET_PORT/" && break; sleep 1
    done
    "$ROOT_DIR/scripts/bootstrap.sh" target >/dev/null
    "$ROOT_DIR/scripts/prepare-test-db.sh" >/dev/null
    echo "SLOT_UP: slot=$EA_SLOT project=$COMPOSE_PROJECT_NAME target=http://localhost:$TARGET_PORT"
    ;;
  down)
    [ "$EA_SLOT" = 0 ] && { echo "スロット0（メイン）は down しない。docker compose down を直接使う" >&2; exit 1; }
    dc down -v --remove-orphans >/dev/null 2>&1 || true
    rm -f "$SHARED_STATE_DIR/slots/$EA_SLOT" "$SLOT_STATE_DIR"/testdb-*.hash
    echo "SLOT_DOWN: slot=$EA_SLOT"
    ;;
  info)
    echo "slot=$EA_SLOT project=$COMPOSE_PROJECT_NAME target=http://localhost:$TARGET_PORT root=$ROOT_DIR"
    ;;
  *) echo "使い方: scripts/slot.sh up|down|info" >&2; exit 2 ;;
esac
