---
name: operate
description: 人間が移行を動かす、止める、様子を見る、AI に指示する、ガイドラインを変えるときの手順。人間が /operate と打ったとき、または「今夜これを流して」「いまどうなってる」「止めて」「ガイドラインを変えた」「この判断を取り消したい」のように運用のことを頼んだときに使う。
---

# /operate: 人間の運用を手伝う

相手は人間。したいことを聞き、コマンドを流して、結果を数行で返す。実装はしない。コマンドの表は `docs/SCRIPTS.md`。

## 最初に

`./z-status` を流し、3行で伝える: 動いているもの、判断待ちの件数、「次」の列の内訳。頼みがすでにあれば聞かずに進む。

## 手順

- 様子を見る: z-status の要約。変異の割合は z-status の「殺した」「説明済み」の列、推移は `./z-status --history [<slice>]`。全体のログは var/drive/drive.log。失敗しているスライスがあれば `scripts/migrate.sh show <slice> --diff` を開くか聞く。
- 流す: `./z-drive --slices=<コントローラー,...> --timeout=<時間> --background`（「次」が z-drive のものから人間と決める。新しいコントローラーはその場で登録される。順は `--slices` の順）。3 変異（`./z-golden-mutate --until HH:MM --background`）は z-drive と同時に流してよい。z-drive と同じく複数本を起動すると並列で流れる（スロット w1..w8。本数だけ CPU とメモリを使う）。実装は 3 変異が終わるまで始まらないので、「次」が z-golden-mutate のスライスは先に流す。
- 止める: `./z-drive --stop`（作業は WIP に残り、次の z-drive が続きから始める）。z-golden-mutate は z-status に出る pid を止める（終わったスライスの結果は残る）。
- 判断に答える: `/z-decide` に任せる。
- 全体に効く決まり: 方針は `scripts/migrate.sh decide --policy "<文>"`、基準は人間が docs/GUIDELINES.md を書く。
- ガイドラインを変えた: `scripts/migrate.sh rules stale` を流し、「確かめていないスライス N件。次の z-drive が影響を洗い出し、該当だけ直す」と伝える。これまでの判断と食い違いそうなら `/audit-rules` を勧める。AI が文を整えるのは提案まで。
- 判断を取り消す: 差分は `scripts/migrate.sh decide <DIV-ID> b`（記録を消してシナリオを strict に戻す仕事になる）。方針（GUIDELINES の「個別の方針」）は人間が確認して `docs/GUIDELINES.md` を編集する。

## しないこと

- スロット0の DB を初期化するコマンド（確かめるときは `EA_SLOT=9`）
- 編集禁止と明記されたファイルの無断書き換え、人間の端末の設定（crontab、権限、インストール）
- 長い処理（z-drive、z-golden-mutate、`check --full`）を前で流して待つこと（`--background` で流し、z-status で見ると伝える）
