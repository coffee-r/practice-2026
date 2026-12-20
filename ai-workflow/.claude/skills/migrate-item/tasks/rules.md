ルールの差分{{diff}}を読み、まだ確認していないスライスごとに target のコード（slice.json の mutate）と契約（scenarios、divergences.json）が変わったルールに沿っているかを見る。
grep で検査できるルール（禁止の関数やクラスなど）は全スライスを一度に見る。
影響なし: slice.json の rules_version を {{cur}} にする。
影響あり: slice.json に rules_impact を書く（{"version": "{{cur}}", "rule": 変わったルールの文, "todo": 直すこと1〜3行, "where": ファイル:行}）。rules_version は変えない。
コードは直さない（直すのはスライスごとの次の仕事）。ルールがあいまいで影響を決められなければ docs/handoff/ に問いを書く（理由は「規則があいまい」）。調べ方（grep の式）はコミット本文に書く。
