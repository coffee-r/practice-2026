#!/usr/bin/env bash
# 移行の作業の入口。ほかの scripts/*.sh はここから呼ぶ部品。
# 使い方: scripts/migrate.sh <コマンド> [引数]   一覧は scripts/migrate.sh help（全部は help --all）
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
S="$ROOT_DIR/scripts"

help_human() {
  cat <<'EOF'
人間の入口はルートの z- で始まる3つと、スキル /z-decide だけ（ほかは対話で AI に頼む）:
  ./z-status [--tsv]       進捗の表（7工程と、次に流すもの）
  ./z-drive --slices=<legacy のコントローラー,...> --timeout=<3h> [--provider=claude|gemini] [--background] | --stop
                                            AI の作業を、指定したスライスの順に直列で進める
  ./z-golden-mutate --run | [--recreate] [--slices=...] [--until HH:MM] [--background]
                                            3 変異（legacy）を待ちのスライスに流す
  /z-decide                                 申し送りと差分の判断に答える
z-drive と z-golden-mutate は引数なしで説明を出す。このファイル（migrate.sh）は AI とスクリプトが使う部品。一覧は help --all。
EOF
}

help_all() {
  help_human
  cat <<'EOF'

AI が使う:
  board [--tsv]             進捗の表だけ（z-status の上半分）
  show [<slice>...] [--diff]  legacy と target の応答を並べたページを開く（--diff は違うものだけ）
  scenarios <slice> [<名前>...]  slice.json を短く出す（シナリオ1件1行）。名前（前方一致）を付けるとその全体と golden の要約
  next [--peek] [--slice <s>]  次の1件を取って印を付け、指示を出す（--peek は見るだけ。--slice はそのスライスだけ）
  check <slice>|_shared [--survivors|--recheck|--full|--http]
                            既定は照合と PHPUnit（数秒）。--survivors は保存済みの legacy の変異から殺した割合と説明の
                            ない生き残り一覧を表示するだけ（流し直さない）。--recheck は採取して生き残りだけを流し直す（ふだんは
                            z-golden-mutate）。--full は legacy の変異の全体（長い。ふだんは z-golden-mutate）
  lint <slice>|_shared|--all  機械のレビュー（PHPStan + Larastan、grep）。6 レビューの前段。数秒
  finish <item> [--peek] [--note <本文>]
                            検証して通ればコミットし、印を外す（照合と PHPUnit: 自分のスライス、共通のコードを変えたら
                            _shared、全スライスのゴールデン照合。変異は流さない）。--peek は検証だけ。--note はコミットの本文
  where <slice>|<名前>      現行（legacy）の関数の場所（ファイル:開始行-終了行）、呼ぶもの、呼ばれるもの。
                            スライスなら移植に要る範囲（入口のアクションからたどれる関数）
  allow <slice> <key>|<file>::<method> <equivalent|unobservable|time> --tried=<試したこと> <理由>
                            シナリオで殺せない legacy の変異の生き残りを、理由付きで許可リストに載せる。
                            --tried は必須（殺すために足したシナリオの名前と入力か、試せなかったわけ）

内部（z-drive やスキルが呼ぶ。調べるときだけ手で使う）:
  golden <slice>...|--changed|--all|--check|--summary <slice>   ゴールデンを採取する（--summary は1シナリオ1行で見るだけ）
  pending                   判断待ちの詳細（/z-decide が読む）
  replay <slice> <scenario> legacy と target でシナリオを再生して並べる（DB を初期化する）
  refresh [--list]          sh の工程（採取、変異の生き残りの流し直し、照合、lint）を、結果が古いスライスだけ流す（z-drive が毎回流す）
  mutate <slice>            1スライスの legacy の変異をすべて流す（check --full と同じ）
  verify-all [--summary-only]  全スライスの照合と PHPUnit を流して集計する
  decide <ID> <a|b> [補足]  判断を記録する（/z-decide が呼ぶ）。ID は DIV-S06-03 など
  decide --policy <文>      方針を記録する（docs/GUIDELINES.md の「個別の方針」）
  integrate                 z-drive のコミット（loop/w1）を主ツリーのブランチへ取り込む。衝突したら捨てる
  release <item>            印を外す（z-drive の後片付け）
  usage [--days N] [--slice <slice>] [--sessions]  1件ごとのトークンと読み込みをトランスクリプトから集計する
  rules version|diff|stale|stamp|ledger  規則の版と変わったあとに確かめていないスライス。ledger は人間の判断の一覧
  slot up|down|info         作業ツリーのスロット
  bootstrap [legacy|target|both]、prepare-test-db、scan-legacy（現行の地図 var/inventory/legacy-map.json を作り直す）
EOF
}

cmd="${1:-help}"
[ $# -gt 0 ] && shift
case "$cmd" in
  help|-h|--help)
    if [ "${1:-}" = "--all" ]; then help_all; else help_human; fi ;;

  # 人間の入口は ./z-*。status は z-status と同じ
  status) exec python3 "$S/migrate.py" status "$@" ;;
  board)  exec python3 "$S/migrate.py" board "$@" ;;
  show)   exec python3 "$S/show.py" "$@" ;;
  scenarios) exec python3 "$S/scenarios.py" "$@" ;;

  # AI
  next)    exec python3 "$S/migrate.py" next "$@" ;;
  finish)  exec python3 "$S/migrate.py" finish "$@" ;;
  allow)   exec python3 "$S/migrate.py" allow "$@" ;;
  release) exec python3 "$S/migrate.py" release "$@" ;;
  check)
    [ $# -ge 1 ] || { echo "使い方: migrate.sh check <slice> [--survivors|--recheck|--full|--http]" >&2; exit 2; }
    slice="$1"; shift
    case "${1:-}" in
      --survivors) exec python3 "$S/legacy_mutate.py" report "$slice" ;;
      --recheck) exec python3 "$S/legacy_mutate.py" recheck "$slice" ;;
      --full) exec python3 "$S/legacy_mutate.py" full "$slice" ;;
      *) exec "$S/verify-slice.sh" "$slice" "$@" ;;
    esac ;;

  # 内部
  golden)     exec "$S/capture-golden.sh" "$@" ;;
  pending)    exec python3 "$S/migrate.py" pending "$@" ;;
  replay)     exec python3 "$S/migrate.py" replay "$@" ;;
  mutate)
    [ $# -ge 1 ] || { echo "使い方: migrate.sh mutate <slice>（待ちのスライス全部は ./z-golden-mutate）" >&2; exit 2; }
    exec python3 "$S/legacy_mutate.py" full "$1" ;;
  refresh)    exec python3 "$S/refresh.py" "$@" ;;
  lint)       exec python3 "$S/lint.py" "$@" ;;
  verify-all) exec python3 "$S/verify_all.py" "$@" ;;
  decide)
    # docs/handoff の申し送りへの答えは decide.sh に渡す
    if [ $# -ge 1 ] && { [ -f "$1" ] || [ -f "$ROOT_DIR/docs/handoff/$(basename -- "$1")" ]; }; then
      exec "$S/decide.sh" "$@"
    fi
    exec python3 "$S/migrate.py" decide "$@" ;;
  integrate)  exec python3 "$S/loop.py" integrate "$@" ;;
  usage)      exec python3 "$S/usage.py" "$@" ;;
  rules)      exec python3 "$S/rules.py" "$@" ;;
  slot)       exec "$S/slot.sh" "$@" ;;
  bootstrap)  exec "$S/bootstrap.sh" "$@" ;;
  prepare-test-db) exec "$S/prepare-test-db.sh" "$@" ;;
  scan-legacy)     exec python3 "$S/scan_legacy.py" ;;
  where)           exec python3 "$S/scan_legacy.py" where "$@" ;;

  *) echo "不明なコマンド: $cmd" >&2; help_human >&2; exit 2 ;;
esac
