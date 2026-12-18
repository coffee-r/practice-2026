#!/usr/bin/env bash
# 夜間実行: doing/ と ready/ のチケットを1件ずつ別々のセッションで処理し、
# verify-all.sh を通して、日報を tasks/inbox/ に書かせる。
#
# 使い方: scripts/nightly.sh [--dry-run]
#   --dry-run  処理する順番と前提の確認だけを表示し、claude は起動しない
#
# 環境変数:
#   NIGHTLY_HOURS  新しいチケットに着手してよい時間（既定 7）。過ぎたら日報を書いて終わる
#   CLAUDE_ARGS    claude -p に渡す追加の引数（権限モードなど）。何を許すかは利用者が決める
set -euo pipefail
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

DRY_RUN=0
[ "${1:-}" = "--dry-run" ] && DRY_RUN=1

HOURS="${NIGHTLY_HOURS:-7}"
TODAY="$(date +%F)"
LOG_DIR="var/reports/nightly/$TODAY"
DEADLINE=$(( $(date +%s) + HOURS * 3600 ))
read -r -a EXTRA <<< "${CLAUDE_ARGS:-}"

# 中断したチケット（doing）を先に、次に ready を名前順で1件返す
next_ticket() {
  local dir f
  for dir in tasks/doing tasks/ready; do
    for f in "$dir"/*.md; do
      if [ -e "$f" ]; then echo "$f"; return; fi
    done
  done
}

run_claude() { # $1=プロンプト $2=ログ
  claude -p "$1" ${EXTRA[@]+"${EXTRA[@]}"} > "$2" 2>&1
}

if [ -n "$(git status --porcelain)" ]; then
  if [ "$DRY_RUN" = 1 ]; then
    echo "注意: 未コミットの変更がある。本番ではここで止まる。"
  else
    echo "未コミットの変更がある。コミットしてから実行する。" >&2
    exit 1
  fi
fi

if [ "$DRY_RUN" = 1 ]; then
  echo "着手の期限: ${HOURS}時間後"
  echo "処理する順番:"
  found=0
  for f in tasks/doing/*.md tasks/ready/*.md; do
    if [ -e "$f" ]; then echo "  $f"; found=1; fi
  done
  [ "$found" = 1 ] || echo "  （なし）"
  command -v claude > /dev/null && echo "claude: $(command -v claude)" || echo "claude が見つからない"
  exit 0
fi

mkdir -p "$LOG_DIR"
START_COMMIT="$(git rev-parse HEAD)"
STOP_REASON="処理するチケットがなくなった"
PROCESSED=""

while :; do
  ticket="$(next_ticket)"
  [ -z "$ticket" ] && break
  name="$(basename "$ticket")"

  if [ "$(date +%s)" -ge "$DEADLINE" ]; then
    STOP_REASON="着手の期限（${HOURS}時間）を過ぎた"
    break
  fi
  if printf '%s\n' "$PROCESSED" | grep -Fxq "$name"; then
    STOP_REASON="$name を2回選んだ（前のセッションが箱を移さなかった）"
    break
  fi
  PROCESSED="$PROCESSED"$'\n'"$name"

  echo "$(date +%T) 着手: $name"
  log="$LOG_DIR/$(date +%H%M%S)-${name%.md}.log"
  prompt="$(cat docs/ai/NIGHTLY.md)

対象チケット: $ticket"
  if ! run_claude "$prompt" "$log"; then
    STOP_REASON="$name のセッションが異常終了した（$log）"
    break
  fi
  if [ ! -e "tasks/done/$name" ] && [ ! -e "tasks/inbox/$name" ]; then
    STOP_REASON="$name が done にも inbox にも移っていない"
    break
  fi
  if [ -n "$(git status --porcelain)" ]; then
    STOP_REASON="$name の処理のあとに未コミットの変更が残った"
    break
  fi
done
echo "$(date +%T) 停止: $STOP_REASON"

if scripts/verify-all.sh > "$LOG_DIR/verify-all.log" 2>&1; then
  VERIFY="PASS"
else
  VERIFY="FAIL（$LOG_DIR/verify-all.log）"
fi
echo "$(date +%T) verify-all: $VERIFY"

report_prompt="$(cat docs/ai/NIGHTLY-REPORT.md)

日付: $TODAY
開始コミット: $START_COMMIT
処理したチケット:${PROCESSED:- なし}
止まった理由: $STOP_REASON
verify-all: $VERIFY
ログ: $LOG_DIR"
run_claude "$report_prompt" "$LOG_DIR/report.log" || echo "日報のセッションが異常終了した（$LOG_DIR/report.log）" >&2
echo "$(date +%T) 日報: tasks/inbox/$TODAY-日報.md"
