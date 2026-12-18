#!/usr/bin/env bash
# DB の初期化と投入。使い方: scripts/bootstrap.sh [legacy|target|both]
# target はいまのスロット（EA_SLOT）の DB、legacy は共有の1つを初期化する。
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

MODE="${1:-both}"
if [[ "$MODE" == "legacy" || "$MODE" == "both" ]]; then
  dc_legacy exec -T legacy-app php index.php console install >/dev/null
fi
if [[ "$MODE" == "target" || "$MODE" == "both" ]]; then
  dc exec -T target-app php artisan migrate:fresh --seed --force >/dev/null
fi
echo "BOOTSTRAP_OK: mode=$MODE slot=$EA_SLOT"
