# AGENTS.md（CI3 -> Laravel 13 + PostgreSQL）

## ドキュメント（優先順位: docs/human > AGENTS.md > docs/ai）
- `docs/human/`: 人間専用。編集しない。変えたいときは `tasks/inbox/` に起票する。コーディングのルールは `docs/human/DEV_GUIDELINE.md`。
- `AGENTS.md`: AI と人間が編集する。日本語で書く。`docs/ai/`: AI 専用。英語でもよい。
- `.md` では強調文字（`**`）を使わない。
- 人間に読ませる文章は短くする。人間向けはチケットの `---` より上と日報だけ。経緯や調査は `---` より下か作業メモに書く。

## 分担（推論の要るものは AI、要らないものは sh）
- AI: シナリオを書く、実装する、テストを書く、生き残った変異体を殺す、判断の材料をまとめる。
- sh（夜間 `scripts/nightly.sh`）: ゴールデンの採取、全スライスのフル検証、検証失敗の自動起票、日報。
- 人間: `scripts/inbox.sh` を見て `scripts/decide.sh` で答える。それ以外は読まなくてよい。
- 長い処理（採取、フルのミューテーション）を AI のセッションで待たない。夜間に任せて、次の作業に移る。
- 全体の流れと理由は `docs/ai/WORKFLOW.md`。

## 契約（contracts/slices/<slice>/）
- `slice.json`: AI が書く。エンドポイント、現行のファイル、テスト、変異させるファイル（`mutate`）、シナリオ。
- `golden.json`: sh（`capture-golden.sh`）だけが書く。手で編集しない。
- `divergences.json`: 現行と意図的に変える挙動。AI が書き、`decision` は人間の判断で決まる。
- 1ファイルの書き手を1つにして、並列のセッションが衝突しないようにする。スライスをまたぐ一覧ファイルは作らない（集計は `var/reports/status.tsv` に生成される）。

## 現行のバグ
- 挙動ごとに `strict`（golden と一致）か `diverged`（`divergences.json` に記録）に分ける。
- 500 エラーのような明らかなバグは AI が直してよい（`approved`、結果欄に事後報告）。
- 判断が分かれるものは `proposed` にして現行と同じ出力のまま進める（`divergences.json` に書けば `/decide` に出る。`inbox/` への起票は要らない）。判断を待って止まらない。target がすでに違う出力を返していて、現行の挙動が危険（セキュリティ、データの消失）なら、判断待ちのあいだは target の出力のままにする。
- 却下されたら `divergences.json` から記録を消し、シナリオを `strict` に戻す。

## AI が決めてよい範囲
- 外から見える出力（HTTP のステータス、ヘッダー、本文、DB の副作用）を変えないもの: 内部構造、テスト、スクリプト、AGENTS.md と docs/ai の運用の細部。
- それ以外（判断が分かれる出力の変更、golden が見ていない画面、バッチ、メール、`docs/human/` の変更）は `inbox/` に起票する。

## タスクボックス（tasks/）
- `inbox/` 人間の番、`ready/` AI の番、`doing/` AI が作業中、`done/` 終わったもの（読まなくてよい。消すのは任意）。
- 1件1ファイル。`tasks/TEMPLATE.md` の形、ファイル名は `YYYY-MM-DD-題名.md`。影響範囲は必ず書く（夜間実行が並列の組み分けに使う。書かないと「全体」扱いで単独になる）。
- AI が起票する判断は `inbox/` に置く。検証失敗の作業チケットは sh が `ready/` に置く。
- 箱の移動は `mv`（`git mv -k` は未追跡のファイルを黙って飛ばす）。1チケット1コミットで、チケットの移動も同じコミットに含める。push はしない。
- 昼に並列で着手するときは `scripts/claim.sh <チケット>` で印を付ける（夜間実行が同じチケットを取らない）。

## 並列のセッション
- worktree ごとにスロット（target のコンテナ、ポート、DB）が自動で割り当たる。worktree で作業を始めたら最初に `scripts/slot.sh up`、終わったら `scripts/slot.sh down`。
- legacy は1つを共有する。`capture-golden.sh` はロックを取って直列に動く。
- 同じスライスを2つのセッションで触らない。影響範囲が「全体」の作業はほかと並行しない。
- 共通ロジックは2つ目のスライスで要ったときだけ `target/app/UseCases/Shared/` に切り出す。既存の `target/app/Services/` は直すまでそのままにする。
- 共通のコード（複数のスライスが使うファイル）はスライスの `mutate` に入れず、`contracts/slices/_shared/slice.json` の `mutate` に入れる。変異は `check _shared` と全体のときだけ流れ、全スライスのテストとゴールデン照合で殺す。共通のコードを変えたら `finish` が `_shared` も検証する。

## スクリプト（場当たりのコマンドは避ける。`var/reports/` は失敗したときだけ読む）
- 入口は `scripts/migrate.sh`（一覧は `help --all`、設計は `docs/ai/REDESIGN.md`）。下の個別のスクリプトはその部品で、移行が終わるまでは直接呼んでもよい。未実装のコマンドは終了コード3を返す。
- 仕事は `scripts/migrate.sh next` で1件取り、`finish <ITEM>` で終える（手順はスキル `/migrate-item`）。人間の判断はスキル `/decide` で受ける。
- `scripts/verify-slice.sh <slice> [--mutation off|diff|full]`: 作業中は `off`（約3秒）、区切りで既定の `diff`（変えたファイルだけ変異）。`full` は夜間に流れる。
- `scripts/capture-golden.sh <slice>|--changed|--check`: シナリオを変えたら `--check` で確かめる。採取は夜間に任せてよい（未採取のシナリオは `PENDING_CAPTURE` になり、失敗扱いにしない）。
- `scripts/verify-all.sh [--mutation full|off]`、`scripts/slot.sh`、`scripts/claim.sh`、`scripts/bootstrap.sh`、`scripts/prepare-test-db.sh`、`scripts/scan-legacy.sh`
- 人間用: `scripts/inbox.sh`、`scripts/decide.sh`。夜間: `scripts/nightly.sh [--dry-run] [--jobs N] [--only 文字列]`（1件の手順は `docs/ai/NIGHTLY.md`）。

## 完了の条件
- PHPUnit は実 PostgreSQL（`ea_target_test`）で動かす。テストは `EA_TEST_DB_PREPARED=1` で migrate:fresh を飛ばし、スレッドごとの DB を使う（`target/tests/bootstrap.php`）。
- チケットの完了: `verify-slice.sh <slice>`（既定の diff）が PASS か PENDING_CAPTURE。
- スライスの完了: 夜間の `--mutation full` で MSI と CoveredMSI がどちらも 85% 以上。届かなければ sh が `ready/` に作業チケットを起票する。
