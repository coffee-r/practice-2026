#!/usr/bin/env bash
# ゴールデンの採取。使い方: scripts/capture-golden.sh <slice>... | --changed | --all | --check
# legacy は1つを共有しているので、作業ツリーをまたいでロックを取って直列に採取する。
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
if [ "${1:-}" = "--check" ]; then exec python3 "$ROOT_DIR/scripts/capture_golden.py" --check; fi
if [ "${1:-}" = "--summary" ]; then exec python3 "$ROOT_DIR/scripts/capture_golden.py" "$@"; fi
with_lock legacy python3 "$ROOT_DIR/scripts/capture_golden.py" "$@"
