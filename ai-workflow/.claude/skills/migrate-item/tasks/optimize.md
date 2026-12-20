読むだけで target、scripts、docs/GUIDELINES.md、.claude/skills は直接変えない（変えると finish が止まる）。
1. `scripts/migrate.sh usage --slice {{slice}} --sessions` を流し、このスライスのセッション群のトークン量、通過率、Read 回数、よく読まれたファイルを見る（記録が少なければ `--days 30` も試す）。必要なら `var/drive/sessions/` の該当ログの末尾やエラー行だけを拾って読む（大きなログは丸ごと読まない）。
2. トークンや往復回数が増えた原因を探す:
   - 大きなファイルの丸読みや、同じファイルの繰り返し Read
   - 失敗試行・やり直しの原因（手順の抜け、スクリプトの出力不足、プロンプトの曖昧さ、`where` / `legacy_index` の漏れなど）
   - モデル段階（`scripts/migrate.py` の `START_RUNG`）が過剰または不足している点
3. 次回以降のスライスでも効く具体的な改善案があれば、1 案 1 ファイルで `docs/handoff/<日付>-<短い題>.md` に申し送りとして書く（`docs/handoff/TEMPLATE.md` に従う）。
   - `- 種類: 提案`、`- 仕事: なし`、`- 影響範囲: 全体`（このスライス限定なら `{{slice}}`）
   - `- 変更先:`（scripts/、.claude/skills/、docs/GUIDELINES.md など）と `- 期待効果:`（減らせるトークンや往復回数の見込み）を必ず書く。
   - 選択肢は A（採用して反映する）/ B（見送る）で短く書く。細かい根拠（セッションの数値やログ抜粋）は `---` より下に書く。
   - すでに同じ趣旨の申し送りが `docs/handoff/` にある場合や、効果が小さい場合は出さない。
4. 結果を {{optimize_path}} に書く（commit と analyzed_at は finish が書く）:
```json
{"impl_hash": "{{impl_hash}}",
 "summary": "セッション数・主な所見を 1 文で",
 "proposals": [{"what": "提案の要約 1 文", "handoff": "docs/handoff/2026-12-20-...md"}]}
```
提案がなければ `proposals` は空配列 `[]` にする。
