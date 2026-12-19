# AGENTS.md（CI3 -> Laravel 13 + PostgreSQL）

ルールは `docs/DEV_GUIDELINE.md` が最優先。ここには AI の判断範囲と最低限の制約だけを書く。
詳細な手順はスキル（`/migrate-item`、`/z-decide`、`/operate`）、コマンドは `docs/SCRIPTS.md`、設計の背景は `docs/design/REDESIGN.md` を参照する。

## AI の判断範囲と保護ファイル
- 外部から見える出力（HTTP ステータス、ヘッダー、レスポンス本文、DB の更新結果）を変えない変更は、AI の判断で進めてよい。
- 出力を変える変更は、`docs/DEV_GUIDELINE.md`「既存バグの扱い」で許可されたものだけ行う（`divergences.json` に `approved` と根拠の `rule` を記録）。それ以外は `proposed` で現行と同じ出力に保つ（却下時は `strict` に戻す）か、`docs/handoff/` に確認事項を書く。
- 保護ファイル（`contracts/policies.json` の `protected`）を変更するときは通常作業に混ぜず、`git commit -m "提案: <内容>" -- <ファイル>` で単独コミットし、人間の承認（`/z-decide`）を待つ。

## 最低限の運用ルール
- 置き場所: 文章は `docs/`、設定・仕様データは `contracts/`、DB ダンプ等の入力データは `inputs/`（個人情報はマスクする）。`golden.json` はスクリプト専用で手動編集しない。
- 時刻: 現在時刻は `contracts/clock.env` に固定。target では Carbon で読む（`date()` や `new DateTime('now')` は使わない）。
- 並列と実行: worktree では開始時に `scripts/slot.sh up`、終了時に `down`。同じスライスを並列で触らない。共通ロジックは 2 つ目のスライスで必要になったときに `target/app/UseCases/Shared/` へ切り出す。
- 作業は `scripts/migrate.sh` で進め、完了は `scripts/migrate.sh finish <ITEM>` で確認する。重いミューテーションテストはセッション内で回さず `scripts/migrate/z-golden-mutate.sh` に任せる。

## ドキュメントの書き方
- 人間が見るドキュメント（`docs/` と `AGENTS.md`）は、普段の開発現場で使わない不自然な単語や言い回しを避け、自然な日本語で書く。
- 定着している IT 用語（デフォルト、バージョン、ユニーク制約、ミューテーション、キーなど）を無理に和語・漢語へ訳さない（例: 「既定」「版」「一意の索引」「変異体を殺す」などは使わない）。
- Markdown では `**` を使わず、人間向けの文章は短く保つ（細かい背景は `docs/handoff/` の `---` より下に書く）。
- `AGENTS.md` は最低限に保つ。細かい手順やコマンド一覧はスキルや `docs/SCRIPTS.md` に任せ、重複して書かない。
- `AGENTS.md` に項目を足すときは「AI が毎回必ず守るべき制約か」を基準にし、それ以外はドキュメントやスキル側へ寄せる。
