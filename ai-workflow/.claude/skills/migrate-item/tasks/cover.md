scripts/migrate.sh check {{slice}} --survivors が保存済みの説明のない未検出ミュータントを 1 件 1 行で出す（再実行はしない。ESCAPED: その行は通るが壊しても応答が golden と同じ。UNCOVERED: どのシナリオもその行を通らない）。
legacy のその行を読み、違いが応答か DB に出る入力のシナリオを slice.json に足して検出させる（境界値、エラー、パラメーターの組み合わせ）。target は変えない（足したシナリオで照合が落ちれば、次の仕事で実装を直す）。
検出できないものだけ scripts/migrate.sh allow {{slice}} <key>|<file>::<method> <reason> <理由> で許可リストに載せる。reason は equivalent（どの入力でも応答と DB が同じ。死んだコードを含む）、unobservable（契約の外で応答と DB に出ない。ログ、外部 API、メール、画面だけの処理）、time（時刻でしか分けられない。slice.json の time_logic に書き、実装で freezeClock の PHPUnit で境界を確かめる）。メソッドの中が全部契約の外なら <file>::<method> でまとめて載せてよい。
入力の検査、境界値、絞り込み、件数のように応答が変わりうるものは載せない。迷ったらシナリオで検出させる。
シナリオを足したら scripts/migrate.sh golden {{slice}} で採取してから finish する（未検出分の再実行はセッション内で回さず z-golden-mutate に任せる）。
