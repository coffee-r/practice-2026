#!/usr/bin/env bash
# AI の作業（シナリオ、変異の生き残りを殺すシナリオ、実装、レビュー、判断と答えの反映）を、指定したスライスの順に直列で進める。
# 使い方: scripts/migrate/z-drive.sh --slices=<a,b,...> --timeout=<3h|90m> [--provider=claude|gemini] [--background]
#         scripts/migrate/z-drive.sh --stop[=pid|wN]
#   --slices    legacy のコントローラーのファイル名（Customers_api_v1.php）。スライスの名前（S06-customers）、番号（6）でもよい。
#               どのスライスにもないコントローラーは、ここでスライスとして登録する。
#   --timeout   過ぎたら次の AI セッションを起こさない（動いているセッションは最後まで待つ）。
#   --provider  使う AI CLI（claude または gemini。既定は claude。gemini は Antigravity の agy CLI を呼ぶ）。
#   --background  裏で流す（端末を閉じても止まらない）。ログは var/drive/drive.log。
# 別コマンドで複数本を同時起動できる（空いているスロット w1..w8 を自動確保し、他が実行中のスライスは飛ばす）。
# 次が 3 変異（sh）の待ちになったスライス、答え待ちで中断したスライスは飛ばして次へ進む。usage limit に当たったら終わる。
# 先に共通の仕事（_shared）を片付ける。中身は scripts/loop.py の drive。
# 引数なし（か -h）ならこの説明を出すだけ。
set -euo pipefail
usage() { sed -n '2,/^set -euo pipefail/p' "${BASH_SOURCE[0]}" | sed '$d' | sed -E 's/^# ?//'; }
if [ $# -eq 0 ] || [ "$1" = "-h" ] || [ "$1" = "--help" ]; then usage; exit 0; fi
S="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
args=()
bg=0
for a in "$@"; do
  if [ "$a" = "--background" ]; then bg=1; else args+=("$a"); fi
done
if [ "$bg" = 1 ]; then
  log="$S/../var/drive/drive.log"
  mkdir -p "$(dirname "$log")"
  nohup python3 "$S/loop.py" drive ${args[@]+"${args[@]}"} >> "$log" 2>&1 < /dev/null &
  echo "z-drive: 裏で起こした（pid $!）。ログ: var/drive/drive.log。様子は scripts/migrate/z-status.sh、止めるのは --stop"
  exit 0
fi
exec python3 "$S/loop.py" drive ${args[@]+"${args[@]}"}
