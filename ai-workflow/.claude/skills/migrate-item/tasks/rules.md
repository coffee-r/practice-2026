ルールの差分{{diff}}を読み、まだ確認していないスライスごとに target のコード（slice.json の mutate）と契約（scenarios、divergences.json）が変わったルールに沿っているかを見る。
grep で検査できるルール（禁止の関数やクラスなど）は全スライスを一度に見る。
影響なし: slice.json の rules_version を {{cur}} にする。ただし前の版の rules_impact が残っているスライスは、rules_impact の version だけを {{cur}} にする（前の todo はまだ直していないので消さない）。
影響あり: slice.json に rules_impact を書く（{"version": "{{cur}}", "rule": 変わったルールの文, "todo": 直すこと1〜3行, "where": ファイル:行}）。rules_version は変えない。前の版の rules_impact が残っていれば、rule、todo、where に今回の分を足し、version を {{cur}} にする。
差分の起点はスライスごとに最後に確かめた版なので、差分に出ていない前の変更は読み直さない。
コードは直さない（直すのはスライスごとの次の仕事）。ルールがあいまいで影響を決められなければ docs/handoff/ に問いを書く（理由は「規則があいまい」）。調べ方（grep の式）は finish の --note に書く（コミットの本文になる）。
