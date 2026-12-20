照合の失敗は target を golden に合わせる。golden が誤っていそうなら直さずに docs/handoff/ に問いを書いて終わる。
data/contracts/golden-exemptions.json のルール（500 を 4xx で弾く、エラー本文の形、CSRF の 419）に当たる違いは照合が対象外として通すので、divergences.json に書かない。
詳細は var/reports/{{slice}}/summary.json の failures。slice.json の mutate（target の実装ファイル）と tests（足したテスト）が空なら、作ったファイルを書く（ミューテーションとレビューの対象になる）。
slice.json に time_logic があれば、その境界（前後の時刻、日付の変わり目）を freezeClock($at) の PHPUnit テストで確かめる（期待値は legacy のコードを読んで決める）。
