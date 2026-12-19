# 協働の設計し直し（2026-12-19 の提案と実測）

人間への答えはチャットで短く出した。ここは詳細と根拠。採用が決まるまで、運用はまだ AGENTS.md のまま。

## 実測（S01, S06, S12。Mac 10コア、Docker 10 CPU）

| 項目 | 値 | 意味 |
|---|---|---|
| 採取 1スライス | 約3秒（legacy の初期化 0.7秒 + 呼び出し 2秒） | 遅いのは計算でなく「夜まで待つ」運用 |
| verify --mutation off | 3.4〜4.3秒 | HTTP と migrate:fresh が大半 |
| ゴールデン照合を PHPUnit の中で（試作 `target/tests/Golden/GoldenScenarioTest.php`） | 13スライスで 0.9秒 | 照合をテストの1つにできる |
| PHPUnit 全体（83件） / カバレッジ生成 | 2秒 / 2秒 | 初回のテスト実行は効き目にならない |
| 変異 full、4スレッド | S01 36秒、S06 57秒、S12 35秒 | 1変異体あたり約0.7秒×スレッド。プロセス起動が支配的 |
| 変異 full、8スレッド | S06 52秒→36秒 | スレッドは効くが上限がある |
| 共有カバレッジ + --skip-initial-tests | S06 36秒→34秒 | ほぼ効かない |
| 行の差分だけ変異（コミット 0319579 で見積もり） | S01 162→18、S06 286→4（ファイル単位で22）、S12 156→4（ファイル単位で156） | ファイル単位の1割以下 |
| いまの diff の規則 | 直近5件のチケットはすべてテストを変えており、全件 full に倒れた | diff が実質 full になっている |
| ゴールデンだけで殺せる変異体（full の総数に対して） | S01 101/162、S06 65/286、S12 87/156 | 手書きのテストは上位集合。手書きは残りの4〜7割を殺す分だけでよい |

Infection 0.35 には `--git-diff-lines`（変えた行だけ）と `--id`（指定した変異体だけ再実行）がある。前者はコンテナに .git が見えないので、そのままでは使えない（マウントするか、行番号で自前に絞る）。

## 案

### 案A: いまの形を磨く（tasks/ の箱 + 夜間バッチ）
- 前提: 人間が昼にセッションを起こし、夜に sh がまとめて流す。
- 変えるのは速度だけ: 行の差分の変異、採取を即時に、スレッド8。
- 利点: 変更が小さい。欠点: AI は夜と人間が起こしたときしか動かない。チケットの Markdown が増え続け、人間の読む量は減らない。

### 案B（推奨）: 仕事は状態から導き、人間には判断だけを渡す（24時間ループ）
- 前提: 機械で検出できる仕事（未採取、照合の失敗、MSI 不足、判断が出た差分の反映）はチケットにせず、契約と git から毎回計算する。人間に届くのは判断の待ち行列1本だけ。
- 常駐の sh（`loop.sh`）が空いている worker に次の1件を渡し、`claude -p` を1件1セッションで起こす。1件は15分以内。2分を超える処理はセッションで待たず sh に回す。
- 利点: AI は昼も夜も止まらない。人間は判断の一覧（1件1行）だけを読む。チケットのファイルの衝突がない。欠点: 導出の規則（next.sh）を作り込む必要がある。導出できない自由記述の依頼は別口が要る。

### 案C: スライスごとの PR を人間がレビューする
- 前提: 1スライス1PR、人間が差分を読んで承認する。GitHub のマージキューで取り込む。
- 利点: チームに広げやすく、監査の跡が残る。欠点: 人間の読む量が最大。13スライスなら耐えるが、100を超えると人間がボトルネックになる。

## 判断の種類と手戻りのコスト（案B での扱い）

| 種類 | 例 | 手戻り | 扱い |
|---|---|---|---|
| 方針 | エラーは RFC 9457、空白だけの名前を弾くか | 大（全スライスに効く） | 早めに1回聞いて規則にする。以後は個別に聞かない |
| 出力の差分 | 現行のこの挙動を直すか | 小（strict のまま進めるので、直すときは1件の作業） | 1日1回まとめて聞く。止まらない |
| セキュリティ・致命的なバグ | 500、IDOR | 中 | strict のまま進め、判断の一覧の先頭に出す（docs/standards の申し送り規則） |
| 進められなくなる問い | 仕様が二通りで構造が変わる | 大 | 待ち行列が詰まったときだけ通知で割り込む |
| 内部構造・テスト・スクリプト | | なし | 事後報告もしない（git log にある） |

注意: いまの AGENTS.md は「500 は AI が直してよい（approved）」だが、docs/standards/DEV_GUIDELINE.md の未コミットの変更は「致命的なバグは申し送り、人間の承認後」と書いている。docs/standards が優先なので、AGENTS.md を合わせる必要がある（人間の確認待ち）。

## 推奨案の詳細

### 人間の1日
- 朝 5分: `scripts/today.sh` を見る（15行以内: 判断待ち、異常、進み具合の1行）。判断はスキル `/decide` で対話しながら答える。
- 夕方 5分: 昼にたまった判断に答える。並べ替えたいときだけ `scripts/order.sh "S14 を先に"`。
- 週1 10分: 統合ブランチを main に取り込む（読むのは today.sh の週の要約だけ）。
- 割り込み: AI に回せる仕事がなくなったとき、または環境が壊れたときだけ通知が来る。

### AI のセッションの1サイクル（1件、15分以内）
1. `scripts/next.sh` が次の1件を選んで印を付け（不可分）、5行の指示を出す（スライス、理由、落ちている検査、ファイル）。
2. worker ごとに固定の worktree とスロットを使い回す（毎回作らない）。
3. 実装と確認: `verify --fast`（ゴールデン照合を PHPUnit で + スライスのテスト、約2秒）を回す。
4. 出力を変えるか迷ったら、divergences.json に proposed を書き、strict のまま進める。
5. 区切りの検査: 変えた行だけの変異（数秒〜十数秒）。生き残りの再確認は `--id` で該当の変異体だけ。
6. 1件1コミット。sh が統合ブランチへ取り込み直して `--fast` を流す。衝突したら捨てる（状態から同じ仕事がまた導かれる）。
7. 終了。

### 状態を持つ場所
| 場所 | 書き手 | 中身 |
|---|---|---|
| `contracts/slices/<s>/slice.json` | AI | シナリオ、変異の対象 |
| `contracts/slices/<s>/golden.json` | sh | 現行の応答 |
| `contracts/slices/<s>/divergences.json` | AI（提案）、人間（/decide が記録用のコマンドで decision だけを書く） | 意図的な差分と判断 |
| `contracts/policies.json`（新） | 人間（/decide 経由） | 方針の判断。個別の差分の根拠になる |
| git の履歴 | AI、sh | 終わった仕事。コミットの末尾に `Item: S06/msi` |
| `var/state/`（再生成できる） | sh | status.tsv、待ち行列、変異の結果のキャッシュ（入力のハッシュごと）、生き残りの ID |
| `$GIT_COMMON_DIR/ai-workflow/` | sh | 印、ロック、スロット（一時的） |
| `docs/handoff/`（もとは tasks/inbox/） | AI | 申し送り。導出できない自由記述の問いだけ（まれ） |
| `tasks/orders/`（新） | 人間 | 人間から AI への自由記述の依頼 |
| `refs/heads/proposal/<sha>` | sh（integrate） | 保護ファイルへの AI の変更の提案。/decide で取り込むか捨てる |

### 重い処理の置き場
- 採取: 即時に sh がロックを取って流す（3秒）。legacy が重い現場では、sh が1時間ごとにまとめて流す。
- 変異: 昼は変えた行だけ。夜は入力（mutate のファイル、テスト、slice.json、golden.json）のハッシュが変わったスライスだけ full。週1で全部 full。
- 夜間に full が 85% を割ったら、チケットは作らず状態に「MSI 不足」が出て、next.sh が拾う。

## いまの構造からの移り方
1. 速度（運用を変えずに入れられる）: GoldenScenarioTest を testsuite に入れ、`verify --fast` を足す。変異の diff を行単位にし、テストを変えても full に倒さない。スレッドを8に。生き残りの再実行に `--id`。
2. 導出: `next.sh`（status.tsv から次の1件）を作り、`claim.sh` と tasks/ready・doing を置き換える。夜間の自動起票をやめる。
3. 常駐: `loop.sh` で worker を N 個常駐させる。nightly.sh は「重い検証だけ」に縮める。
4. 人間向け: 日報のコミットをやめ、`today.sh` の出力（var/ に生成）にする。tasks/done と TEMPLATE の長い節を消す。
- 消す: tasks/ready, doing, done、日報のコミット、夜間の自動起票、claim.sh。
- 残す: contracts の形、slot.sh、ロック、capture-golden.sh、verify-slice.sh、decide.sh、docs/standards の優先。

## 大きなコードベースでは
- 変異: 10倍のコードなら full は1時間を超える。行の差分とハッシュのキャッシュがないと回らない。
- 採取: legacy の初期化が重くなる。スナップショットからの復元にし、採取をまとめる。
- 判断: 件数が増える。個別に聞かず方針にする割合を上げる。1日に聞く上限（例: 10件）を決め、AI は優先度順に出す。
- 依存: スライスの間に順序が生まれる。共有のコード（UseCases/Shared）は全体の作業として直列に。
- チーム: 印とロックを git の ref（`refs/claims/<slice>`）に移すと、複数の機械で使える。判断はスライスの持ち主に振り分ける（CODEOWNERS と同じ考え）。取り込みはマージキュー。

## 詰め（2026-12-19、案B の採用後）

### 入口を1本にする: `scripts/migrate.sh`
- 人間が覚えるのは5つ: `start`、`stop`、`status`、`show`、スキル `/decide`。`migrate.sh help` はこの5つだけを出す。
- AI が使う: `next`（1件を取って指示を出す）、`check [--fast]`、`propose`（差分の提案）、`finish`（コミットして印を外す）。
- 内部（ループやスキルが呼ぶ。調べるときだけ手で使う）: `golden <slice>`、`mutate <slice>`、`integrate`、`night`、`decide <ID> <答え>`（判断を記録する。/decide が呼ぶ。人間は打たない）。
- 再開のための引数は作らない。`start` は毎回、状態を読んでやり残しから始める（下の「異常終了」）。
- スキル: `/decide`（人間が対話で判断する）、`/migrate-item`（worker の手順。いまの NIGHTLY.md を置き換える）。
- 既存の scripts/*.sh は migrate.sh の中から呼ぶ部品にし、AGENTS.md には migrate.sh だけを書く。

### 判断は対話のスキルで: `/decide`
- 判断待ち（proposed の差分と自由記述の問い）を重要度の順に1件ずつ出す。最初は3行: 現行の挙動、変えた場合の挙動、推奨。
- 人間はそのまま質問できる。スキルは legacy と target に同じリクエストを投げて結果を見せる、legacy のコードを読む、影響するシナリオを数える、ができる。
- 決まったら、スキルが内部の `migrate.sh decide <ID> <答え>` を呼んで記録する（人間は打たない）。記録の書き手はこのコマンドだけ。ID と答えの形を確かめ、divergences.json か policies.json を書き換えてコミットする。いまの scripts/decide.sh を移したもの。スキルは実装しない（反映は worker の仕事として状態から導かれる）。
- 最後に「同じ種類に広げるか」を聞き、広げるなら `contracts/policies.json` に方針として残す。以後、同じ種類は聞かない。
- 1回5〜10分、1日に聞くのは10件まで。急ぎでないものは翌日に回る。

### ブラウザでの確認と主ツリー
- 主ツリー（スロット0）は人間の見る場所にする。AI はここでは作業しない。人間がここで書くのは保護ファイル（docs/standards、docs/reference など）だけ。
- ループは worker の成果を主ツリーのブランチに取り込み、取り込むたびに主ツリーのコードが最新になる（ff のみ。保護ファイルの書きかけは邪魔しない）。
- 検証は worker のスロットで流し、スロット0の DB は消さない。人間が見ている最中にデータが初期化されない。初期化は `migrate.sh show --reset` のときだけ。
- `migrate.sh show [slice]`: シナリオごとに legacy と target の応答を左右に並べた HTML を作って開く。違うところだけ色が付く。画面のスライスが来たら、同じページから legacy と target の画面へのリンクを出す。

### 依存のあるスライスの並列化
- スライスを2段に分ける。シナリオを書いて採取する段は legacy にしか依存しないので、全スライスを先に並列で進めてよい。実装の段だけが依存の順に並ぶ。
- slice.json に `depends_on` を書く。`next` は依存先が取り込み済みのものだけを渡す。worker は毎回、取り込み先の最新から始める。
- 1件を15分以内にして、すぐ取り込む。依存先を待つ時間は分単位になり、そのあいだ worker はほかの仕事をする。
- 取り込み前のブランチの上に積む（stacked）のはやめる。積んだ下が直されると上が全部やり直しになる。
- 直列にするもの: 共通のコード（UseCases/Shared、ApiQuery、認証）、マイグレーションの既存のテーブルの変更、routes/api.php の構造。`next` はこれらを「全体」の仕事として1つずつ渡す。
- 衝突しやすいファイルを分ける: routes/api.php をスライスごとのファイルにし、まとめて読み込む。
- 並列の幅は依存グラフの幅で決まる。いまの13スライスなら幅は広い。鎖が長い部分（予約→空き時間）は直列のほうが速い。

### 異常終了しても `start` をもう一度流せばよい
いまの問題（実際のコードで確認）:
- 印とロックは mkdir だけで、持ち主も期限もない。途中で落ちると印が残り、そのチケットは二度と選ばれない。ロックは30分待って失敗する。
- usage limit で claude -p が落ちても、夜間実行は次のセッションを起こし続け、全部が異常になる。
- 途中のブランチ（WIP）は残るが、拾う仕組みがない。

新しい形:
- ループは状態を持たない。毎回、契約と git を読んで次を決める。落ちたら `migrate.sh start` をもう一度流すだけ。
- どの段も2回流して同じ結果になる: 採取はハッシュ、検証は入力のハッシュのキャッシュ、取り込みはコミットの末尾の `Item:` で済んだかを見る。
- 印は期限付き（持ち主の pid、ホスト、期限）。期限切れか持ち主のプロセスがなければ取り直せる。ロックも同じ。
- usage limit を見つけたら、全 worker を止めて待つ（解除の時刻が分かればそこまで、分からなければ15分から倍々に）。新しいセッションは起こさない。
- 落ちた worker の作業ツリーに変更があれば WIP としてブランチに残し、同じ仕事の次のセッションに「前回の続き」として渡す。1日を超えた WIP は捨てる（15分の仕事なので、やり直したほうが安い）。

### 共通コードの変異
実測: S01 の変異体 162 のうち 120 は ApiQuery と認証ミドルウェア、S06 の 286 のうち 264 は UserAccountService（S06〜S09 が使う）。変異の時間の大半は共通コード。
- 避けられる。共通のファイルはスライスに入れず、`_shared` という持ち主に1回だけ入れる。スライスの変異は自分のファイルだけ。
- 共通のファイルを変異させるのは、そのファイルが変わったとき（変えた行だけ）と、週1の全体だけ。
- 毎回流しても精度は上がらない。テスト DB をスレッドごとに分けてから、結果は毎回同じになった。元のコードが変わらずテストが増えただけなら、殺せる数は減らないので、前回の値は下限として使える。殺せる数が減るのはテストを消したり弱めたりしたときだけで、それは週1の全体で拾う。
- 共通コードの変異体は全部のテストで殺す（いまもテストを絞っていない）。1つのスライスのテストだけだと、UserAccountService のように実際より低く出る。

## 詰め2（判断のあとの修正、UI、読み込みの量）

### /decide のあとの修正
- 修正は worker が自分の作業ツリーでする。/decide のセッションも主ツリーも直さない。
- 流れ: `migrate.sh decide` で記録 → 状態に「決定済み・未反映」が出る → `next` が最優先で worker に渡す → 実装して検証 → 取り込み → 主ツリーに反映。ループが動いていれば15〜30分。
- 次に /decide を開くと、最初に「前回の判断 N 件を反映済み。`show` で確認」と出る。結果が違えば、その場で判断をやり直す（もう一度同じ流れ）。人間が直接コードを直す道は作らない。
- 「すぐ見たい」ときは /decide で「今すぐ」と答える。待ち行列の先頭に入るだけで、流れは変わらない。
- /decide で直さない理由: 書き手を1つに保つ（衝突しない）、主ツリーを見る専用に保つ、判断の会話の文脈を実装で膨らませない。

### UI（移行元は Bootstrap、移行先は React + shadcn）
docs/standards の規則: 画面はゴールデン不要、やりとりする情報の項目は変えない、見た目は変えてよい、input name は変えてよい。だから比べるのは見た目でなく情報と操作。
- 画面の契約（API のゴールデンにあたる）: 画面と状態（一覧、空、入力エラーなど）ごとに、表示する項目、入力（ラベル、種類、必須、選択肢）、操作とそれが送るリクエストの項目、エラーの文言。legacy を Playwright で操作して DOM と送ったリクエストを sh が採取する。AI は legacy の項目と target の項目の対応表を書く。
- 機械の検査（人間の前に全部通す）: target の E2E が契約の項目をすべて表示し、同じ項目のリクエストを送ること（バックエンドの API はゴールデンで一致済みなので、UI は「正しいリクエストを送るか」だけ見ればよい）。axe でアクセシビリティの違反がないこと。target 自身の前回承認したスクリーンショットとの差（legacy とは比べない。後の変更で意図せず崩れたのを拾う）。
- E2E は薄く: 画面ごとに正常の流れ1本と入力エラー1本、それに契約の項目の有無。昼は変えた画面だけ、夜は入力のハッシュが変わった画面だけ（変異と同じキャッシュ）。部品の細かい挙動は Vitest と Testing Library で速く回す。
- どこまで寄せるかは方針の判断で、手戻りが最も大きい。最初に2画面（一覧と入力フォーム）を試作し、legacy と並べて /decide で方針を決める。例: 画面の分け方と遷移は同じにするか、項目の並び順、文言、一覧の部品（shadcn の DataTable に揃えるか）、キーボードでの入力の流れ。決めた方針は policies.json に入れ、以後の画面は個別に聞かない。
- 最後の判断: 画面ごとの受け入れを人間がまとめてする。`show` に、画面と状態ごとの legacy と target のスクリーンショットを並べ、主ツリーの target へのリンクを付ける。答えは /decide で「OK」か、気になる点を文章で。文章は AI が作業に変え、方針にできるものは方針にする。
- 契約からずれる差（項目を減らす、まとめる）は API と同じく divergences に記録して判断に回す。

### コードグラフと読み込みの量（トランスクリプトで実測）
対象: このプロジェクトの直近16セッション（夜間の worker 9、昼 7）。13スライスを最初に作ったときのセッションは残っておらず、legacy を読む量は測れなかった。

| 項目 | 値 |
|---|---|
| worker の開始時の文脈 | 約36k トークン（システム、ツール、AGENTS.md） |
| worker の終了時の文脈 | 55k〜190k トークン |
| 1セッションの往復 | 29〜262回（中央値 約50回） |
| 処理したトークンのうち、開始時の文脈を毎回送り直す分 | 30〜66% |
| セッション内での同じファイルの読み直し | 0〜1回（ほぼない） |
| セッションをまたいだ読み直し | 多い。target の Feature テストは15回、Controller は17回読まれた（毎回新しいセッションなので） |
| 1回で大きい読み込み | infection.log（1回で最大6万字 ≒ 2万トークン）、Feature テストのファイル全体、UserAccountService（423行） |

分かったこと:
- 費用は「読み込みの量」より「往復の回数 × 文脈の大きさ」で決まる。最初に読んだものは、その後の往復のたびに送り直される。
- だから効くのは順に: 往復を減らす（検査を速く、出力を短く）、大きな読み込みを避ける（infection.log を読ませず、`check` が生き残りを1件1行で出す）、大きなファイルを分ける（変異の時間にも効く）。
- コードグラフは、いまの規模では元が取れない。ただし大きな現場では効く。作るなら軽くする: sh が夜に PHP のシンボルの索引（クラス、メソッド、呼び出し、legacy の API → モデル → テーブル、target の経路 → Controller → UseCase）を var/index/ に作り、AI は `migrate.sh where <名前>` で「ファイル:行の範囲」だけを受け取る。グラフ DB は要らない。
- `next` が渡す5行の指示に、関係するファイルと行の範囲（slice.json、legacy-map.json、索引から）を入れる。セッションをまたいだ読み直しの多くはこれで減る。
- 実態は測り続ける: `migrate.sh usage` で、1件ごとのトークン、往復、大きな読み込みの上位を集計する（今回の集計スクリプトを入れる）。1週間分たまったら、索引を作るかを数字で決める。

## 定時の実行（予約）: 保留
- 人間の判断（2026-12-19）: 予約の仕組みはいまは作らない。要るときに crontab で `migrate.sh start` を流せばよい。
- だから `start` は crontab から何度流されても壊れないこと（すでに動いていれば何もしない、続きから始める）だけを守る。
- 着手の印（仕事の取り合いの防止）は別の話で、`migrate.sh next` が付ける。

## 採取と変異を速くする（2026-12-19 の結論）
1回の実行を速くする余地は小さい。流す量を減らす。

1回の速さ（実測、S01・S06・S12）:
- PHPUnit 1回の起動とテスト1件: 約0.28秒。opcache を CLI で有効にすると約0.24秒（15%）。
- スレッド 4→8: 52秒→36秒（30%）。
- タイムアウトした変異体: 0件。待ちで遅くなってはいない。
- 静的解析で殺す（Infection の --static-analysis-tool）: phpstan が入っていない。入れるのはパッケージの追加で、docs/standards の選定基準に関わるので人間の判断。
- テスト DB の調整（fsync を切る等）: テストはロールバックで終わりコミットしないので、効き目は小さいと見込む（未測定）。

流す量を減らす（効き目が大きい）:
- 変えた行だけ変異: 変異体がファイル単位の1割以下。
- 共通コードは1か所にまとめ、変わったときだけ変異: S01 の 74%、S06 の 92% が共通コード。
- 入力のハッシュが同じなら流さない（変異も採取も）。legacy は変わらないので、ゴールデンはシナリオが同じなら永久に使える。
- 採取は夜まで待たない（1スライス3秒）。DB のスキーマを分けて legacy を並列にするのは、legacy の初期化が重い現場で効く。そのときは初期化を再インストールでなくスナップショットの復元にする。

## テスト DB の WAL（redo ログ）を切る: 効かない（実測）
fsync、synchronous_commit、full_page_writes をすべて off にして比べた（測ったあと元に戻した）。

| 項目 | 同期あり | 同期なし |
|---|---|---|
| PHPUnit 全体（83件） | 2.2秒 | 2.2秒 |
| target の初期化（migrate:fresh --seed） | 0.88秒 | 0.88秒 |
| verify S06 --mutation off | 3.6秒 | 3.7秒 |
| テスト DB の作り直し | 1.2秒 | 1.3秒 |

- 効かない理由: テストは1件ごとにトランザクションで包んでロールバックするので、コミットがなく、WAL を書き終わるのを待つ場面がない。データも小さい。
- 精度: 結果の正しさには影響しない（落ちたときに DB が壊れうるだけで、壊れたらテンプレートから作り直せばよい）。ただ速くならないので、切らない。
- Oracle: redo は完全には切れない（NOLOGGING は一部の操作だけ）。テストをロールバックで包む限り同じ理由で効き目は小さい。Oracle で遅いのは DDL（docs/design/ORACLE.md）。

## ガイドラインが変わったとき（2026-12-19）

人間が DEV_GUIDELINE（か policies.json の方針）を変えたあと、すでに移したスライスをどうするか。

| 案 | やり方 | 費用 | 漏れ | 向き |
|---|---|---|---|---|
| A 全部作り直す | 全スライスを scenario から流し直す | 最大（16スライス × 実装と変異。数時間〜1日、トークンも最大） | ない | 規則が根本から変わったとき（言語やフレームワークの乗り換え） |
| B 影響を洗い出して該当だけ直す（採用） | 1セッションで差分を読み、スライスごとに影響あり／なしを決める。ありのものだけ worker が直す | 洗い出しは1件（grep で済む規則なら数分）。直すのは該当の数だけ | AI の読み違い（規則があいまいだと起きる） | ふつうの規則の追加や変更 |
| C これから作るものだけ従う | 何もしない | 0 | 既存は規則に沿わないまま残る。移し終えたスライスは二度と触らないので、自然には直らない | 見た目や命名など、混ざっても困らない規則 |
| D 規則を検査にする | grep、静的解析、アーキテクチャのテストを verify に足す | 検査を書く1回 | 検査にできる規則なら漏れも再発もない | 禁止の関数、層の依存、hidden の付け忘れなど |

- 採用は B。検査にできる規則は、B の洗い出しで使った grep をそのまま D の検査として verify に足すのが次の一歩（まだ作っていない）。
- 作り直し（A）をしない理由: 過去の判断の反映（divergences）と変異で足したテストを捨てることになり、ゴールデンの一致からやり直しになる。規則の差分に関係ないところまで壊す危険のほうが大きい。

仕組み（scripts/rules.py）:
- 規則の版: DEV_GUIDELINE と policies.json の方針（POL-*。保護ファイルの一覧は入れない）のハッシュ12桁。版のコミットは git の履歴から探す（`migrate.sh rules base <版>`）。
- スライスの slice.json に `rules_version`（確かめた版）を持つ。導入時に全スライスへいまの版を付けた。新しいスライスは初めての finish で付く。
- 版が違うスライスがあると、next が `_shared/rules-<版>` を導く（影響の洗い出し。opus/high から）。AI は差分を読み、影響なしは rules_version を上げ、影響ありは `rules_impact`（version、rule、todo、where）を書く。コードは直さない。
- `rules_impact` のあるスライスは `<slice>/rules-<版>` として、判断の反映のすぐあとに導かれる。直したら rules_version を上げて rules_impact を消す。出力が変わるなら divergences.json に proposed と `rule` を書き、/decide は同じ規則のものをまとめて1回で聞く（規則は人間が決めたが、出力の変化は個別に見えるようにする）。
- 洗い出しの途中でまた規則が変わったら、確かめた版ごとに差分の起点を分けて渡す。前の版の rules_impact が残るスライスは書き直させる。
- 2つの印は変異のキャッシュの鍵（ea.input_hash）に入れない。S14、S15、S16 の slice.json は write_json の書式でないので、鍵が一度だけ変わる。
- AGENTS.md は版に入れていない（AI の進め方の規則で、出力の規則ではない）。docs/reference も入れていない（前提の資料。変わったら人間が判断する）。

試したこと（別の clone。DEV_GUIDELINE に「日時は Carbon で扱い、DateTime、date()、strtotime() は使わない」を足した）:
- status に「規則の変更: 洗い出しがまだ 16件」、next に `_shared/rules-e65d0142` と差分の起点（1d74af9）が出た。
- 洗い出し（私が AI の役で）: `grep -nE '\bDateTime(Immutable)?\b|\bdate\(|\bstrtotime\('` を各スライスの mutate に流して0.1秒。影響あり6（S04 2か所、S10 3、S11 5、S12 7、S13 23、S15 3）、なし10（_shared も0）。S10 の `book_datetime => date(...)` は固定した時計を通らない（clock.env の規則にも反する）ので、検査が本物の問題を見つけた。
- 影響ありの6件が `<slice>/rules-e65d0142` として、DIV-S06-03 の反映の次に並んだ。S04 を直して印を上げると一覧から消えた（検証と finish は docker が要るので流していない）。
- もう一度規則を変えると、S04 を含む直したスライスは新しい差分だけ、残っていた5件は2つ分の差分を、と起点を分けて渡した。

## 進み具合
- 2026-12-19: `scripts/migrate.sh` の骨組み。動く: help、status、check（--fast / 既定 / --full）、golden、mutate、verify-all、decide（差分の判断と方針。tasks/inbox のチケットはこれまでの decide.sh に渡す）、night（nightly.sh）、slot、bootstrap、prepare-test-db、scan-legacy。未実装（終了コード3）: start、stop、show、next、propose、finish、integrate、usage。
- status は状態を保存せず、契約と var/reports から毎回導く。判断待ちは divergences.json の proposed と tasks/inbox の問い。未反映は rejected と、approved なのに diverged のシナリオがないもの。
- 2026-12-19: next（判断の反映 → 検証の失敗 → MSI 不足の順に導く。印は期限2時間）、finish（検証が通ればコミット、`Item:` を末尾に）、pending、replay、スキル /decide と /migrate-item。判断の反映済みは divergences.json の `reflected_at` で見る。
- 体験用の案件: DIV-S06-03（同じメールの POST で legacy は既存の顧客を上書き、target は 400）を判断待ちに。S02 の `q=%25`（legacy は文字どおり、target はワイルドカード）を strict のシナリオに足して、AI の仕事にした。
- 見つけて残した案件: 300文字の名前（legacy は256文字に切り詰めて201、target は500）。顧客の `q=_` も `%` と同じ原因。

## claude -p のモデルとエフォート
- いままで: nightly.sh は指定せず、利用者の既定を使っていた。
- 決め方: 仕事の種類は sh（next）が知っているので、推論なしで決めて渡す。`next` の `実行:` の行に出し、ループがそのまま使う。表は scripts/migrate.py の `LADDER` と `START_RUNG`。
- 段: sonnet/medium → opus/high → fable/xhigh。最初の段は種類で決める。
  - 下から: 判断の反映（採用）、MSI 不足。手順が決まっていて機械的。
  - 中から: 判断の反映（却下）、検証の失敗、シナリオを書く。legacy を読んで原因を考える。シナリオは後の全部の質を決めるので下げない。
  - 上から: 共通コードの作業。影響が広い。
- 格上げ: 通らないたびに1段上げる（試行の回数は `$GIT_COMMON_DIR/ai-workflow/attempts/`。worker の作業ツリーをまたいで共有する。finish が通ると消える）。上の段まで通らなければ next は渡さず、status に「人間の番」として出る。セッションの中の「3回直して通らなければ打ち切る」はその内側の規則。
- 守り: `--max-budget-usd` で1試行の上限（sonnet 3、opus 10、fable 20 ドル）。超えたら失敗として次の段へ。`--fallback-model` は1段下のモデル（混んでいるとき）。
- 人間が自分のセッションで /migrate-item を流すときは、そのセッションのモデルで動く（`実行:` の行は使わない）。
- 見直し: `migrate.sh usage`（未実装）で、種類 × モデルごとの通過率とトークンを集計し、週1で表を直す。下の段で通る率が高い種類は下げ、上げてばかりの種類は最初の段を上げる。
- 2026-12-19 段1（速さ）の途中:
  - できた: contracts を target-app に読み取り専用でマウント（/var/www/contracts）。GoldenScenarioTest を testsuite Golden に入れた。HTTP の照合と全13スライスで結果が一致（件数、未採取、提案中、失敗のシナリオ名）したので、check の照合を PHPUnit に置き換えた（`--http` で旧方式）。`check --fast` は約0.8秒で、スロットの DB を初期化しない。
  - 変異: diff は「前回の生き残りを --id で流し直す」+「変えた行だけ（--git-diff-lines。コンテナの git を差し替えて、ホストで作った diff を返す）」。テストを変えても全部には倒れない。S01 で、1行の変更は変異体3件（full は162件）、流し直しは約6秒。生き残りは var/reports/<slice>/mutants.json に持ち、check が1件1行で出す。
  - 変異の初回のテスト実行に入れる Golden はそのスライスだけ（ほかのスライスの照合の失敗、例えば S02 の q=%25 で全スライスの変異が止まるため）。
  - スレッド8（verify_slice.py と prepare-test-db.sh）。
  - 確かめていないこと: 流し直しで殺せた変異体を数えること（S01 の生き残り7件は等価で、テストでは殺せなかった。殺される ID を一覧に混ぜて確かめる途中で止めた）。
  - 残り: 段1の確認とコミットのあと、段2（_shared、キャッシュ、finish で全スライスの Golden）、段3（start/stop/integrate）、段4。
- 2026-12-19 段1の確認（クラウドの検証環境。legacy は無いので採取はせず、target だけをスロット9で流した）:
  - S01 の full は 162件、生き残り7件で、手元の Mac と同じ ID が出た。
  - 殺される変異体3件（ServiceCategoryController、LegacyApiAuthMiddleware、ServiceCategory の PublicVisibility）を mutants.json の survivors に混ぜて `check S01-service-categories` を流した: 「生き残り 10 件を流し直して 3 件を殺した」と出て、survivors は元の7件に戻り、MSI は 95.68% のまま。流し直しで殺せた変異体は数えられ、一覧から外れる。約9秒。
  - 段1はこれで終わり。
- 2026-12-19 段2（共通コード、キャッシュ、finish の全 Golden）:
  - `contracts/slices/_shared/slice.json` を共通のコードの持ち主にした（ApiQuery、LegacyApiAuthMiddleware、UserAccountService）。S01 と S06 の mutate から外した。名前が `_` で始まるものはスライスでなく、all_slices()、lib.sh の slices()、GoldenScenarioTest は飛ばす。
  - `check _shared`: 全テストと全スライスのゴールデン照合で殺す。照合が落ちているスライス（いまは S02 の q=%25）は初回のテスト実行が止まるので殺すのに使わず、表示だけする。`_shared` の失敗にはしない。
  - 実測（4コアのクラウド、スレッド8）: S01 の full は 162件→42件（MSI 92.86%）で約10秒、S06 は 286件→22件（100%）で約8秒。_shared の full は 384件、MSI 94.27%（生き残り22件、ほぼ UserAccountService のキャストと ?->）で約60秒。
  - キャッシュ: 入力（mutate、テスト、slice.json、golden.json、divergences.json、GoldenScenarioTest、infection.json5、phpunit.xml。_shared は全スライスの契約と全テスト）のハッシュ。full の結果は `$GIT_COMMON_DIR/ai-workflow/cache/mutation/<slice>/<hash>.json` に置き、worker の作業ツリーをまたいで使い回す。diff は前回と入力が同じなら流さない。S01 の2回目の full は約1秒。`--no-cache` で流し直す。mutate が変わったら前回の数は捨てる。
  - finish: 1) 自分のスライス 2) 共通のコードを変えていれば `_shared` の diff 3) 全スライスのゴールデン照合（約1秒）。3 は HEAD のときから落ちていたもの（S02 の q=%25）を数えない。HEAD で落ちていた一覧は `$GIT_COMMON_DIR/ai-workflow/golden-baseline/<sha>.json` に置き、なければ変更を一時的に stash して数える。コミットしたら新しい HEAD の一覧を書く。`finish --peek` は検証だけ。
  - 確かめたこと: ApiQuery に1行足すと finish が `_shared` の diff を流して止まった（足した行の変異体3件のうち2件が等価で生き残る）。ServiceController の 201 を 200 にすると、S01 の finish が S02 の3シナリオを「新しく壊した」として止まった。どちらも戻した。
  - 未確認: 全スライスの full（verify-all）はセッションで待たないので流していない。
- 2026-12-19 段3（ループ）:
  - `scripts/migrate.sh start [--workers N]`、`stop`、`integrate`。中身は `scripts/loop.py`（Mac に flock と setsid がないので Python。fcntl.flock とプロセスグループ）。
  - start は何度流してもよい: `$GIT_COMMON_DIR/ai-workflow/loop.lock` を取れたプロセスだけが動き、ほかは黙って終わる。crontab から15分ごとに流す想定。
  - worker i は `var/worktrees/w<i>`（ブランチ `loop/w<i>`）とスロット i（1..8）を使い回す。1件ごとに主ツリーのブランチの先頭へ戻し、主ツリーで `next` を流して1件取り（検証の結果 var/reports は主ツリーにあるため）、「実行:」の行のモデルとエフォートで `claude -p` を起こす。プロンプトは /migrate-item と ITEM と next の指示（next は流させない）。
  - 終わったら取り込む: loop/w* のうち主ツリーにないコミット（パッチで比べる）を cherry-pick。衝突したら捨てて、その sha を覚えておく（同じものを毎回試さない）。主ツリーに未コミットの変更があれば取り込まない。取り込んだ worker の var/reports を主ツリーへ写す。
  - 落ちた作業: 未コミットの変更は `wip/<仕事>` にコミットして残し（loop/w* には残さないので取り込まれない）、同じ仕事を次に取ったセッションに未コミットのまま渡し、プロンプトに「前回の続き」と書く。1日を超えた WIP と、先頭と衝突する WIP は捨てる。セッションが tasks/inbox に書いた問いは、仕事が終わっていなくてもコミットして取り込む。
  - usage limit: セッションの出力の末尾に usage limit などがあれば、`loop/pause.json` に解除の時刻（`|epoch` か「resets 3pm」、読めなければ15分から倍々で上限4時間）を書き、全 worker のセッションをプロセスグループごと止めて待つ。止めたセッションの試行は数えない（attempts を1つ戻す）。制限なしで1件終わると倍々を戻す。
  - 1件の上限は `EA_ITEM_TIMEOUT`（既定30分）。超えたら止めて WIP にする。印には持ち主（ループの pid）を書き、ループが落ちたら期限を待たずに取り直せる。
  - stop: ループに SIGTERM → セッションを止め、WIP を残し、印を外す。ループが落ちていたら（kill -9 など）、stop が残ったセッションを止めて同じ後片付けをする。status にループと worker と一時停止が出る。
  - 消した: tasks/ready・doing・done、claim.sh と lib.sh の claim、夜間の自動起票（tasks.py followups）と日報（tasks.py report、inbox の日報）、docs/ai/NIGHTLY.md（/migrate-item が置き換え）。nightly-settings.example.json は loop-settings.example.json に（mv を外し、git rm を足した）。
  - 残した: tasks/inbox/ は AI の問いだけに使う。`- 仕事: <ITEM>` を書くと、答えが出るまでループはその仕事を取らない。答える（/decide か decide.sh。問いは inbox に残したまま答えを書く）と `answer-` の仕事として導かれ、反映した AI が `git rm` で消し、finish がいっしょにコミットする。
  - nightly.sh: 採取（変われば取り込みと同じロックの下で `loop.py commit`）と、スロット9（`NIGHTLY_SLOT`）での verify-all --mutation full だけ。スロット0の DB は初期化しない。
  - 確かめたこと（別の clone で、偽の claude。本物の印と試行は触っていない）: start の同時2回と3回目は1つだけ動く。commit したセッションは取り込まれる。crash は WIP になり、次のセッションに「前回の続き」で渡り、WIP のコミットは取り込まれない。usage limit で別の worker のセッションも止まり、試行が戻り、印が外れ、解除の時刻に再開する。時間切れで止まる。同じファイルを2つの worker が変えると2つ目は捨てられ、2回目からは試さない。主ツリーが汚れていると取り込まない。stop（動作中、kill -9 で落ちたあと）で WIP と印が片付く。問いはコミットされて取り込まれ、その仕事は取られなくなる。
  - 未確認: 本物の claude -p での1周（権限の設定と、usage limit の実際の文言）。Mac での動作（Python 3 と git があれば動くはず）。

- 2026-12-19 段4（show と usage）:
  - `scripts/migrate.sh show [<slice>...] [--diff] [--no-open]`: legacy（ゴールデン）と target（PHPUnit の中でシナリオを再生した応答。GoldenScenarioTest に `EA_GOLDEN_ACTUALS=1` を足した）を並べた `var/show/index.html` を作って開く。スロットの DB は初期化しない。シナリオごとに「同じ／意図的に変える（ID と判断、現行と案）／違う／未採取」の印。全13スライス133シナリオで約2秒（同じ 94、違う 39）。
  - `scripts/migrate.sh usage [--days N] [--sessions]`: `~/.claude/projects/`（`CLAUDE_CONFIG_DIR`）のうち、このリポジトリと worker の作業ツリーのトランスクリプトを読み、プロンプトに `ITEM:` があるセッションを、種類 × モデルごとに件数、通過（セッションのあいだに `Item: <仕事>` のコミットができたか）、トークン（入力、キャッシュ読み、キャッシュ書き、出力）、Read の回数、よく読まれたファイルで集計する。ループの問いのコミットには `Item:` を付けない（通過と数えないため）。
  - 確かめたこと: show は全スライスと `S02 S06 --diff` で作れた（S02 の q=%25 は「違う」に出る）。usage は偽のトランスクリプト（別の clone）で、種類とモデルの分け方、通過の判定、よそのプロジェクトと ITEM のないセッションを数えないことを見た。
  - 未確認: 本物のトランスクリプトでの usage（この環境にはループのセッションがない）。トランスクリプトの形が変わると数えられない。

- 2026-12-19 docs の分け方と保護ファイル（人間の判断: 書き手で分けず、変えるのに人間の承認が要るかで分ける）:
  - docs/ を中身で分けた: `docs/standards/`（基準、DEV_GUIDELINE）、`docs/design/`（WORKFLOW、REDESIGN、ORACLE）、`docs/reference/`（人間が渡す参照資料。README だけ）。機械が読むデータは docs/ の外: 権限の例は `scripts/loop-settings.example.json`、DB の dump は `inputs/dumps/`（git に入れない、個人情報はマスクしてから。legacy-db に `/dumps:ro` でマウント、自動では読まない）。
  - 保護ファイルは `contracts/policies.json` の `protected`（docs/standards、docs/reference、AGENTS.md、policies.json、clock.env、.claude/settings.json、loop-settings.example.json）。基準、人間の渡した前提、AI の権限、全スライスに効く設定。
  - integrate（`scripts/proposals.py`）: worker のコミットが保護ファイルを変えていたら、plumbing で2つに分ける。保護ファイルだけの提案（親は元の親）を `refs/heads/proposal/<sha7>` に置き、残り（保護ファイルを元の親に戻した木）を cherry-pick する。主ツリーの保護ファイルは触らないので、人間の書きかけがあっても取り込める（未コミットの判定から保護ファイルを外した）。分けたコミットは git cherry に残り続けるので、処理済みの sha を `$GIT_COMMON_DIR/ai-workflow/loop/proposals.json` に持ち、取り込みと sync_reports の判定で済んだものと数える。
  - 判断: status と pending の判断待ちに `PROP-<sha7>`（ファイル、保護の理由、AI の理由＝コミットの本文、差分の先頭40行）。`migrate.sh decide PROP-<sha7> a` は主ツリーで cherry-pick してコミット（取り込みと同じロック。主ツリーのそのファイルに書きかけがあれば止める。衝突したら元に戻して「却下して作り直させる」と出す）、`b` は ref を消し、patch-id を覚えて同じ変更をもう提案にしない。
  - やめた: 「docs/human は編集しない、変えたいときは inbox に起票」と、settings の `Edit(/docs/human/**)` の拒否。AI は保護ファイルを直し、その変更だけを別にコミットする（finish は契約、target、tasks/inbox しかコミットしないので、自分でコミットしないと WIP に残る）。
  - 通らない道: 主ツリーで直接コミットしたもの（人間、/decide の記録、人間が手元で流したセッション）はこの仕組みを通らない。止めるのは worker の取り込みだけ。
  - 確かめたこと（別の clone、偽の worker のコミット）: 保護ファイルだけのコミットは提案だけになる。混ぜたコミットは保護ファイルを除いて取り込まれ、提案が残る。2回目の integrate は何もしない。主ツリーの DEV_GUIDELINE に書きかけがあっても取り込みは進み、書きかけは残る（そのファイルの提案の a は止まる）。a で取り込まれ、b で消え、却下と同じ変更は捨てられる。新しいファイル（docs/reference/x.md）の提案を a で取り込める。残りが衝突すると捨てて提案は残し、主ツリーは元のまま。提案が主ツリーと衝突すると a は止まり、主ツリーは元のまま。decide --policy の番号は protected を数えない（POL-003）。
  - 未確認: 本物のループ（docker と claude -p）での1周。dump のマウントは compose の形だけ見た（コンテナは作っていない）。

- 2026-12-19 docs を1階層に、申し送りを docs へ（人間の希望: よく見るものは1階層、申し送りは tasks でなく docs 側）:
  - docs/ の直下に、よく開く `DEV_GUIDELINE.md`（基準。保護ファイル）と `WORKFLOW.md`（全体の流れ）を出した。docs/standards/ は DEV_GUIDELINE だけだったので消した。`docs/design/` にはたまに読む検討と記録（REDESIGN、ORACLE）、`docs/reference/` には人間が渡す参照資料を残した。
  - 保護の一覧は `docs/standards/` を `docs/DEV_GUIDELINE.md` に置き換えた。docs/ の直下は保護と非保護が混ざるので、基準の資料を増やすときは policies.json の protected に1つずつ足す。
  - 申し送り（AI から人間への問い）は `tasks/inbox/` から `docs/handoff/` へ。形は `docs/handoff/TEMPLATE.md`。問いとして数えるのは `YYYY-MM-DD-` で始まるファイルだけ（`ea.handoff_files()`）。tasks/ は空になったので消した。tasks.py は handoff.py に。docs/handoff/ は保護ファイルではない。
  - 確かめたこと（別の clone）: status と inbox.sh に申し送りが出る（TEMPLATE は出ない）。1件置くと判断待ちに出て、decide.sh で答えると `answer-` の仕事として導かれる（todo の git rm の先も docs/handoff）。worker が DEV_GUIDELINE と申し送りを同じコミットで変えると、integrate は DEV_GUIDELINE だけを PROP として止め、申し送りは取り込む。ループの問いのコミットは docs/handoff の新しいファイルを拾う。
  - 未確認: finish のコミット（docker の検証が要る。パスの一覧を docs/handoff に変えただけ）。

- 2026-12-19 現行の地図（legacy map）を関数と行の範囲の単位に（人間の問い: 関数レベルではないのか、何行目から何行目までが要るか）:
  - それまで: `scan-legacy` はコントローラーごとに読み込むモデル、ライブラリ、ヘルパーを正規表現で拾い、被参照数を数えるだけ（ファイル単位）。関数も行もなく、next も読んでいなかった。
  - いま: `scripts/legacy_index.php`（nikic/php-parser v5。target の composer.lock にあるので target/vendor を借りる）が controllers、models、libraries、helpers、core、hooks の 773 関数を、ファイル、開始行（docblock から）、終了行、呼び出しにする。`scripts/scan_legacy.py` が呼び出しを関数に解決する: `$this->x_model->m()`、`$this->m()` と親クラス、`parent::`、ヘルパー関数、`load->model/library`（コンストラクターが動く）、`load->view`、config/hooks.php のフック、CSRF の検査（EA_Security）、`show_error` のエラーページ。クエリビルダーの続けて呼ぶ形は db として数える。地図は主ツリーの `var/inventory/legacy-map.json` に1つ（legacy は変わらないので一度作れば使い回す。worker の作業ツリーと共有）。ホストに PHP 8.1 以上がなければ target-app のコンテナで作る。
  - `scripts/migrate.sh where <slice>|<名前>`: スライスなら入口のアクションからたどれる関数を、ファイルごとの行の範囲で出す。名前なら場所、呼ぶもの、呼ばれるもの。
  - 入口: slice.json の `legacy_entries`（例 `["Booking::get_available_hours"]`）。なければ legacy_files のコントローラーのうち endpoints の2つ目の部分と同じ名前の public メソッド、合わなければ public メソッド全部（/api/v1 は CRUD 全部）。
  - next の指示の「現行」の行: ファイルごとに「開始-終了 関数名」の1行。5スライス以上が通る関数と core/、hooks/ は「共通」として1行にまとめる（target の共通コードにあるはず）。/migrate-item は範囲だけを Read の offset と limit で読む。
  - 読む量（共通を除く。範囲／ファイル全体）: S01 450/579、S06 716/848、S09 1266/1964、S12 4807/11448、S13 1248/4939、S14 205/830、S15 1861/9286、S16 676/1557。API の CRUD はアクションを全部使うので少ししか減らない。効くのは大きなコントローラーやライブラリの一部だけを使うスライス（S12、S13、S15）。
  - 確かめたこと: S15 の範囲だけを読ませた別のセッションが、7シナリオ（存在しない provider と service、時刻付きの日付、manage_mode の型、appointment_id の型、過去の日付、予約停止の 403）の legacy の応答を予想し、7件とも golden と一致した。範囲の外を見たのは2件（初期データの attendants_number、定数 ANY_PROVIDER）。過去の S14〜S16 の移植の divergences が引く関数（method、abort、cannot、Providers_model::find）はすべて範囲に入っていた。
  - たどれないもの（正直に）: CodeIgniter 本体（system/。クエリビルダーの意味、入力の扱い）、config/ の設定（csrf_exclude_uris、rate_limiting、言語の一覧。S14 の言語の判定はここ）、定数、言語ファイル、初期データ（Installation と Instance::seed。where で探せる）、ビューの中の PHP、JS、ルーティング（入口は推定）。受け手が変数の呼び出しは、アプリに1つしかない名前なら推定で辿り（Api の `$this->model->db_field()`）、ほかは「たどれなかった呼び出し」に出す（いまは S12 の Google カレンダーの1件だけ。DateTime::add のように組み込みと同じ名前は数えない）。読み込んだライブラリのコンストラクターは実際に動くので入れている（S15 は Google_sync などの生成も範囲に出る）。
  - 未確認: target-app のコンテナで作る道（この環境に docker がない）。本物の worker のセッションで読む量が減るか（`migrate.sh usage` で前後を比べる）。この環境の legacy は Easy!Appointments の 1.6.1 のタグを GitHub から取ったもので、手元の legacy/ と違えば行番号がずれる（地図を作り直せばよい）。

- 2026-12-19 申し送りの理由と、規則が変わったときの運用（人間の依頼: 申し送りに自律で決められなかった理由を書かせてガイドラインの更新を促す、ガイドラインが変わったときの運用を試す）:
  - 申し送りに `- 決められなかった理由:`（規則がない / あいまい / 矛盾 / 権限の外 / 確かめられない と、見た規則）と `- ガイドラインに足す案:`（次から AI が決められる1文）。`handoff.py lint` で見て、finish は欠けていれば止める（ループの問いのコミットは届けるのを優先してログだけ）。status、pending、inbox に理由と案が出る。答えに「ガイドラインに足す」を添えると、answer- の仕事が案を DEV_GUIDELINE か policies.json への提案（PROP）にする。/decide は規則が足りない問いのあとに聞く。
  - 規則が変わったときの運用は上の「ガイドラインが変わったとき」。`migrate.sh rules version|diff|stale|stamp`。
  - 確かめたこと: lint（欠け、分類の誤り、規則の問いで案が「なし」）、finish が変えた申し送りだけを見る、status の表示、規則の版の導出と洗い出しの試し（上）。
  - 未確認: finish の全体（docker が要る）。本物のループでの洗い出しのセッション。
