---
name: operate
description: 人間が移行を動かす、止める、様子を見る、AI に指示する、ガイドラインを変えるときの手順。人間が /operate と打ったとき、または「ループを動かして」「いまどうなってる」「ガイドラインを変えた」「この判断を取り消したい」のように運用のことを頼んだときに使う。コマンドの一覧は docs/SCRIPTS.md。
---

# /operate: 人間の運用を手伝う

相手は人間。したいことを聞き、該当する手順のコマンドを流して、結果を数行で返す。実装はしない（実装は worker の仕事として状態から導かれる）。
コマンドの詳しい引数は `docs/SCRIPTS.md`。ここにない頼みは、その表から選ぶ。

## 最初に

`scripts/migrate.sh status` を流し、3行にまとめて伝える: ループは動いているか、判断待ちの件数（規則が足りないための問いの件数）、6工程すべて ✓ のスライスの数。そのあと「何をしますか」と聞く。人間がすでに頼みを言っていれば、聞かずに下の手順へ進む。

## 手順

### 様子を見る
- `status` の要約を返す。スライスごとの工程を見たいと言われたら `scripts/migrate.sh board`（Excel に貼るなら `--tsv`）。失敗しているスライスがあれば、`scripts/migrate.sh show <slice> --diff` を開くか聞く。
- 「AI がいま何をしているか」は status のループの行（worker ごとの仕事）。ログは var/loop/。

### ループを動かす、止める
- 動かす: `scripts/migrate.sh start --workers N`。N を聞かれなければ 2。権限は `.claude/settings.json`（対話のセッションとループで同じ。保護ファイルなので、何を許すかは人間が決める）。ループにだけ足したい許可があれば `CLAUDE_SETTINGS` で渡す。
- 止める: `scripts/migrate.sh stop`。作業中の変更は WIP として次に渡ると伝える。
- 定時に動かしたい、夜間に変異を流したい: 流すコマンドは `scripts/migrate.sh start` と `scripts/migrate.sh mutate --stale --until HH:MM`（`docs/SCRIPTS.md` の「夜間」）。cron などへの登録は人間がする（その人の端末の設定なので、AI は書かない）。

### 判断に答える
- `/decide` に任せる。1行で答えたいと言われたら `scripts/decide.sh <ファイル> <答え>` を流す。
- 規則が足りないための問い（理由が 規則がない / あいまい / 矛盾）に答えたら、「ガイドラインに足しますか」と1回だけ聞く。はいなら答えに「ガイドラインに足す」を添える。

### AI に新しく頼む
- 仕事はファイルにしない。頼みの種類で置き場が決まる:
  - 新しいスライス: `contracts/slices/<Snn-名前>/slice.json` に endpoints と legacy_files だけを書いて置く。シナリオを書く仕事として導かれる。人間と一緒に書いてよい。
  - 全体に効く決まり: 方針なら `scripts/migrate.sh decide --policy "<文>"`、基準なら docs/DEV_GUIDELINE.md を人間が書く（下の「ガイドラインを変える」）。
  - 1回きりの調べもの: このセッションで答える。ループには渡さない。
- 「明日までに S07 を」のような順番の指示は、仕組みに置き場がない。そう伝え、急ぐならこのセッションで `scripts/migrate.sh next --peek` の順を見せる。

### ガイドラインを変える
- docs/DEV_GUIDELINE.md は人間の文書。人間が書く。AI が文を整えるときは提案にとどめ、書き込むのは人間の了承のあと。
- 書いたら `scripts/migrate.sh rules stale` を流し、「確かめていないスライス N件。ループが影響を洗い出し、影響があったスライスだけを直します」と伝える。全スライスを作り直す必要はない。
- 変えた文がこれまでの判断と食い違いそうなら `/audit-rules` を勧める。

### 判断を取り消す、変える
- 差分の判断: `scripts/migrate.sh decide <DIV-ID> b` で却下にすると、記録を消してシナリオを strict に戻す仕事が導かれる。
- 方針: contracts/policies.json は保護ファイル。変更は「提案:」のコミットにし、人間が `/decide` で答える。

### 矛盾を探す
- `/audit-rules` に任せる。

## しないこと

- スロット0（主ツリーの DB）を初期化するコマンドを流す。確かめるときは `EA_SLOT=9`。
- 保護ファイル（contracts/policies.json の protected）を直接書き換える。
- 人間の端末の設定（crontab、権限の設定、インストール）を AI が決めて変える。
- 長い変異（`mutate --stale`、`check --full`、`verify-all --mutation full`）を流して待つ。流すなら裏で流し、終わったら board で見ると伝える。
