実装はしない。現行のコードを読み（「現行」の行の範囲。入口がずれていれば slice.json に legacy_entries を書く）、endpoints が空ならコントローラーの入口の URL を書く。
slice.json の scenarios に、正常、境界値、エラー、権限、並べ替え、絞り込みを網羅する。
{{> scenario-format}}
{{> seeds}}
現行が時刻や期間で分かれる処理（date()、time()、strtotime() と比べる条件）を持っていたら、シナリオは clock.env の日時の 1 点でしか採取できないので、slice.json の time_logic に場所と条件を書いておく（実装のときに手書きのテストで境界を確かめる）。
現行のエラー応答（500、4xx の本文、CSRF）を移行後に変える見込みのシナリオも strict で採取する（変えるのは実装の仕事で、そのとき divergences.json に書いて diverged にする）。
採取の結果は golden.json を読まず `scripts/migrate.sh golden --summary {{slice}}` か `scripts/migrate.sh scenarios {{slice}} <名前>` で見る（1シナリオ1行。golden.json は HTML のエラー画面が多く大きい）。
scripts/migrate.sh golden {{slice}} で採取してから finish する（採取と 3 変異 z-golden-mutate が終わり、未検出がなくなってから、照合の失敗として次の仕事に導かれる。finish はこの仕事では自分のスライスの照合の失敗を数えず、PHPUnit と他のスライスを壊していないことだけを見る）。
