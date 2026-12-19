#!/usr/bin/env bash
# 4 変異（ミューテーションの全体）を、待ちのスライスに1つずつ流す。トークンは使わない。長いので夜に。
# 使い方: scripts/migrate/z-golden-mutate.sh --run | [--recreate] [--slices=<a,b,...>] [--until HH:MM] [--background]
#   引数なし（か -h）ならこの説明を出すだけ。引数があれば流す。
#   --run     既定のまま流す（ほかの引数がないとき用）
#   既定      3 実装が ✓、6 レビューが済んで直す指摘がなく、変異の結果がない（追加）か実装が変わったスライスだけ
#   --recreate  結果を作り直す。結果が新しくても、3 実装が ✓ のスライスを全部流し直す（キャッシュを使わない）。
#               --slices と合わせれば、そのスライスだけ作り直す
#   --slices  そのスライスだけ（legacy のコントローラー、スライスの名前、番号）
#   --until   その時刻までに終わりそうにないスライスには入らない（前回かかった時間で見積もる）
#   --background  裏で流す。ログは var/drive/mutate.log
# 生き残りはここでは扱わない。殺すか理由を書くのは z-drive の 5 finalize。
# スロット9（EA_MUTATE_SLOT）で流す。中身は scripts/refresh.py の mutate。
set -euo pipefail
usage() { sed -n '2,/^set -euo pipefail/p' "${BASH_SOURCE[0]}" | sed '$d' | sed -E 's/^# ?//'; }
if [ $# -eq 0 ] || [ "$1" = "-h" ] || [ "$1" = "--help" ]; then usage; exit 0; fi
# 打ち間違い（--recreat など）で黙って既定のまま流さないように、知らない引数は断る
expect=""
for a in "$@"; do
  if [ -n "$expect" ]; then expect=""; continue; fi
  case "$a" in
    --run|--recreate|--background|--slices=*|--until=*) ;;
    --slices|--until) expect=1 ;;
    *) echo "z-golden-mutate: 知らない引数: $a" >&2; usage >&2; exit 2 ;;
  esac
done
S="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
args=()
bg=0
for a in "$@"; do
  case "$a" in
    --background) bg=1 ;;
    --run) ;;
    *) args+=("$a") ;;
  esac
done
if [ "$bg" = 1 ]; then
  log="$S/../var/drive/mutate.log"
  mkdir -p "$(dirname "$log")"
  nohup python3 "$S/refresh.py" mutate ${args[@]+"${args[@]}"} >> "$log" 2>&1 < /dev/null &
  echo "z-golden-mutate: 裏で起こした（pid $!）。ログ: var/drive/mutate.log。様子は scripts/migrate/z-status.sh"
  exit 0
fi
exec python3 "$S/refresh.py" mutate ${args[@]+"${args[@]}"}
