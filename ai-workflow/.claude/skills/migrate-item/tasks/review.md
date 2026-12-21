読むだけで target のコードは変えない（変えると finish が止まる）。
scripts/migrate.sh lint {{slice}} を流して機械の指摘を見たうえで、{{since}}slice.json の mutate のファイルを docs/GUIDELINES.md と一般的なプラクティス（IDOR、N+1、一括代入、生 SQL、hidden、置き場所、型注釈、例外の扱い、Laravel の標準の書き方）に照らして読む。
現行に時刻や期間で分かれる処理があるのに、その境界を確かめる手書きのテストがなければ（slice.json の time_logic）、action: fix で指摘する。allowed-mutants.json の理由が「DB にだけ出る:」で始まる許可に、その DB の値を確かめるテストがないときも同じ。「件数の既定:」で始まる許可に、limit なしの件数を確かめるテストがないときも同じ。
結果を {{review_path}} に書く（commit と reviewed_at は finish が書く）:
```json
{"impl_hash": "{{impl_hash}}",
 "findings": [{"id": "R1", "rule": "GUIDELINES セキュリティ: IDOR", "where": "app/...:12",
               "what": "何が起きるか1文", "action": "fix", "status": "open", "note": ""}]}
```
前のレビューからの差分を見る2回目以降は、差分の外で新しく見つけたものを fix にするのは、情報の漏れ、権限、500 だけにする（それ以外は action: none で note に残す。直しとレビューの往復が終わらないため）。
fix にする前に、現行の挙動を golden（`scripts/migrate.sh scenarios {{slice}} <名前>`）で確かめる。推測した現行の挙動で指摘しない。
action: 直せるものは fix（次の仕事になる）、人間の判断が要るものは ask（docs/handoff/ に問いを書き note にファイル名）、lint の指摘で直さなくてよいものは none（note に理由）。指摘がなければ findings は空。
