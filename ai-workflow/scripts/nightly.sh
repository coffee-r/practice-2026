#!/usr/bin/env bash
# 夜間実行。推論の要らない段は sh で、推論の要る段は claude -p で流す。
#   1. ゴールデンの採取（シナリオが変わったスライスだけ）       sh
#   2. doing/ と ready/ のチケットを並列に処理する             claude -p（1チケット1セッション、worktree とスロットを分ける）
#   3. 全スライスのフル検証（ミューテーションを含む）          sh
#   4. 検証が失敗したスライスの作業チケットを ready/ に起票      sh
#   5. 日報を inbox/ に書く                                     sh
#
# 使い方: scripts/nightly.sh [--dry-run] [--jobs N] [--only 文字列] [--skip-verify]
#   --dry-run      処理の組み分けと前提の確認だけを表示する
#   --only 文字列   ファイル名にこの文字列を含むチケットだけを処理する（昼に一部だけ流すとき）
#   --jobs N       同時に動かすセッション数（既定 3、環境変数 NIGHTLY_JOBS）
#   --skip-verify  3 と 4 を飛ばす（チケットの処理だけを試すとき）
# 環境変数:
#   NIGHTLY_HOURS  新しい組に着手してよい時間（既定 7）
#   CLAUDE_SETTINGS  claude -p に --settings で渡す設定ファイル（権限の allow/deny）。何を許すかは利用者が決める。
#                    例: docs/ai/nightly-settings.example.json。許可が足りないとコミットできず、異常として日報に出る
#   CLAUDE_ARGS    claude -p に渡す追加の引数。空白で区切るので、空白を含む権限ルールは CLAUDE_SETTINGS に書く
#   EA_NOTIFY_CMD  最後に日報の要約1行を標準入力で渡すコマンド（通知用。例: スマホへの通知）
#   CLAUDE_BIN     claude の代わりに使うコマンド（テスト用）
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
cd "$ROOT_DIR"

DRY_RUN=0; SKIP_VERIFY=0; JOBS="${NIGHTLY_JOBS:-3}"; ONLY=""
while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) DRY_RUN=1 ;;
    --skip-verify) SKIP_VERIFY=1 ;;
    --jobs) JOBS="$2"; shift ;;
    --only) ONLY="$2"; shift ;;
    *) echo "不明な引数: $1" >&2; exit 2 ;;
  esac
  shift
done

HOURS="${NIGHTLY_HOURS:-7}"
TODAY="$(date +%F)"
DEADLINE=$(( $(date +%s) + HOURS * 3600 ))
CLAUDE_BIN="${CLAUDE_BIN:-claude}"
read -r -a EXTRA <<< "${CLAUDE_ARGS:-}"
if [ -n "${CLAUDE_SETTINGS:-}" ]; then EXTRA+=(--settings "$(cd "$(dirname "$CLAUDE_SETTINGS")" && pwd)/$(basename "$CLAUDE_SETTINGS")"); fi
LOG_DIR="$ROOT_DIR/var/reports/nightly/$TODAY"
ANOM="$LOG_DIR/anomalies.txt"
TRIED=" "

note() { echo "$(date +%T) $*"; }
anomaly() { echo "$*" >> "$ANOM"; note "異常: $*"; }
commit_paths() { # $1=メッセージ 残り=パス。変更がなければ何もしない
  local msg="$1"; shift
  git add -A -- "$@"
  if ! git diff --cached --quiet -- "$@"; then git commit -q -m "$msg" -- "$@"; fi
}

[ "$ROOT_DIR" = "$MAIN_DIR" ] || { echo "メインの作業ツリーで実行する" >&2; exit 1; }

# 未コミットの変更。docs/human は人間の書きかけを許す（AI はコミットしないし、セッションからは見えない）
dirty() { git status --porcelain -- . ':!docs/human'; }

# 着手できるチケット: 中断した doing/ を先に、次に ready/ を名前順。昼のセッションが着手中のもの、今夜試したものは除く
candidates() {
  local f n
  for f in tasks/doing/*.md tasks/ready/*.md; do
    [ -e "$f" ] || continue
    n="$(basename "$f")"
    case "$n" in *"$ONLY"*) ;; *) continue ;; esac
    is_claimed "$n" && continue
    case "$TRIED" in *" $n "*) continue ;; esac
    echo "$f"
  done
  return 0
}

# 同時に流せる組を選ぶ。影響範囲のスライスが重なるものは同じ組に入れない。「全体」は単独で流す
select_wave() {
  local used=" " count=0 f sc id clash
  while IFS= read -r f; do
    [ -n "$f" ] || continue
    sc="$(python3 scripts/tasks.py scope "$f")"
    if [ "$sc" = ALL ]; then
      if [ "$count" = 0 ]; then echo "$f"; fi
      return 0
    fi
    clash=0
    for id in $sc; do case "$used" in *" $id "*) clash=1 ;; esac; done
    [ "$clash" = 1 ] && continue
    echo "$f"; used="$used$sc "; count=$((count + 1))
    if [ "$count" -ge "$JOBS" ]; then return 0; fi
  done < <(candidates)
  return 0
}

if [ "$DRY_RUN" = 1 ]; then
  [ -n "$(dirty)" ] && echo "注意: 未コミットの変更がある。本番ではここで止まる。"
  [ -n "$(git status --porcelain -- docs/human)" ] && echo "注意: docs/human に未コミットの変更がある。セッションには見えない（HEAD から作業する）"
  echo "同時セッション数: $JOBS、着手の期限: ${HOURS}時間後"
  echo "ゴールデンの取り直し:"; scripts/capture-golden.sh --check | sed 's/^/  /' || true
  echo "処理の組み分け（前の組が終わってから次の組を始める）:"
  wave=1
  while :; do
    w="$(select_wave)"
    [ -n "$w" ] || break
    while IFS= read -r f; do
      echo "  組$wave: $f（範囲: $(python3 scripts/tasks.py scope "$f")）"
      TRIED="$TRIED$(basename "$f") "
    done <<< "$w"
    wave=$((wave + 1))
  done
  [ "$wave" = 1 ] && echo "  （なし）"
  command -v "$CLAUDE_BIN" >/dev/null && echo "claude: $(command -v "$CLAUDE_BIN")" || echo "claude が見つからない"
  exit 0
fi

if [ -n "$(dirty)" ]; then
  echo "未コミットの変更がある。コミットしてから実行する。" >&2
  exit 1
fi
mkdir -p "$LOG_DIR"; : > "$ANOM"
if [ -n "$(git status --porcelain -- docs/human)" ]; then
  anomaly "docs/human に未コミットの変更がある。セッションは HEAD から作業するので、この変更は見えていない"
fi
START_COMMIT="$(git rev-parse HEAD)"
PROCESSED=""

# --- 1. ゴールデンの採取 ---
note "1. ゴールデンの採取"
if scripts/capture-golden.sh --changed > "$LOG_DIR/capture.log" 2>&1; then
  commit_paths "ai-workflow: ゴールデンの採取（夜間）" contracts
else
  anomaly "ゴールデンの採取が失敗した（$LOG_DIR/capture.log）"
fi

# --- 2. チケットの処理 ---
run_ticket() { # $1=スロット $2=チケット $3=基準コミット。バックグラウンドで動く
  local slot="$1" ticket="$2" base="$3" name wt branch proj log
  name="$(basename "$ticket")"
  wt="$ROOT_DIR/var/worktrees/s$slot"
  branch="nightly/$TODAY/s$slot-$(date +%H%M%S)"
  proj="$wt/${PROJECT_PREFIX%/}"
  log="$LOG_DIR/$(date +%H%M%S)-s$slot-${name%.md}.log"
  echo "$branch" > "$LOG_DIR/s$slot.branch"
  {
    remove_worktree "$wt"
    # sparse-checkout は使わない（共有のリポジトリ設定に extensions.worktreeConfig が足されるため）。全体の checkout でも1秒未満
    git worktree add -q -b "$branch" "$wt" "$base"
    (cd "$proj" && EA_SLOT="$slot" scripts/slot.sh up)
  } > "$log" 2>&1 || { echo "setup-failed" > "$LOG_DIR/s$slot.rc"; return; }
  local prompt
  prompt="$(cat docs/ai/NIGHTLY.md)

対象チケット: $ticket"
  local rc=0
  (cd "$proj" && EA_SLOT="$slot" EA_DIFF_BASE="$base" "$CLAUDE_BIN" -p "$prompt" ${EXTRA[@]+"${EXTRA[@]}"}) >> "$log" 2>&1 || rc=$?
  echo "$rc" > "$LOG_DIR/s$slot.rc"
}

integrate() { # $1=スロット $2=チケット $3=基準コミット。成功なら0
  local slot="$1" name base="$3" wt proj branch rc c
  name="$(basename "$2")"
  wt="$ROOT_DIR/var/worktrees/s$slot"
  proj="$wt/${PROJECT_PREFIX%/}"
  branch="$(cat "$LOG_DIR/s$slot.branch")"
  rc="$(cat "$LOG_DIR/s$slot.rc" 2>/dev/null || echo missing)"
  if [ "$rc" != 0 ]; then anomaly "$name: セッションが異常終了した（rc=$rc、ブランチ $branch）"; return 1; fi
  if [ -n "$(git -C "$proj" status --porcelain -- .)" ]; then
    # 作業を失わないように、残りを WIP としてブランチにコミットしておく（worktree はこのあと消す）
    git -C "$proj" add -A -- . && git -C "$proj" commit -q -m "WIP（夜間で未完了）: $name" -- . || true
    anomaly "$name: 未コミットの変更が残った。WIP としてブランチ $branch に残した"
    return 1
  fi
  if [ ! -e "$proj/tasks/done/$name" ] && [ ! -e "$proj/tasks/inbox/$name" ]; then anomaly "$name: done にも inbox にも移っていない（ブランチ $branch）"; return 1; fi
  for c in $(git rev-list --reverse "$base..$branch"); do
    if ! git cherry-pick "$c" > /dev/null 2>&1; then
      git cherry-pick --abort 2>/dev/null || true
      anomaly "$name: 取り込みで衝突した。ブランチ $branch を残した（次の夜に最新から再実行される）"
      return 1
    fi
  done
  return 0
}

remove_worktree() { # $1=パス。消えなくても止まらない
  [ -e "$1" ] || return 0
  git worktree remove --force "$1" 2>/dev/null || rm -rf "$1"
  git worktree prune
}

cleanup_slot() { # $1=スロット $2=ブランチを消すか(1/0)
  # コンテナを先に止める。動いたままだと vendor と .env のマウント先が使用中で worktree を消せない
  local slot="$1" wt branch
  wt="$ROOT_DIR/var/worktrees/s$slot"
  branch="$(cat "$LOG_DIR/s$slot.branch" 2>/dev/null || true)"
  (cd "$ROOT_DIR" && COMPOSE_PROJECT_NAME="ea-s$slot" docker compose down -v >/dev/null 2>&1) || true
  rm -f "$SHARED_STATE_DIR/slots/$slot"
  remove_worktree "$wt"
  if [ "$2" = 1 ] && [ -n "$branch" ]; then git branch -D -q "$branch" 2>/dev/null || true; fi
  rm -f "$LOG_DIR/s$slot.rc" "$LOG_DIR/s$slot.branch"
}

note "2. チケットの処理（同時 $JOBS）"
while :; do
  if [ "$(date +%s)" -ge "$DEADLINE" ]; then note "着手の期限（${HOURS}時間）を過ぎた"; break; fi
  wave="$(select_wave)"
  [ -n "$wave" ] || break
  base="$(git rev-parse HEAD)"
  slot=0; tickets=()
  while IFS= read -r f; do
    slot=$((slot + 1)); tickets+=("$f")
    name="$(basename "$f")"
    TRIED="$TRIED$name "; PROCESSED="$PROCESSED $name"
    claim "$name" || true
    note "着手 s$slot: $name"
    run_ticket "$slot" "$f" "$base" &
  done <<< "$wave"
  wait
  for i in "${!tickets[@]}"; do
    s=$((i + 1)); name="$(basename "${tickets[$i]}")"
    if integrate "$s" "${tickets[$i]}" "$base"; then
      note "取り込み s$s: $name"; cleanup_slot "$s" 1
    else
      cleanup_slot "$s" 0
    fi
    unclaim "$name"
  done
done

# --- 3, 4. フル検証と自動起票 ---
if [ "$SKIP_VERIFY" = 0 ]; then
  note "3. フル検証"
  scripts/slot.sh up > "$LOG_DIR/slot0.log" 2>&1 || anomaly "スロット0の起動に失敗した（$LOG_DIR/slot0.log）"
  scripts/verify-all.sh --mutation full > "$LOG_DIR/verify-all.log" 2>&1 || true
  tail -1 "$LOG_DIR/verify-all.log" | sed 's/^/  /'
  note "4. 自動起票"
  python3 scripts/tasks.py followups "$TODAY" | sed 's/^/  /'
  commit_paths "ai-workflow: 夜間の自動起票 $TODAY" tasks
fi

# --- 5. 日報 ---
note "5. 日報"
summary="$(python3 scripts/tasks.py report "$TODAY" "$START_COMMIT" "${PROCESSED:-}" "$ANOM")"
commit_paths "ai-workflow: 日報 $TODAY" tasks
note "$summary"
note "日報: tasks/inbox/$TODAY-日報.md"
if [ -n "${EA_NOTIFY_CMD:-}" ]; then echo "日報 $TODAY: $summary" | sh -c "$EA_NOTIFY_CMD" || true; fi
