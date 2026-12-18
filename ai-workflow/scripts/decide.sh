#!/usr/bin/env bash
# 人間向け: 判断を1行で書き、チケットを ready/ へ移してコミットする。
# 使い方: scripts/decide.sh <チケットのファイル> <答え...> [--no-commit]
#   例: scripts/decide.sh tasks/inbox/2026-12-19-xxx.md A
#       scripts/decide.sh tasks/inbox/2026-12-19-xxx.md "B。ただし S02 だけ"
# 名前、根拠の文書（docs/human/...）があれば答えに含めて書く。
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
cd "$ROOT_DIR"

COMMIT=1
args=()
for a in "$@"; do [ "$a" = "--no-commit" ] && COMMIT=0 || args+=("$a"); done
[ "${#args[@]}" -ge 2 ] || { sed -n 2,6p "$0" | sed 's/^# \{0,1\}//'; exit 2; }
src="${args[0]}"; answer="${args[*]:1}"
[ -f "$src" ] || src="tasks/inbox/$(basename "$src")"
[ -f "$src" ] || { echo "見つからない: ${args[0]}" >&2; exit 1; }

name="$(basename "$src")"
python3 scripts/tasks.py decide "$src" "$answer"
mv "$src" "tasks/ready/$name"
if [ "$COMMIT" = 1 ]; then
  git add -A -- "$src" "tasks/ready/$name"
  git commit -q -m "ai-workflow: 判断 ${name%.md}" -- "$src" "tasks/ready/$name"
fi
echo "DECIDED: tasks/ready/$name"
