# AGENTS.md（CI3 -> Laravel 13 + PostgreSQL）

## ドキュメント（優先順位: docs/human > AGENTS.md > docs/ai）
- `docs/human/`: 人間専用。編集しない。変えたいときは `tasks/inbox/` に起票する。
- `AGENTS.md`: AI と人間が編集する。日本語で書く。
- `docs/ai/`: AI 専用。英語でよい。
- `contracts/`: 検証スクリプトが読むデータ。
- コーディングのルールは `docs/human/DEV_GUIDELINE.md` に従う。
- `.md` では強調文字（`**`）を使わない。

## タスクボックス（tasks/）
- 人間の判断が要ること（`proposed` の差分、ルールの提案、申し送り）は、`tasks/TEMPLATE.md` の形で1件1ファイルにして `tasks/inbox/` に置く。ファイル名は `YYYY-MM-DD-題名.md`、日本語で書く。
- 人間が判断を書いて `tasks/ready/` に移したものを実行する。着手したら `tasks/doing/` へ、終わったら結果を書いて `tasks/done/` へ移す。
- `tasks/done/` のファイルは人間が確認して消す。

## 進め方
- `contracts/slices.tsv` のスライスを1つずつ縦割りで実装し、進捗もそこに記録する。
- 次のスクリプトを使い、場当たりのコマンドは避ける。`var/reports/<slice>/` は失敗したときだけ読む。
  - `scripts/bootstrap.sh [legacy|target|both]`: DB の初期化と投入
  - `scripts/capture-golden.sh <slice>`: 現行の挙動を記録
  - `scripts/verify-slice.sh <slice>`: 一致確認、PHPUnit、ミューテーションテスト
  - `scripts/verify-all.sh`: 全スライスの集計
  - `scripts/scan-legacy.sh`: 現行コードの被参照数の調査
- 共通ロジックは、2つ目のスライスで必要になったときだけ `app/UseCases/Shared/` に切り出す。既存の `app/Services/` は直すまでそのままにする。

## 現行のバグ
- 挙動ごとに `strict`（`contracts/golden/<slice>.json` と一致）か `diverged`（`contracts/divergences.json` に記録）に分ける。
- 500 エラーのような明らかなバグは `approved` として直してよい。判断が分かれるものは、人間が承認するまで `proposed` のまま現行と同じ出力にする。

## 完了の条件
- PHPUnit は SQLite ではなく実 PostgreSQL（`ea_target_test`）で動かす。
- `verify-slice.sh` が通り、MSI と CoveredMSI がどちらも 85% 以上。
