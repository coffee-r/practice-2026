#!/usr/bin/env bash
# 昼の並列セッション用: チケットに着手の印を付け、ほかのセッションと夜間実行が同じチケットを取らないようにする。
# 印は作業ツリーをまたいで共有する（.git の中に置く）。
# 使い方: scripts/claim.sh <チケット> | --release <チケット> | --list
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
case "${1:-}" in
  --list) ls "$SHARED_STATE_DIR/claims" ;;
  --release) unclaim "$(basename "$2")"; echo "RELEASED: $(basename "$2")" ;;
  "") sed -n 2,4p "$0" | sed 's/^# \{0,1\}//'; exit 2 ;;
  *) if claim "$(basename "$1")"; then echo "CLAIMED: $(basename "$1")"; else echo "ほかのセッションが着手中: $(basename "$1")" >&2; exit 1; fi ;;
esac
