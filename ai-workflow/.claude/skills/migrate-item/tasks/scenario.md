実装はしない。現行のコードを読み（「現行」の行の範囲。入口がずれていれば slice.json に legacy_entries を書く）、endpoints が空ならコントローラーの入口の URL を書く。
slice.json の scenarios に、正常、境界値、エラー、権限、並べ替え、絞り込みを網羅する。auth は false、true（API の Basic 認証）、"session"（管理者でログインしたセッション。legacy はシナリオごとに /login と /login/validate でログインし cookie と X-CSRF を付ける。target の照合は actingAs。--http で照合するなら target にも同じパスのログインが要る）。
現行が時刻や期間で分かれる処理（date()、time()、strtotime() と比べる条件）を持っていたら、シナリオは clock.env の日時の 1 点でしか採取できないので、slice.json の time_logic に場所と条件を書いておく（実装のときに手書きのテストで境界を確かめる）。
現行のエラー応答（500、4xx の本文、CSRF）を移行後に変えるシナリオも strict のままでよい（data/contracts/golden-exemptions.json のルールに当たる違いは、照合が対象外として通す）。
scripts/migrate.sh golden {{slice}} で採取してから finish する（採取と 3 変異 z-golden-mutate が終わり、未検出がなくなってから、照合の失敗として次の仕事に導かれる。finish はこの仕事では自分のスライスの照合の失敗を数えず、PHPUnit と他のスライスを壊していないことだけを見る）。
