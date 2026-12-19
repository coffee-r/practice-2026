#!/usr/bin/env bash
# 人間向け: docs/handoff/ の申し送り（問い）に答えを1行で書き、コミットする。AI が答えに従って進め、終えたら問いを消す。
# 使い方: scripts/decide.sh <申し送りのファイル> <答え...> [--no-commit]
#   例: scripts/decide.sh docs/handoff/2026-12-19-xxx.md A
#       scripts/decide.sh docs/handoff/2026-12-19-xxx.md "B。ただし S02 だけ"
# 名前、根拠の文書（docs/DEV_GUIDELINE.md など）があれば答えに含めて書く。
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
cd "$ROOT_DIR"

COMMIT=1
args=()
for a in "$@"; do [ "$a" = "--no-commit" ] && COMMIT=0 || args+=("$a"); done
[ "${#args[@]}" -ge 2 ] || { sed -n 2,6p "$0" | sed 's/^# \{0,1\}//'; exit 2; }
src="${args[0]}"; answer="${args[*]:1}"
[ -f "$src" ] || src="docs/handoff/$(basename "$src")"
[ -f "$src" ] || { echo "見つからない: ${args[0]}" >&2; exit 1; }

name="$(basename "$src")"
python3 scripts/handoff.py decide "$src" "$answer"
if [ "$COMMIT" = 1 ]; then
  # z-drive の取り込みと同じロックの下でコミットする（同時に主ツリーの index を触ると、どちらかが index.lock で落ちる）
  python3 scripts/loop.py commit "ai-workflow: 判断 ${name%.md}" "$src" >/dev/null
fi
echo "DECIDED: ${src}（AI の仕事になった。scripts/migrate.sh status で見える）"
