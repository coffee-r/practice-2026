#!/usr/bin/env bash
# 人間向け: docs/handoff/ の申し送り（問い）に答えを1行で書き、コミットする。AI が答えに従って進め、終えたら問いを消す。
# 使い方: scripts/decide.sh <申し送りのファイル> <答え...> [--slices <s,...>|none] [--from scenario|impl] [--no-commit]
#   例: scripts/decide.sh docs/handoff/2026-12-19-xxx.md A
#       scripts/decide.sh docs/handoff/2026-12-19-xxx.md "B。ただし S02 だけ" --slices S02-services --from scenario
#       scripts/decide.sh docs/handoff/2026-12-19-xxx.md "A。ガイドラインに足す" --slices none
#   --slices  反映するスライス（省くと「影響範囲」の S番号から）。スライスごとに工程を差し戻し、z-drive がスライスごとに直す。
#             none は差し戻さず _shared で1回だけ反映する（ガイドラインやスクリプトが変わる答え、提案）
#   --from    差し戻す工程。impl（デフォルト。5 実装から）か scenario（1 シナリオから。シナリオと採取を直し直す）
# 名前、根拠の文書（docs/GUIDELINES.md など）があれば答えに含めて書く。
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
cd "$ROOT_DIR"

COMMIT=1
args=()
opts=()
while [ $# -gt 0 ]; do
  case "$1" in
    --no-commit) COMMIT=0 ;;
    --slices|--from) opts+=("$1" "${2:-}"); shift ;;
    *) args+=("$1") ;;
  esac
  shift
done
[ "${#args[@]}" -ge 2 ] || { sed -n 2,10p "$0" | sed 's/^# \{0,1\}//'; exit 2; }
src="${args[0]}"; answer="${args[*]:1}"
[ -f "$src" ] || src="docs/handoff/$(basename "$src")"
[ -f "$src" ] || { echo "見つからない: ${args[0]}" >&2; exit 1; }

name="$(basename "$src")"
changed="$(python3 scripts/handoff.py decide "$src" "$answer" ${opts[@]+"${opts[@]}"})"
if [ "$COMMIT" = 1 ]; then
  # z-drive の取り込みと同じロックの下でコミットする（同時に主ツリーの index を触ると、どちらかが index.lock で落ちる）
  # shellcheck disable=SC2086
  python3 scripts/loop.py commit "ai-workflow: 判断 ${name%.md}" "$src" $changed >/dev/null
fi
echo "DECIDED: ${src}（$(grep -m1 '^- 反映先:' "$src" | sed 's/^- //')。scripts/migrate.sh status で見える）"
