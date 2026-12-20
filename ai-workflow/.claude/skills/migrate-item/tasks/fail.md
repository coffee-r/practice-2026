照合の失敗は target を golden に合わせる。golden が誤っていそうなら直さずに docs/handoff/ に問いを書いて終わる。
現行と変える違い（500 を 4xx で弾く、エラー本文の形、CSRF の 419 など）は、SKILL.md の手順 5 のとおり divergences.json に書いてシナリオを diverged にする。
詳細は var/reports/{{slice}}/summary.json の failures。slice.json の mutate（target の実装ファイル）と tests（足したテスト）が空なら、作ったファイルを書く（ミューテーションとレビューの対象になる）。
slice.json に time_logic があれば、その境界（前後の時刻、日付の変わり目）を freezeClock($at) の PHPUnit テストで確かめる（期待値は legacy のコードを読んで決める）。
allowed-mutants.json に理由が「DB にだけ出る:」で始まる許可があれば、その表と列の値を PHPUnit テストで確かめる（期待値は legacy のコードを読んで決める）。
「件数の既定:」で始まる許可（POL-005）があれば、PHPUnit テストで 1,001 件を作り、limit を送らない一覧が 1,000 件返すことを確かめる（件数は legacy のコードを読んで決める）。
落ちたのが probe_ で始まるシナリオ（変異のあとにスクリプトが境界の入力から足したもの）なら、それは移植の取りこぼし（legacy では応答が変わる入力を target が同じに扱っている）。直したら finish に --note "取りこぼし: <シナリオ名>" を付ける（コミットの本文になる）。
