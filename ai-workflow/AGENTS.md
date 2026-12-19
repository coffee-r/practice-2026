# AGENTS.md（CI3 -> Laravel 13 + PostgreSQL）

## ドキュメント（優先順位: docs/DEV_GUIDELINE.md > AGENTS.md > docs/design）
- docs/ は書き手でなく中身で分ける。人や AI が読んで判断に使う文章だけを置き、スクリプトやコンテナが読むデータは docs/ の外に置く。
- よく開くものは docs/ の直下に置く。
  - `docs/DEV_GUIDELINE.md`: 基準。コーディングと移行のルール。人間が書く（保護ファイル）。
  - `docs/SCRIPTS.md`: 人間向けの sh のリファレンス（したいこと → コマンド、気をつけること、crontab の例）。AI が書く。コマンドを足したら表にも足す。
- `docs/design/`: 設計の検討と記録（設計の見直しと進み具合、Oracle への持ち込み）。AI が書く。英語でもよい。
- `docs/handoff/`: 申し送り（AI から人間への問い）。AI が書き、人間が答える（下の「申し送り」）。保護ファイルではない。
- `docs/reference/`: 人間が渡す参照資料（テーブル定義一覧など）。DB の dump のように機械が読み込むデータは `inputs/` に置く（`inputs/dumps/` は git に入らない。個人情報をマスクしてから置く）。
- `AGENTS.md`: AI と人間が編集する。日本語で書く。

## 保護ファイル（変えるには人間の承認が要る）
- 一覧と理由は `contracts/policies.json` の `protected`（docs/DEV_GUIDELINE.md、docs/reference、AGENTS.md、policies.json、clock.env、権限の設定など）。
- AI が変えてよい。ただし取り込み（integrate）はその部分を main に入れず、提案（`PROP-<sha>`）として止める。status の判断待ちに出て、人間が `/decide` で通したものだけが入る。残りの変更は止めずに取り込む。
- 変えるときは、仕事の変更と混ぜずに、その変更だけを `git commit -m "提案: <何を、なぜ>" -- <ファイル>` でコミットする（finish がコミットするのは契約、target、docs/handoff だけ。コミットしないと WIP に残り、提案にならない）。理由はコミットの本文に書く（/decide で人間に見せる）。
- 提案のあいだも、ほかの作業は今の中身（main）の規則で進める。
- `.md` では強調文字（`**`）を使わない。
- 人間に読ませる文章は短くする。人間向けは `scripts/migrate.sh status` の出力と、申し送り（`docs/handoff/`）の `---` より上だけ。経緯や調査は `---` より下に書く。

## 分担（推論の要るものは AI、要らないものは sh）
- AI: シナリオを書く、実装する、テストを書く、生き残った変異体を殺す、判断の材料をまとめる。
- sh: ループ（`scripts/migrate.sh start`）が仕事を契約と git から導いて1件1セッションで AI を起こし、取り込む。夜間（`scripts/nightly.sh`）はゴールデンの採取と全スライスのフル検証だけ。
- 人間: `scripts/migrate.sh status` を見て、スキル `/decide` で答える（差分、問い、保護ファイルの提案）。それ以外は読まなくてよい。
- 長い処理（採取、フルのミューテーション）を AI のセッションで待たない。夜間に任せて、次の作業に移る。
- 人間の運用はスキル `/operate` と `docs/SCRIPTS.md`。設計の理由（困りごとと対策）は `docs/design/REDESIGN.md`。

## 契約（contracts/slices/<slice>/）
- `slice.json`: AI が書く。エンドポイント、現行のファイル、テスト、変異させるファイル（`mutate`）、シナリオ。
- `golden.json`: sh（`capture-golden.sh`）だけが書く。手で編集しない。
- `divergences.json`: 現行と意図的に変える挙動。AI が書き、`decision` は人間の判断で決まる。
- `contracts/clock.env`: 採取とテストの「今」（全スライスで1つ）。legacy-app は libfaketime、target のテストは `freezeClock()`（Carbon::setTestNow）で固定する。target で今を読むコードは Carbon で読む（`new DateTime('now')`、`date()` は固定されない）。シナリオの日付はこの日時から見て書く。
- 1ファイルの書き手を1つにして、並列のセッションが衝突しないようにする。スライスをまたぐ一覧ファイルは作らない（集計は `var/reports/status.tsv` に生成される）。

## 現行のバグ
- 挙動ごとに `strict`（golden と一致）か `diverged`（`divergences.json` に記録）に分ける。
- 500 エラーのような明らかなバグは AI が直してよい（`approved`、コミットのメッセージで事後報告）。
- 判断が分かれるものは `proposed` にして現行と同じ出力のまま進める（`divergences.json` に書けば `/decide` に出る。申し送りの起票は要らない）。判断を待って止まらない。target がすでに違う出力を返していて、現行の挙動が危険（セキュリティ、データの消失）なら、判断待ちのあいだは target の出力のままにする。
- 却下されたら `divergences.json` から記録を消し、シナリオを `strict` に戻す。

## AI が決めてよい範囲
- 外から見える出力（HTTP のステータス、ヘッダー、本文、DB の副作用）を変えないもの: 内部構造、テスト、スクリプト、docs/design の運用の細部。
- 保護ファイルの変更は差分を作って提案にする（上の「保護ファイル」）。問いを起票しなくてよい。
- それ以外（判断が分かれる出力の変更、golden が見ていない画面、バッチ、メール）は `docs/handoff/` に問いを書く（申し送り）。

## 申し送り（docs/handoff/）
- AI の仕事の一覧はファイルにしない。毎回 `scripts/migrate.sh next` が契約（`contracts/slices/`）と検証の結果から導く。
- `docs/handoff/` には、AI が人間に聞く問い（申し送り）だけを置く。1件1ファイル、`docs/handoff/TEMPLATE.md` の形、ファイル名は `YYYY-MM-DD-題名.md`。`- 仕事: <ITEM>` を書く（答えが出るまでその仕事は取られない）。
- 問いには、自分で決められなかった理由（規則がない / 規則があいまい / 規則が矛盾 / 権限の外 / 確かめられない と、見た規則）を書く。規則で解けるもの（前の3つ）は、次から AI が自分で決められる規則の案（`- ガイドラインに足す案:`）も書き、人間にガイドラインの更新を促す。欠けていると finish が止まる。
- 答えが「ガイドラインに足す」を認めていたら、反映する AI が案を入れる先（DEV_GUIDELINE か policies.json）の変更だけを提案としてコミットする。
- 人間が答える（`/decide` か `scripts/decide.sh`）と、答えの反映が AI の仕事として導かれる。反映した AI が問いを `git rm` で消し、finish がいっしょにコミットする。push はしない。

## 規則が変わったとき
- 人間が DEV_GUIDELINE か方針（policies.json の POL-*）を変えると、規則の版（`scripts/migrate.sh rules version`）が変わる。移したスライスを全部作り直さない。
- next がまず `_shared/rules-<版>` を出す。差分を読み、スライスごとに影響なしなら slice.json の `rules_version` を上げ、影響ありなら `rules_impact` を書く（コードは直さない）。
- `rules_impact` のあるスライスは `<slice>/rules-<版>` として出る。直して `rules_version` を上げ、`rules_impact` を消す。出力が変わるなら divergences.json に proposed で記録し、`rule` に規則の文を書く。

## 並列のセッション
- worktree ごとにスロット（target のコンテナ、ポート、DB）が自動で割り当たる。worktree で作業を始めたら最初に `scripts/slot.sh up`、終わったら `scripts/slot.sh down`。
- legacy は1つを共有する。`capture-golden.sh` はロックを取って直列に動く。
- 同じスライスを2つのセッションで触らない。影響範囲が「全体」の作業はほかと並行しない。
- 共通ロジックは2つ目のスライスで要ったときだけ `target/app/UseCases/Shared/` に切り出す。既存の `target/app/Services/` は直すまでそのままにする。
- 共通のコード（複数のスライスが使うファイル）はスライスの `mutate` に入れず、`contracts/slices/_shared/slice.json` の `mutate` に入れる。変異は `check _shared` と全体のときだけ流れ、全スライスのテストとゴールデン照合で殺す。共通のコードを変えたら `finish` が `_shared` も検証する。

## スクリプト（場当たりのコマンドは避ける。`var/reports/` は失敗したときだけ読む）
- 入口は `scripts/migrate.sh`（一覧は `help --all`、設計は `docs/design/REDESIGN.md`）。下の個別のスクリプトはその部品で、移行が終わるまでは直接呼んでもよい。未実装のコマンドは終了コード3を返す。
- 仕事は `scripts/migrate.sh next` で1件取り、`finish <ITEM>` で終える（手順はスキル `/migrate-item`）。人間の判断はスキル `/decide` で受ける。
- `scripts/verify-slice.sh <slice> [--mutation off|diff|full]`: 作業中は `off`（約3秒）、区切りで既定の `diff`（変えたファイルだけ変異）。`full` は夜間に流れる。
- `scripts/capture-golden.sh <slice>|--changed|--check`: シナリオを変えたら `--check` で確かめる。採取は夜間に任せてよい（未採取のシナリオは `PENDING_CAPTURE` になり、失敗扱いにしない）。
- `scripts/verify-all.sh [--mutation full|off]`、`scripts/slot.sh`、`scripts/bootstrap.sh`、`scripts/prepare-test-db.sh`、`scripts/scan-legacy.sh`
- ループ: `scripts/migrate.sh start [--workers N]`、`stop`、`integrate`（中身は `scripts/loop.py`）。worker は `var/worktrees/w<i>` とスロット i を使い回し、`--settings`（例: `scripts/loop-settings.example.json`）で権限を渡した `claude -p` を1件ごとに起こす。
- 人間用: `scripts/inbox.sh`、`scripts/decide.sh`。夜間: `scripts/nightly.sh [--skip-capture]`（採取とフル検証だけ）。

## 完了の条件
- PHPUnit は実 PostgreSQL（`ea_target_test`）で動かす。テストは `EA_TEST_DB_PREPARED=1` で migrate:fresh を飛ばし、スレッドごとの DB を使う（`target/tests/bootstrap.php`）。
- 1件の完了: `scripts/migrate.sh finish <ITEM>` が通ってコミットされること（自分のスライスの diff、共通コードを変えたら _shared、全スライスのゴールデン照合）。シナリオを書く仕事は実装しないので、自分のスライスの照合の失敗は数えない（PHPUnit とほかのスライスだけを見る）。
- スライスの完了: 夜間の `--mutation full` で、生き残った変異体が全部「殺した」か「許可リストに理由がある」こと（`contracts/policies.json` の `mutation_gate`。MSI の割合は参考）。区切りの diff では変えた行の生き残りだけを見る。説明のない生き残りがあれば next が仕事として導く。
- 許可リスト（`contracts/slices/<slice>/allowed-mutants.json`）に載せてよいのは、等価（どんな入力でも応答と DB が変わらない）か、外から見えない（契約の外で観測できない）ものだけ。`scripts/migrate.sh allow <slice> <key> equivalent|unobservable <理由>` で理由を書く。入力の検査、境界値、絞り込み、件数のように応答が変わりうるものは載せずにテストで殺す。迷ったら殺す。覆われていない変異体は載せられない。
