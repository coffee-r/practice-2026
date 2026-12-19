#!/usr/bin/env bash
# 移行の作業の入口。ほかの scripts/*.sh はここから呼ぶ部品。
# 使い方: scripts/migrate.sh <コマンド> [引数]   一覧は scripts/migrate.sh help（全部は help --all）
# 設計: docs/design/REDESIGN.md
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
S="$ROOT_DIR/scripts"

help_human() {
  cat <<'EOF'
人間の入口は scripts/migrate/ の3つと、スキル /z-decide だけ（ほかは対話で AI に頼む）:
  scripts/migrate/z-status.sh [--tsv]       進捗の表（6工程と、次に流すもの）
  scripts/migrate/z-drive.sh --slices=<legacy のコントローラー,...> --timeout=<3h> [--background] | --stop
                                            AI の作業を、指定したスライスの順に直列で進める
  scripts/migrate/z-golden-mutate.sh --run | [--recreate] [--slices=...] [--until HH:MM] [--background]
                                            4 変異を待ちのスライスに流す（夜に）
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
  next [--peek] [--slice <s>]  次の1件を取って印を付け、指示を出す（--peek は見るだけ。--slice はそのスライスだけ）
  check <slice>|_shared [--survivors|--full] [--no-cache]
                            検証する。既定は照合と PHPUnit だけ（数秒）。--survivors は最後の変異の生き残りだけを
                            流し直す（5 finalize）。--full は変異の全体（長い。ふだんは z-golden-mutate に任せる）
  lint <slice>|_shared|--all  機械のレビュー（PHPStan + Larastan、grep）。6 レビューの前段。数秒
  propose                   出力の差分を提案として記録する
  finish <item> [--peek]    検証して通ればコミットし、印を外す（照合と PHPUnit: 自分のスライス、共通のコードを変えたら
                            _shared、全スライスのゴールデン照合。変異は流さない）。--peek は検証だけ
  where <slice>|<名前>      現行（legacy）の関数の場所（ファイル:開始行-終了行）、呼ぶもの、呼ばれるもの。
                            スライスなら移植に要る範囲（入口のアクションからたどれる関数）
  allow <slice> <key> <equivalent|unobservable> <理由>
                            殺せない生き残りを理由付きで許可リストに載せる（変異の合格が allowlist のとき）

内部（z-drive やスキルが呼ぶ。調べるときだけ手で使う）:
  golden <slice>...|--changed|--all|--check   ゴールデンを採取する
  pending                   判断待ちの詳細（/z-decide が読む）
  replay <slice> <scenario> legacy と target でシナリオを再生して並べる（DB を初期化する）
  refresh [--list]          数秒の sh の工程（採取、照合、lint）を、結果が古いスライスだけ流す（z-drive が毎回流す）
  mutate <slice>            1スライスの変異をすべて流す（check --full と同じ）
  verify-all [--mutation off|diff|full]       全スライスを検証して集計する
  decide <ID> <a|b> [補足]  判断を記録する（/z-decide が呼ぶ）。ID は DIV-S06-03、保護ファイルの提案は PROP-<sha>
  decide --policy <文>      方針を記録する（contracts/policies.json）
  integrate                 z-drive のコミット（loop/w1）を主ツリーのブランチへ取り込む。衝突したら捨てる。
                            保護ファイルの変更は取り込まず提案（PROP-<sha>）にする
  release <item>            印を外す（z-drive の後片付け）
  usage [--days N] [--sessions]  1件ごとのトークンと読み込みをトランスクリプトから集計する
  rules version|diff|stale|stamp|ledger  規則の版と変わったあとに確かめていないスライス。ledger は人間の判断の一覧
  slot up|down|info         作業ツリーのスロット
  bootstrap [legacy|target|both]、prepare-test-db、scan-legacy（現行の地図 var/inventory/legacy-map.json を作り直す）
EOF
}

# まだない。段は docs/design/REDESIGN.md の「いまの構造からの移り方」
todo() {
  echo "未実装: $1（docs/design/REDESIGN.md の移り方の段$2）" >&2
  exit 3
}

cmd="${1:-help}"
[ $# -gt 0 ] && shift
case "$cmd" in
  help|-h|--help)
    if [ "${1:-}" = "--all" ]; then help_all; else help_human; fi ;;

  # 人間の入口は scripts/migrate/z-*.sh。status は z-status と同じ
  status) exec python3 "$S/migrate.py" status "$@" ;;
  board)  exec python3 "$S/migrate.py" board "$@" ;;
  show)   exec python3 "$S/show.py" "$@" ;;

  # AI
  next)    exec python3 "$S/migrate.py" next "$@" ;;
  propose) todo propose 2 ;;
  finish)  exec python3 "$S/migrate.py" finish "$@" ;;
  allow)   exec python3 "$S/migrate.py" allow "$@" ;;
  release) exec python3 "$S/migrate.py" release "$@" ;;
  check)
    [ $# -ge 1 ] || { echo "使い方: migrate.sh check <slice> [--survivors|--full]" >&2; exit 2; }
    slice="$1"; shift
    mode=off
    rest=()
    for a in "$@"; do
      case "$a" in
        --fast) mode=off ;;  # 既定と同じ（前の書き方）
        --survivors) mode=recheck ;;
        --full) mode=full ;;
        *) rest+=("$a") ;;
      esac
    done
    exec "$S/verify-slice.sh" "$slice" --mutation "$mode" ${rest[@]+"${rest[@]}"} ;;

  # 内部
  golden)     exec "$S/capture-golden.sh" "$@" ;;
  pending)    exec python3 "$S/migrate.py" pending "$@" ;;
  replay)     exec python3 "$S/migrate.py" replay "$@" ;;
  mutate)
    [ $# -ge 1 ] || { echo "使い方: migrate.sh mutate <slice>（待ちのスライス全部は scripts/migrate/z-golden-mutate.sh）" >&2; exit 2; }
    exec "$S/verify-slice.sh" "$1" --mutation full ;;
  refresh)    exec python3 "$S/refresh.py" "$@" ;;
  lint)       exec python3 "$S/lint.py" "$@" ;;
  verify-all) exec "$S/verify-all.sh" "$@" ;;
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
  scan-legacy)     exec "$S/scan-legacy.sh" "$@" ;;
  where)           exec python3 "$S/scan_legacy.py" where "$@" ;;

  *) echo "不明なコマンド: $cmd" >&2; help_human >&2; exit 2 ;;
esac
