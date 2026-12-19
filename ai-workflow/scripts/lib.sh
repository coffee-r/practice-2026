# scripts/*.sh が source する共通設定。単体では実行しない。
#
# スロット: 並列セッションごとに分けた target の実行環境（コンテナ、ポート、DB）。
#   EA_SLOT=0（既定）  メインの作業ツリー。legacy と target の両方を持つ。
#   EA_SLOT=1..9       worktree 用（未指定なら自動で割り当てる）。target だけを持ち、ポートは 18081+10*N。
#   legacy はスロット0の1つを共有し、ゴールデン採取のときだけロックを取って使う。

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
GIT_COMMON_DIR="$(cd "$ROOT_DIR" && cd "$(git rev-parse --git-common-dir)" && pwd)"
# メインの作業ツリーのプロジェクトディレクトリ（vendor/ と .env をここから借りる）
PROJECT_PREFIX="$(cd "$ROOT_DIR" && git rev-parse --show-prefix)"   # 例: ai-workflow/
MAIN_DIR="$(dirname "$GIT_COMMON_DIR")/${PROJECT_PREFIX%/}"

# 作業ツリーをまたいで共有するロック、着手の印、スロットの割り当て
SHARED_STATE_DIR="$GIT_COMMON_DIR/ai-workflow"
mkdir -p "$SHARED_STATE_DIR/locks" "$SHARED_STATE_DIR/claims" "$SHARED_STATE_DIR/slots"

# EA_SLOT がなければ、メインの作業ツリーは0、worktree は空いている番号を自動で割り当てる
# （割り当ては $SHARED_STATE_DIR/slots/<番号> に作業ツリーのパスで記録。消えた作業ツリーの番号は再利用する）
if [ -z "${EA_SLOT:-}" ]; then
  if [ "$ROOT_DIR" = "$MAIN_DIR" ]; then
    EA_SLOT=0
  else
    for n in 1 2 3 4 5 6 7 8 9; do
      f="$SHARED_STATE_DIR/slots/$n"
      if [ -f "$f" ] && [ "$(cat "$f")" = "$ROOT_DIR" ]; then EA_SLOT=$n; break; fi
    done
    if [ -z "${EA_SLOT:-}" ]; then
      for n in 1 2 3 4 5 6 7 8 9; do
        f="$SHARED_STATE_DIR/slots/$n"
        if [ -f "$f" ] && [ ! -d "$(cat "$f")" ]; then rm -f "$f"; fi
        if (set -o noclobber; echo "$ROOT_DIR" > "$f") 2>/dev/null; then EA_SLOT=$n; break; fi
      done
    fi
    [ -n "${EA_SLOT:-}" ] || { echo "空いているスロットがない（$SHARED_STATE_DIR/slots）" >&2; exit 1; }
  fi
fi
export EA_SLOT
if [ "$EA_SLOT" = 0 ]; then
  export COMPOSE_PROJECT_NAME="${COMPOSE_PROJECT_NAME:-ai-workflow}"
else
  export COMPOSE_PROJECT_NAME="ea-s$EA_SLOT"
fi
export TARGET_PORT="$((18081 + 10 * EA_SLOT))"
export EA_VENDOR_DIR="${EA_VENDOR_DIR:-$MAIN_DIR/target/vendor}"
export EA_TARGET_ENV="${EA_TARGET_ENV:-$MAIN_DIR/target/.env}"

# スロットの状態（テスト DB の印など）。作業ツリーごとに分かれる
SLOT_STATE_DIR="$ROOT_DIR/var/slot"
mkdir -p "$SLOT_STATE_DIR"

dc() { (cd "$ROOT_DIR" && docker compose "$@"); }
# legacy はスロットに関係なくメインの作業ツリーの compose を使う
dc_legacy() { (cd "$MAIN_DIR" && COMPOSE_PROJECT_NAME=ai-workflow docker compose "$@"); }

# with_lock <名前> <コマンド...>: 作業ツリーをまたいで直列にする（mkdir は不可分）
with_lock() {
  local dir="$SHARED_STATE_DIR/locks/$1"; shift
  local waited=0
  until mkdir "$dir" 2>/dev/null; do
    sleep 2; waited=$((waited + 2))
    if [ "$waited" -ge 1800 ]; then echo "ロック待ちが30分を超えた: $dir" >&2; return 1; fi
  done
  local rc=0
  "$@" || rc=$?
  rmdir "$dir"
  return "$rc"
}

# claim <チケットのファイル名>: 着手の印。ほかの作業ツリーが同じチケットを取らないようにする
claim() { mkdir "$SHARED_STATE_DIR/claims/$1" 2>/dev/null; }
unclaim() { rmdir "$SHARED_STATE_DIR/claims/$1" 2>/dev/null || true; }
is_claimed() { [ -d "$SHARED_STATE_DIR/claims/$1" ]; }

slices() { (cd "$ROOT_DIR/contracts/slices" && ls -d */ | tr -d / | grep -v "^_"); }
