#!/usr/bin/env bash
# PHPUnit と Infection 用のテスト DB を用意する。マイグレーションが変わっていなければ何もしない（1秒未満）。
#   ea_target_test        PHPUnit と Infection の初回実行が使う
#   ea_target_test_1..N   Infection のスレッドごと（TEST_TOKEN）。ea_target_test をテンプレートに複製する
# テストは EA_TEST_DB_PREPARED=1 で動かし、migrate:fresh を飛ばす（target/tests/bootstrap.php）。
# 使い方: scripts/prepare-test-db.sh [--force]
# Oracle では DB の代わりにスキーマ（ユーザー）をスレッドごとに作る。docs/design/ORACLE.md を参照。
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

THREADS="${EA_TEST_THREADS:-8}"
BASE=ea_target_test
MARK="$SLOT_STATE_DIR/testdb-$COMPOSE_PROJECT_NAME.hash"
HASH="$(cat "$ROOT_DIR"/target/database/migrations/*.php | shasum | cut -c1-16)-$THREADS"
psql() { dc exec -T target-db psql -U laravel -d postgres -v ON_ERROR_STOP=1 -tAc "$1"; }

have="$(psql "select count(*) from pg_database where datname like '${BASE}_%'")"
if [ "${1:-}" != "--force" ] && [ -f "$MARK" ] && [ "$(cat "$MARK")" = "$HASH" ] && [ "$have" -ge "$THREADS" ]; then
  echo "TESTDB_OK: up to date"
  exit 0
fi

dc exec -T -e DB_DATABASE="$BASE" target-app php artisan migrate:fresh --force >/dev/null
for i in $(seq 1 "$THREADS"); do
  psql "drop database if exists ${BASE}_$i with (force)" >/dev/null 2>&1
  psql "create database ${BASE}_$i template $BASE" >/dev/null
done
echo "$HASH" > "$MARK"
echo "TESTDB_OK: prepared $BASE + $THREADS clones"
