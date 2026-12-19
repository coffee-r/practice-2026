#!/usr/bin/env bash
# 進捗の表を出す: スライスごとの6工程（✓ 済、再 やり直し、空欄 未着手）と「次」（次に流すもの）。
#   次: z-drive（AI の仕事がある）/ z-golden-mutate（変異の待ち）/ /z-decide（答え待ち。中断はバグの問い）/
#       人間の番（AI が上の段まで試して通せなかった）/ 完了
# 下に、動いている z-drive と z-golden-mutate、判断待ちの件数を出す。
# 使い方: scripts/migrate/z-status.sh [--tsv]   （--tsv は Excel に貼れる形。| pbcopy でクリップボードへ）
#   見るだけで何も変えないので、引数なしで表を出す。説明は -h。
set -euo pipefail
usage() { sed -n '2,/^set -euo pipefail/p' "${BASH_SOURCE[0]}" | sed '$d' | sed -E 's/^# ?//'; }
if [ "${1:-}" = "-h" ] || [ "${1:-}" = "--help" ]; then usage; exit 0; fi
exec python3 "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/migrate.py" status "$@"
