#!/usr/bin/env bash
# 夜間の重い検証。推論は使わない（AI の仕事はループ: scripts/migrate.sh start）。
#   1. ゴールデンの採取（シナリオが変わったスライスだけ）。変われば主ツリーのブランチにコミットする
#   2. 全スライスのフル検証（変異を含む）。結果は var/reports に残り、ループの next がそこから仕事を導く
#
# 使い方: scripts/nightly.sh [--skip-capture]
# 環境変数:
#   NIGHTLY_SLOT   検証に使うスロット（既定 9）。スロット0（人が見ている主ツリーの DB）は初期化しない
#   EA_NOTIFY_CMD  最後に結果の1行を標準入力で渡すコマンド（通知用）
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
cd "$ROOT_DIR"
[ "$ROOT_DIR" = "$MAIN_DIR" ] || { echo "メインの作業ツリーで実行する" >&2; exit 1; }

SKIP_CAPTURE=0
for a in "$@"; do
  case "$a" in
    --skip-capture) SKIP_CAPTURE=1 ;;
    *) echo "不明な引数: $a" >&2; exit 2 ;;
  esac
done
TODAY="$(date +%F)"
LOG_DIR="$ROOT_DIR/var/reports/nightly/$TODAY"
mkdir -p "$LOG_DIR"
note() { echo "$(date +%T) $*"; }

if [ "$SKIP_CAPTURE" = 0 ]; then
  note "1. ゴールデンの採取"
  if scripts/capture-golden.sh --changed > "$LOG_DIR/capture.log" 2>&1; then
    # ループの取り込みと同じロックの下でコミットする（主ツリーのブランチを同時に動かさない）
    python3 scripts/loop.py commit "ai-workflow: ゴールデンの採取（夜間）" contracts
  else
    note "ゴールデンの採取が失敗した（$LOG_DIR/capture.log）"
  fi
fi

note "2. フル検証（スロット ${NIGHTLY_SLOT:-9}）"
export EA_SLOT="${NIGHTLY_SLOT:-9}"
scripts/slot.sh up > "$LOG_DIR/slot.log" 2>&1 || { note "スロットの起動に失敗した（$LOG_DIR/slot.log）"; exit 1; }
scripts/verify-all.sh --mutation full > "$LOG_DIR/verify-all.log" 2>&1 || true
summary="$(tail -1 "$LOG_DIR/verify-all.log")"
note "$summary"
if [ -n "${EA_NOTIFY_CMD:-}" ]; then echo "夜間の検証 $TODAY: $summary" | sh -c "$EA_NOTIFY_CMD" || true; fi
