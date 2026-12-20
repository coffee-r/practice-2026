実装はしない。現行のコードを読み（「現行」の行の範囲。入口がずれていれば slice.json に legacy_entries を書く）、endpoints が空ならコントローラーの入口の URL を書く。
slice.json の scenarios に、正常、境界値、エラー、権限、並べ替え、絞り込みを網羅する。auth は false、true（API の Basic 認証）、"session"（管理者でログインしたセッション。legacy はシナリオごとに /login と /login/validate でログインし cookie と X-CSRF を付ける。target の照合は actingAs。--http で照合するなら target にも同じパスのログインが要る）。
初期データ（管理者、プロバイダー Jane Doe、サービス 1 件、顧客 1 件）だけでは試せない状態（管理者以外の利用者、件数の多い一覧など）は、data/contracts/seeds/ の仮想データを slice.json の "seeds": ["staff"] のように選んで足す（next の「仮想データ」に一覧がある。採取、変異、照合の全部で legacy と target の両方に入る）。仮想データの利用者でログインするシナリオは auth を "session:<ログイン名>" にする（ログイン名は各ファイルの logins）。仮想データのファイルは人間が管理するので AI は書き換えない。足りないデータがあれば docs/handoff/ に提案として書く。
現行が時刻や期間で分かれる処理（date()、time()、strtotime() と比べる条件）を持っていたら、シナリオは clock.env の日時の 1 点でしか採取できないので、slice.json の time_logic に場所と条件を書いておく（実装のときに手書きのテストで境界を確かめる）。
現行のエラー応答（500、4xx の本文、CSRF）を移行後に変える見込みのシナリオも strict で採取する（変えるのは実装の仕事で、そのとき divergences.json に書いて diverged にする）。
scripts/migrate.sh golden {{slice}} で採取してから finish する（採取と 3 変異 z-golden-mutate が終わり、未検出がなくなってから、照合の失敗として次の仕事に導かれる。finish はこの仕事では自分のスライスの照合の失敗を数えず、PHPUnit と他のスライスを壊していないことだけを見る）。
