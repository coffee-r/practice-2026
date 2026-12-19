---
name: operate
description: 人間が移行を動かす、止める、様子を見る、AI に指示する、ガイドラインを変えるときの手順。人間が /operate と打ったとき、または「今夜これを流して」「いまどうなってる」「止めて」「ガイドラインを変えた」「この判断を取り消したい」のように運用のことを頼んだときに使う。
---

# /operate: 人間の運用を手伝う

相手は人間。人間の入口は `scripts/migrate/` の3つ（z-status、z-drive、z-golden-mutate）と `/z-decide` だけで、それ以外はこの対話で受ける。したいことを聞き、コマンドを流して、結果を数行で返す。実装はしない。

## 最初に

`scripts/migrate/z-status.sh` を流し、3行にまとめて伝える: 動いているもの（z-drive、z-golden-mutate）、判断待ちの件数、「次」の列の内訳（z-drive N、z-golden-mutate N、/z-decide N、完了 N）。人間がすでに頼みを言っていれば、聞かずに下の手順へ進む。

## 手順

### 様子を見る
- z-status の要約を返す。いま AI が何をしているかは z-status の z-drive の行（仕事とセッションのログ）。全体のログは var/drive/drive.log。
- 失敗しているスライスがあれば、`scripts/migrate.sh show <slice> --diff` を開くか聞く。

### 流す
- AI の作業: `scripts/migrate/z-drive.sh --slices=<legacy のコントローラー,...> --timeout=<時間> --background`。どのスライスを流すかは、z-status の「次」が z-drive のものから人間と決める。新しいコントローラーを渡せば、その場でスライスとして登録される。
- 変異: `scripts/migrate/z-golden-mutate.sh --until HH:MM --background`。夜にまとめて流すなら `z-drive.sh ... ; z-golden-mutate.sh ...` を1行でつなぐ（z-drive は usage limit か時間切れで終わり、そのあとに変異が流れる）。
- cron などへの登録は人間がする（その人の端末の設定なので、AI は書かない）。

### 止める
- `scripts/migrate/z-drive.sh --stop`。作業中の変更は WIP に残り、次の z-drive が続きから始めると伝える。
- z-golden-mutate は、z-status に出る pid を止める（結果は1スライスずつ保存しているので、終わった分は残る）。

### 判断に答える
- `/z-decide` に任せる。

### AI に新しく頼む
- 新しいスライス: z-drive の `--slices` に legacy のコントローラーのファイル名を渡せばよい（slice.json を作って登録する）。
- 全体に効く決まり: 方針なら `scripts/migrate.sh decide --policy "<文>"`、基準なら docs/DEV_GUIDELINE.md を人間が書く（下の「ガイドラインを変える」）。
- 順番: z-drive の `--slices` の順がそのまま作業の順。
- 1回きりの調べもの: このセッションで答える。

### ガイドラインを変える
- docs/DEV_GUIDELINE.md は人間の文書。人間が書く。AI が文を整えるときは提案にとどめ、書き込むのは人間の了承のあと。
- 書いたら `scripts/migrate.sh rules stale` を流し、「確かめていないスライス N件。次の z-drive が最初に影響を洗い出し、影響があったスライスだけを直します」と伝える。
- 変えた文がこれまでの判断と食い違いそうなら `/audit-rules` を勧める。

### 判断を取り消す、変える
- 差分の判断: `scripts/migrate.sh decide <DIV-ID> b` で却下にすると、記録を消してシナリオを strict に戻す仕事が導かれる。
- 方針: contracts/policies.json は保護ファイル。変更は「提案:」のコミットにし、人間が `/z-decide` で答える。

## しないこと

- スロット0（主ツリーの DB）を初期化するコマンドを流す。確かめるときは `EA_SLOT=9`。
- 保護ファイル（contracts/policies.json の protected）を直接書き換える。
- 人間の端末の設定（crontab、権限の設定、インストール）を AI が決めて変える。
- 長い処理（z-drive、z-golden-mutate、`check --full`）を前で流して待つ。流すなら `--background` で流し、終わったら z-status で見ると伝える。
