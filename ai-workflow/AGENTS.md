# AGENTS.md（CI3 -> Laravel 13 + PostgreSQL）

## ドキュメント（優先順位: docs/human > AGENTS.md > docs/ai）
- `docs/human/`: 人間専用。編集しない。変えたいときは `tasks/inbox/` に起票する。
- `AGENTS.md`: AI と人間が編集する。日本語で書く。
- `docs/ai/`: AI 専用。英語でよい。
- `contracts/`: 検証スクリプトが読むデータ。
- コーディングのルールは `docs/human/DEV_GUIDELINE.md` に従う。
- `.md` では強調文字（`**`）を使わない。
- 正解判定: 出力が正しいかを判定する仕組み。このプロジェクトでは `contracts/golden/` と `verify-slice.sh`。

## タスクボックス（tasks/）
- 箱は持ち主で分ける。
  - `inbox/`: 人間の番（判断、問い返しへの回答、日報）。朝はここだけ見ればよい。
  - `ready/`: AI の番（判断済み、または人間が直接置いた「作業」）。
  - `doing/`: AI が作業中。夜間実行が途中で止まったら、次回はここから再開する。
  - `done/`: 結果を書いたもの。人間が確認して消す。
- 1件1ファイル。`tasks/TEMPLATE.md` の形で、ファイル名は `YYYY-MM-DD-題名.md`、日本語で書く。
- AI が起票するチケットはすべて `inbox/` に置き、選択肢ごとの影響と推奨案を書く。
- チケットは1ファイルだけで引き継げるように書く。会話にしか残っていない発見は、作業メモに書き足す。
- 判断があいまいなら、作業せずに問い返し欄に書いて `inbox/` に戻す。
- 箱の移動は `mv` で行い、移したあと `ls` で確かめる（`git mv -k` は未追跡のファイルを黙って飛ばす）。
- 1チケット1コミット。チケットの移動と結果の記入も同じコミットに含め、結果欄にコミットを書く。push はしない。
- 影響範囲が「全体」のチケットは、ほかのチケットと並行して進めない。

## AI が決めてよい範囲
- 自分で決めて、結果欄に事後報告する。
  - 外から見える出力（HTTP のステータス、ヘッダー、本文、DB の副作用）を変えないもの。内部の構造、テスト、スクリプト、AGENTS.md の運用の細部。
  - 500 エラーのような明らかなバグを直すもの（`approved`）。
- `inbox/` に起票して、承認まで現行と同じ出力にしておく（`proposed`）。
  - 外から見える出力を変えるもので、判断が分かれるもの。
  - 正解判定のない範囲（golden が見ていない画面、バッチ、メール送信など）の挙動。
  - `docs/human/` の変更が要るもの。

## 夜間実行
- `scripts/nightly.sh` が `doing/` と `ready/` のチケットを1件ずつ、別々のセッションで処理し、最後に `verify-all.sh` を通して日報を `inbox/` に書く。
- 1件の処理手順は `docs/ai/NIGHTLY.md`、日報の書き方は `docs/ai/NIGHTLY-REPORT.md`。
- 止まる条件（スクリプトが判定する）: 着手の期限を過ぎた、チケットが `done/` にも `inbox/` にも移っていない、未コミットの変更が残った、同じチケットを2回選んだ。

## 進め方
- `contracts/slices.tsv` のスライスを1つずつ縦割りで実装し、進捗もそこに記録する。
- 次のスクリプトを使い、場当たりのコマンドは避ける。`var/reports/<slice>/` は失敗したときだけ読む。
  - `scripts/bootstrap.sh [legacy|target|both]`: DB の初期化と投入
  - `scripts/capture-golden.sh <slice>`: 現行の挙動を記録
  - `scripts/verify-slice.sh <slice>`: 一致確認、PHPUnit、ミューテーションテスト
  - `scripts/verify-all.sh`: 全スライスの集計
  - `scripts/scan-legacy.sh`: 現行コードの被参照数の調査
  - `scripts/nightly.sh [--dry-run]`: 夜間実行
- 共通ロジックは、2つ目のスライスで必要になったときだけ `app/UseCases/Shared/` に切り出す。既存の `app/Services/` は直すまでそのままにする。

## 現行のバグ
- 挙動ごとに `strict`（`contracts/golden/<slice>.json` と一致）か `diverged`（`contracts/divergences.json` に記録）に分ける。
- 直すときは `decision` を `approved` にする。判断待ちは `proposed` にして、現行と同じ出力にしておく。
- 却下して現行どおりにするときは、`contracts/divergences.json` から記録を消し、golden のシナリオを `strict` にする（検証スクリプトは `approved` と `proposed` しか扱わない）。

## 完了の条件
- PHPUnit は SQLite ではなく実 PostgreSQL（`ea_target_test`）で動かす。
- `verify-slice.sh` が通り、MSI と CoveredMSI がどちらも 85% 以上。
