#!/usr/bin/env bash
# DB の初期化と投入。使い方: scripts/bootstrap.sh [legacy|target|both]
# target はいまのスロット（EA_SLOT）の DB、legacy は共有の1つを初期化する。
# EA_SEED_SLICE=<slice> なら、そのスライスの slice.json の seeds（data/contracts/seeds/ の仮想データ）を両方に足す。
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

MODE="${1:-both}"
if [[ "$MODE" == "legacy" || "$MODE" == "both" ]]; then
  # 採取の「今」が data/contracts/clock.env と同じでなければ止める（ずれた golden を取らない。target のテストはこの時刻で照合する）
  want="$(sed -n 's/^FAKETIME=//p' "$ROOT_DIR/data/contracts/clock.env")"
  got="$(dc_legacy exec -T legacy-app date -u '+%Y-%m-%d %H:%M:%S')"
  if [ "$got" != "$want" ]; then
    echo "legacy-app の時刻が固定されていない（${got}、期待は data/contracts/clock.env の ${want}）。" >&2
    echo "メインの作業ツリーで scripts/bootstrap.sh を流す前に、source scripts/lib.sh && dc_legacy up -d --build legacy-app で作り直す（EA_FAKETIME を渡すため素の docker compose では作らない）" >&2
    exit 1
  fi
  dc_legacy exec -T legacy-app php index.php console install >/dev/null
  # 回数制限（120秒に100回、rate_limit_helper.php）の記録を消す。期限を偽の時刻で数えるので、時計がほぼ止まった
  # 採取では期限が切れず、たまると全部 429 になる。初期化のたびに消し、採取と変異の再生ではシナリオごとにも消す。
  # Login の login_attempts_* のようにコントローラーが独自に数える記録もあるので、index.html と .htaccess 以外は全部消す
  dc_legacy exec -T legacy-app sh -c 'find storage/cache -type f ! -name index.html ! -name .htaccess -delete'
  if [ -n "${EA_SEED_SLICE:-}" ]; then
    python3 "$ROOT_DIR/scripts/seeds.py" sql --slice "$EA_SEED_SLICE" \
      | dc_legacy exec -T legacy-db sh -c 'mariadb -uroot -psecret easyappointments'
  fi
fi
if [[ "$MODE" == "target" || "$MODE" == "both" ]]; then
  dc exec -T target-app php artisan migrate:fresh --seed --force >/dev/null
  if [ -n "${EA_SEED_SLICE:-}" ]; then
    seeds="$(python3 "$ROOT_DIR/scripts/seeds.py" names "$EA_SEED_SLICE")"
    if [ -n "$seeds" ]; then
      dc exec -T -e EA_SEEDS="$seeds" target-app php artisan db:seed --class='Database\Seeders\LegacyFixtureSeeder' --force >/dev/null
    fi
  fi
fi
echo "BOOTSTRAP_OK: mode=$MODE slot=$EA_SLOT"
