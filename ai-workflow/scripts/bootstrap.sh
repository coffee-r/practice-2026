#!/usr/bin/env bash
# DB の初期化と投入。使い方: scripts/bootstrap.sh [legacy|target|both]
# target はいまのスロット（EA_SLOT）の DB、legacy は共有の1つを初期化する。
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

MODE="${1:-both}"
if [[ "$MODE" == "legacy" || "$MODE" == "both" ]]; then
  # 採取の「今」が contracts/clock.env と同じでなければ止める（ずれた golden を取らない。target のテストはこの時刻で照合する）
  want="$(sed -n 's/^FAKETIME=//p' "$ROOT_DIR/contracts/clock.env")"
  got="$(dc_legacy exec -T legacy-app date -u '+%Y-%m-%d %H:%M:%S')"
  if [ "$got" != "$want" ]; then
    echo "legacy-app の時刻が固定されていない（${got}、期待は contracts/clock.env の ${want}）。" >&2
    echo "メインの作業ツリーで docker compose up -d --build legacy-app を流して作り直す" >&2
    exit 1
  fi
  dc_legacy exec -T legacy-app php index.php console install >/dev/null
fi
if [[ "$MODE" == "target" || "$MODE" == "both" ]]; then
  dc exec -T target-app php artisan migrate:fresh --seed --force >/dev/null
fi
echo "BOOTSTRAP_OK: mode=$MODE slot=$EA_SLOT"
