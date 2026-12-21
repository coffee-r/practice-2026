scripts/migrate.sh check {{slice}} --survivors が保存済みの説明のない未検出ミュータントを 1 件 1 行で出す（再実行はしない。ESCAPED: その行は通るが壊しても応答が golden と同じ。UNCOVERED: どのシナリオもその行を通らない）。
z-golden-mutate は変異のあとにスクリプト（scripts/boundary_probe.py）で、生き残りの行の定数のまわりに既存シナリオの数値と日付をずらした入力を試し、殺せた入力を probe_ で始まるシナリオとして足している。行末に「境界は試した」とあるものは、その単純なずらしでは殺せなかった。
まずシナリオを書く。legacy のその行を読み、違いが応答か DB に出る入力のシナリオを slice.json に足して検出させる（パラメーターの組み合わせ、エラー、別の状態の DB、キャッシュの値でしか届かない経路はシナリオの cache、ずらしでは届かない境界）。target は変えない（足したシナリオで照合が落ちれば、次の仕事で実装を直す）。
{{> seeds}}
設定（PUT /api/v1/settings/<名前>、auth true）で分岐を切り替えるシナリオは、後ろのシナリオにも効くので並びの最後に足す。
{{> scenario-format}}
書いても検出できないものだけ scripts/migrate.sh allow {{slice}} <key>|<file>::<method> <reason> --tried=<試したこと> <理由> で許可リストに載せる。--tried は必須で、殺すために足したシナリオの名前と入力か、シナリオでは試せなかったわけを書く（finish は tried のない新しい許可を通さない）。reason は equivalent（どの入力でも応答と DB が同じ。死んだコードを含む）、unobservable（契約の外で応答と DB に出ない。ログ、外部 API、メール、画面だけの処理。応答には出ず DB にだけ出る変更で、契約のどの入口からも読めないものも unobservable として許可し、target の PHPUnit で DB の値を確かめる。このときは理由を「DB にだけ出る: <表と列>」で始める。一覧の limit のデフォルトの件数（request('limit', 1000) など）の変異も POL-005 で unobservable として許可し、理由を「件数の既定:」で始める）、time（時刻でしか分けられない。slice.json の time_logic に書き、実装で freezeClock の PHPUnit で境界を確かめる）。メソッドの中が全部契約の外なら <file>::<method> でまとめて載せてよい。
入力の検査、境界値、絞り込み、件数のように応答が変わりうるものは載せない（limit のデフォルトの件数だけは POL-005 の例外）。迷ったらシナリオで検出させる。
シナリオを足したら scripts/migrate.sh golden {{slice}} で採取してから finish する（未検出分の再実行はセッション内で回さず z-golden-mutate に任せる。流し直すのは生き残りだけ）。
