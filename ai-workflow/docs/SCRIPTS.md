# スクリプトのリファレンス

すべて `ai-workflow/` ディレクトリで実行する。人間が直接使うのはルートの `z-` で始まる 3 つ（`./z-status`、`./z-drive`、`./z-golden-mutate`）と `/z-decide` だけ。それ以外の操作は Claude Code に任せる（`/operate`）。
`scripts/migrate.sh` は AI やスクリプトが内部で使う共通コマンド（一覧は `scripts/migrate.sh help --all`）。設計の背景は `docs/design/REDESIGN.md` を参照。

## 初回の準備

clone した直後に一度だけ行う。以降は `z-` のコマンドが必要なコンテナを起こす。

1. ホストに Docker（Compose v2）、git、python3、rsync を入れる（rsync は `z-golden-mutate` が変異体の作業コピーを作るのに使う）。
2. legacy を置く: Easy!Appointments 1.6.1 のリリースの zip（GitHub の alextselegidis/easyappointments の Releases にある `easyappointments-1.6.1.zip`）を `ai-workflow/legacy/` に展開する（git には入らない）。`legacy/config-sample.php` を `legacy/config.php` に写し、`BASE_URL` を `http://localhost:18080`、`DB_HOST` を `legacy-db`、`DB_NAME` を `easyappointments`、`DB_USERNAME` を `root`、`DB_PASSWORD` を `secret` にする（docker-compose.yml の値）。`legacy/storage/` はコンテナの Apache が書けるようにしておく（`chmod -R a+rwX legacy/storage`）。
3. target を用意する: `cp target/.env.example target/.env`（DB は docker-compose.yml の target-db に合わせてある）。`docker compose build` でイメージを作り、`docker compose run --rm --no-deps target-app composer install` と `docker compose run --rm --no-deps target-app php artisan key:generate` を流す。
4. `./z-status` で一覧が出れば準備はできている。最初は全スライスの「次」が `z-golden-mutate` になる（工程 3 の結果は git に入らないため）。`./z-golden-mutate --run --background` を先に流しておく。
5. メインの作業ツリーのコンテナ（slot 0）を起こす: `scripts/migrate.sh slot up`。z-drive の全スライスの照合（refresh、GOLDEN_ALL）はメインの target-db を使うが、自分では起こさない。起こしていないと全スライスが「target-db is not running」で落ちる。

## 人間が使うコマンド

| やりたいこと | コマンド | 補足 |
|---|---|---|
| 進捗を確認する | `./z-status`（Excel に貼るなら `--tsv \| pbcopy`） | 7 工程の状況（`✓` 完了、`再` やり直し、空欄 未着手）、ミューテーションの割合（「殺した」「説明済み」）と「次」の列、実行中タスク・判断待ち件数を表示 |
| ミューテーションの割合の推移を見る | `./z-status --history [<slice>...]` | 全体実行と再実行（recheck、probe 後の recheck）のたびの日時・変異体数・殺した数・許可・説明なし・割合。スライスを省くと記録のある全スライス |
| AI に作業を進める | `./z-drive --slices=<a,b,...> --timeout=<3h> [--provider=claude\|gemini] [--prompt=<文>] [--prompt-file=<ファイル>] [--background]`（停止は `--stop`） | 引数なしで使い方を表示。`--provider` のデフォルトは `claude`（`gemini` は Antigravity の `agy` CLI）。`--prompt` / `--prompt-file` で各セッション末尾に追加指示を渡せる |
| ミューテーションテストを実行する | `./z-golden-mutate --run \| [--recreate] [--slices=...] [--until HH:MM] [--background]` | 引数なしで使い方を表示 |
| 判断待ちに回答する | Claude Code で `/z-decide` | 確認事項（handoff）と仕様差分の提案を 1 件ずつ確認・回答 |

「次」の列の意味: `z-drive`（AI の作業待ち）、`z-golden-mutate`（ミューテーションテスト待ち）、`/z-decide`（人間の回答待ち。`（中断）` は判断かバグの問いの答え待ちで一時停止中）、`人間の番`（AI が上位モデルまで試しても解決できなかった）、`完了`。

人間の判断が要る問い（種類が判断かバグ）を出したスライスは、その工程を終えたところで止まる。答えると、z-drive はまず答えの反映（answer の仕事）だけを流し、反映が済んで問いが消えてから次の工程に進む。提案（ワークフローの改善）ではスライスは止まらない。止まっている間も、ほかのスライスは進む。

## 1 日の運用イメージ

| 時間帯 | 担当 | やること |
|---|---|---|
| 朝 | 人間 | `z-status` で進捗確認。判断待ちがあれば `/z-decide` で回答。ゴールデンテストの対象外（画面など）の受け入れテスト |
| 帰宅前 | 人間 | `./z-drive --slices=... --timeout=10h --background` と `./z-golden-mutate --until 07:00 --background` をバックグラウンドで起動（同時実行してよい） |
| 夜間 | AI / スクリプト | `z-drive` がトークンの続く限り移行を進め、`z-golden-mutate` がゴールデン取得済みのスライスに対して legacy のミューテーションテストを実行 |

工程 3 のミューテーションテスト（legacy 対象）は `z-drive` と並行して動かせる。ただし実装（工程 5）は工程 3・4 が終わるまで始まらないので、ゴールデン取得が済んだスライスは早めに流す。未検出のミュータントが出たスライスは、工程 4（網羅、`z-drive` の `<slice>/cover`）がシナリオを追加してカバーし、そのあとで実装に進む。

## z-drive と z-golden-mutate の補足

- `z-drive` のプロンプトは `.claude/skills/migrate-item/` に集約されている（共通手順は `SKILL.md`、仕事ごとの指示は `tasks/<種類>.md`、複数の仕事で使う説明は `tasks/_parts/`）。`/z-decide` のプロンプトは `.claude/skills/z-decide/SKILL.md`。`z-status` と `z-golden-mutate` は推論を使わないためプロンプトはない。
- `z-drive --slices` に legacy のコントローラーのファイル名を渡すと、どのスライスにもないコントローラーはその場でスライスとして登録される。一部のアクションだけがすでにスライスになっているコントローラー（例: `Booking.php` の空き時間だけ S15）は、残りのアクションを `legacy_entries`（`["Booking::index", "Booking::register"]` の形）にしたスライスが登録される。スライスの入口を手で変えたいときも `slice.json` の `legacy_entries` を書き換える（なければ `legacy_files` と `endpoints` から決まる。`scripts/migrate.sh where <slice>` で確かめられる）。
- `z-drive` はメインの作業ディレクトリに未コミットの変更（未追跡ファイルを除く）があると開始しない。別ターミナルから複数本を同時実行できる（空いている worktree `var/worktrees/w1..w8`・スロット 1..8 を自動確保し、他が実行中のスライスはスキップする）。1 タスク完了ごとにメインブランチへ取り込む。停止は `--stop`（全件）または `--stop=w2` / `--stop=<pid>`。
- `z-drive` は共通の仕事（`_shared`）を開始時だけでなく 1 タスクごとに確認し、スライスの仕事より先に片付ける。途中で規則が変わったり全体への問いに答えたりしても、次のタスクの前に拾う。並列のときは、ほかの `z-drive` が規則・回答・失敗の `_shared` を処理しているあいだ待つ（レビューなどは待たない）。
- `z-drive` のログ: `var/drive/drive.log`（`--background` 時）、セッションごとのログは `var/drive/sessions/`。各行の頭に `[w1] [impl]` のようにスロットと工程が付く（`drive` 全体、`refresh` sh の工程、`shared` / `rules` 共通の仕事、`scenario`、`cover`、`impl`、`review`、`optimize`、`wait` ほかの z-drive 待ち）。環境変数: `EA_ITEM_TIMEOUT`（1 タスクの上限秒数、デフォルト 1800 秒）、`CLAUDE_SETTINGS`（`z-drive` 専用の設定）、`CLAUDE_ARGS`、`AGY_BIN` / `AGY_SETTINGS` / `AGY_ARGS`（`--provider=gemini` のとき）。
- `z-golden-mutate` はミューテーションテスト専用の legacy コンテナ（ゴールデン取得用とは別の Compose プロジェクト。OPcache 無効）で動くため、`z-drive` と同時に実行できる。
- `z-golden-mutate` も `z-drive` と同じく、別ターミナルから複数本を同時実行できる（空いているスロット w1..w8 を自動確保し、他が実行中のスライスと、開始後に他が終えたスライスはスキップする）。スロット N の legacy は全体実行用 `18085+10(N-1)`、再実行用 `18086+10(N-1)` で、DB もスロットごとに別。止めるのは `z-status` に出る pid。
- `z-golden-mutate` のログは `var/drive/mutate.log`（行頭に `[w2]` のようにスロット番号が付く）、スライスごとの結果は `var/reports/refresh/<日付>/`。`EA_NOTIFY_CMD` に結果の 1 行サマリーを渡せる。
- cron に登録するときは先頭で `PATH`（`claude` と `docker` のあるディレクトリ）を指定する。登録作業は人間が行う。

## スライスの 7 工程

| 順 | 工程 | 担当 | 完了条件 | やり直しになるとき |
|---|---|---|---|---|
| 1 | シナリオ | AI | `slice.json` の `scenarios` が揃っている | ルール変更の影響がある（`rules_impact`） |
| 2 | ゴールデン取得 | スクリプト（`z-drive` 内で数秒） | `golden.json` が最新 | シナリオが変わった |
| 3 | ミューテーション | スクリプト（`z-golden-mutate`、legacy 対象） | 現在のシナリオと現行コードに対する実行結果が最新 | シナリオが変わった（未検出分の再実行）、legacy の対象範囲が変わった |
| 4 | 網羅 | AI（Sonnet から開始） | 工程 3 で理由のない未検出が 0 件 | 工程 3 で理由のない未検出が出た（`<slice>/cover` でシナリオ追加か `allow` 登録） |
| 5 | 実装 | AI | ゴールデンテストと PHPUnit が通る | テストが落ちた、人間の判断や回答が出た、レビューで修正指摘がある |
| 6 | レビュー | AI（Opus、読み取り専用） | `review.json` が現在の実装に対するもの | 実装が変わった |
| 7 | 最適化 | AI（Sonnet、読み取り専用） | 再試行があったスライスの `optimize.json` が最新（再試行がなければ `スキップ`） | 最適化のあとで新たに再試行が起きた |

- 工程 5（実装）のタスク（実装、判断の反映、レビュー、レビュー指摘の修正、最適化）は、工程 2・3・4 が `✓` になるまで出ない（`stages.upstream_ready`）。工程 6（レビュー）は工程 5 が `✓` になるとタスクが出る。工程 7（最適化）は工程 6 が `✓` になった時点で、そのスライスに再試行があった場合だけタスクが出る（再試行がなければ `スキップ` 表示で完了）。提案があれば申し送りとして `/z-decide` に回り、採用されたものだけを次の `z-drive` が反映する。
- 前工程が終わっていないスライスは `z-status` の「次」が `z-golden-mutate` になる。
- 工程 5 の照合は、strict のシナリオを「一致 / 不一致」に分ける。現行と変える違い（500 を 4xx で弾く、エラー本文の形、CSRF の 419 なども）は divergences.json に書き、シナリオを diverged にする。
- 工程 3 では変異のあとに、スクリプト（`scripts/boundary_probe.py`）が生き残りの行の定数（`LessThan` の `15` など）のまわりで既存シナリオの数値と日付をずらし、元のソースと変異体で応答が変わる入力を探す。見つけた入力は legacy で golden を取って `probe_` で始まるシナリオとして足し、生き残りだけを流し直す。残ったものだけが工程 4（網羅、`<slice>/cover`）の仕事になり、それでも殺せないものだけを `allow` で許可する（`--tried` で何を試したかが必須。finish は tried のない新しい許可を通さない）。`probe_` のシナリオが target で落ちたら移植の取りこぼし。環境変数: `EA_PROBE=0`（止める）、`EA_PROBE_SECONDS`（変異体を試す上限秒数、デフォルト 600。まだ試していない生き残りから順に試す）、`EA_PROBE_MAX_VARIANTS`（試す入力の数、デフォルト 120）、`EA_PROBE_MAX_ADD`（1 回に足すシナリオの数、デフォルト 20）。
- 初期データだけでは試せない状態（管理者以外の利用者、件数の多い一覧など）は、人間が `data/contracts/seeds/` に仮想データを置き、工程 1・4 の AI が `slice.json` の `seeds` で選ぶ。選んだスライスは工程 2・3・5 の初期化で legacy と target の両方に同じデータが入る。仮想データの利用者でログインするシナリオは `auth` を `"session:<ログイン名>"` にする。ログインせず CSRF のトークンだけ持つシナリオ（パスワード再設定など）は `auth` を `"csrf"` にする（GET /login で cookie だけ受ける）。仮想データを変えると、選んでいるスライスのゴールデンは取り直しになる。
- キャッシュの値でしか届かない経路（別の画面がキャッシュに入れた顧客 id を読む処理など）は、シナリオに `"cache": {"<キー>": <値>}` を書く。工程 2・3 はシナリオごとに legacy のキャッシュを消した直後に `storage/cache/<キー>`（CI3 のファイルキャッシュの形、期限なし）へ入れ、工程 5 の照合（`tests/Golden`）は target の既定のキャッシュに同じキーで入れる（`scripts/ea.py` の `reset_legacy_cache`）。キーは英数字と `_ . -` だけ。`cache` を変えるとそのスライスのゴールデンは取り直しになる。`migrate.sh replay` と `verify-slice.sh --http` は `cache` を入れない（照合は既定の PHPUnit の中で行う）。
- 工程 3（ミューテーション）と `lint` の結果は `$(git rev-parse --git-common-dir)/ai-workflow/stages/<slice>/` に保存される（worktree 間で共有し、git には含めない）。
- 工程 3 の割合は 2 つ出す。`殺した` は殺した ÷ 変異体（主に見る値）、`説明済み` は（殺した＋許可）÷ 変異体。再実行（recheck）は許可済みの生き残りを流さないので、新しいシナリオで殺せるようになっていても許可のまま数える。以前殺した変異体は殺したままと見なす（全体をやり直すのは legacy の範囲か変異の作り方が変わったときだけ）。`z-status` で値に `*` が付くのは、シナリオが変わったあとで再実行の前の値。
- 割合の推移は、全体実行・再実行・probe 後の再実行の結果を保存するたびに、同じ置き場の `mutation-history.jsonl` に 1 行ずつ追記される（日時、種類、変異体、殺した、生き残り、許可、説明なし、通らない、割合、再実行で新しく殺した数）。履歴を始める前の記録しかないスライスは、次の再実行のときに今の記録を「既存の記録」として 1 行目に入れる（許可の数はその時点の許可リストで数える）。probe だけで何も足さなかったときは数が変わらないので書かない。

## AI や運用で使うコマンド

| やりたいこと | コマンド | 補足 |
|---|---|---|
| 確認事項に回答を書く | `scripts/decide.sh docs/handoff/<ファイル> A [--slices <s,...>\|none] [--from scenario\|impl]` | 反映先のスライス（省くと影響範囲から）の工程を差し戻し、z-drive がスライスごとに直す。最後のスライスの `finish` が問いを消す。`none` は `_shared` で1回（ガイドラインやスクリプトが変わる答え。「ガイドラインに足す」を添える） |
| 判断待ちの詳細を見る | `scripts/migrate.sh pending` | `/z-decide` が内部で読む |
| レスポンスを見比べる | `scripts/migrate.sh show [<slice>...] [--diff]` | `var/show/index.html` を生成 |
| slice.json と golden を短く見る | `scripts/migrate.sh scenarios <slice> [<名前>...]`、`scripts/migrate.sh golden --summary <slice>` | シナリオ1件1行。名前を付けるとその全体と golden の要約。AI が丸ごと読まないため |
| シナリオを新旧両方で再現 | `EA_SLOT=9 scripts/migrate.sh replay <slice> <scenario>` | DB を初期化する |
| 1 スライスを検証 | `scripts/migrate.sh check <slice> [--survivors\|--recheck\|--full]` | デフォルトはゴールデンテストと PHPUnit（数秒）。`--survivors` は保存済みの結果から殺した割合と未検出ミュータント一覧を表示（再実行しない）。`--recheck` と `--full` は普段 `z-golden-mutate` に任せる |
| 静的チェック | `scripts/migrate.sh lint <slice>\|--all` | PHPStan + Larastan（level 6）と grep チェック |
| ルールのバージョン管理 | `scripts/migrate.sh rules version\|stale\|diff\|ledger` | 答えの反映が残っているあいだは洗い出しを待つ（`EA_RULES_MAX_DEFER_MIN`、デフォルト 120 分） |
| 方針を 1 文で追加 | `scripts/migrate.sh decide --policy "<文>"` | `docs/GUIDELINES.md` の「個別の方針」に追記 |
| ルール間の矛盾を探す | `/audit-rules` | |
| 現行コードの関数を探す | `scripts/migrate.sh where <slice>\|<名前>` | インデックスは `scan-legacy` で再生成 |
| 次のタスクを確認するだけ | `scripts/migrate.sh next --peek [--slice <s>]` | |
| トークン使用量を見る | `scripts/migrate.sh usage [--days N] [--slice <slice>] [--sessions]` | |
| スロット・DB の操作 | `scripts/migrate.sh slot up\|down\|info`、`bootstrap [legacy\|target\|both]` | `EA_SEED_SLICE=<slice>` を付けると、そのスライスの仮想データも入れる |
| 仮想データの一覧 | `python3 scripts/seeds.py list` | `data/contracts/seeds/`。スライスは `slice.json` の `seeds` で選ぶ（`data/README.md`） |

## 注意点

- スロット 0 はメインの作業ディレクトリ用（人間が画面確認に使う DB）。DB を初期化するコマンド（`replay`、`bootstrap target`、`verify-slice.sh --http`）を手動で実行するときは `EA_SLOT=9` を付ける。
- `legacy-app` は `source scripts/lib.sh && dc_legacy up -d legacy-app` で起動する（`lib.sh` が `EA_FAKETIME` を渡す。素の `docker compose up` では時刻が固定されず、ゴールデン取得前のチェックで止まる）。時間帯の境界は target の PHPUnit で確認する（`/migrate-item`）。
- 終了コード: `0` は成功、`0` 以外は失敗（使い方の誤りは `2`）。
- 実行状態は `$(git rev-parse --git-common-dir)/ai-workflow/`（`drive.json`、`claims/`、`attempts/`、`stages/`）に保存される。失敗して止まったタスクをやり直させるときは `attempts/` 内の該当ファイルを消す。
- Oracle 環境で使う場合の注意点は `docs/design/ORACLE.md` を参照。
