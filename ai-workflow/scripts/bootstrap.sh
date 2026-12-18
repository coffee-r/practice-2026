#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

MODE="${1:-both}"

if [[ "$MODE" == "legacy" || "$MODE" == "both" ]]; then
  docker compose exec -T legacy-app php index.php console install >/dev/null
fi

if [[ "$MODE" == "target" || "$MODE" == "both" ]]; then
  docker compose exec -T target-app php artisan migrate:fresh --seed --force >/dev/null
fi

echo "BOOTSTRAP_OK: mode=$MODE"
