# sh のリファレンス（人間向け）

すべて `ai-workflow/` で流す。人間の入口は `scripts/migrate/` の3つと、スキル `/z-decide` だけ。それ以外（止める、調べる、ガイドラインを変えた、など）は Claude Code に対話で頼む（`/operate`）。
`scripts/migrate.sh` は AI とスクリプトが使う部品（一覧は `scripts/migrate.sh help --all`）。
z-drive と z-golden-mutate は、引数なし（か `-h`）で説明を出すだけで、引数があれば流す。z-status は見るだけなので引数なしで表を出す（説明は `-h`）。

## 人間の入口

| したいこと | コマンド | 補足 |
|---|---|---|
| 進捗を見る | `scripts/migrate/z-status.sh`（Excel へは `--tsv \| pbcopy`） | スライスごとの6工程（✓ 済、再 やり直し、空欄 未着手）と「次」の列。下に、動いている z-drive と z-golden-mutate、判断待ちの件数 |
| AI に作業させる | `scripts/migrate/z-drive.sh --slices=<a,b,...> --timeout=<3h> [--background]` | 下の「z-drive」 |
| 変異を流す | `scripts/migrate/z-golden-mutate.sh --run \| [--recreate] [--slices=...] [--until HH:MM] [--background]` | 下の「z-golden-mutate」 |
| 判断に答える | Claude Code で `/z-decide` | 申し送りの問い、差分、保護ファイルの提案を1件ずつ聞かれる |

「次」の列: `z-drive`（AI の仕事がある）、`z-golden-mutate`（変異の待ち）、`/z-decide`（答え待ち。`/z-decide（中断）` はバグの問いでスライスを止めている）、`人間の番`（AI が上のモデルまで試して通せなかった）、`完了`。

## 1日の流れ

| いつ | 誰が | 何を |
|---|---|---|
| 朝 | 人間 | `z-status` を見て、判断待ちがあれば `/z-decide`。受け入れテスト（画面など、ゴールデンが見ていないもの） |
| 帰る前 | 人間 | `z-drive.sh --slices=... --timeout=10h ; z-golden-mutate.sh --until 07:00` を1行で裏に流す |
| 夜 | AI、sh | z-drive がトークンの続くかぎり AI の工程を進め、終わったら（usage limit か時間切れ）z-golden-mutate がその晩の実装を変異にかける |
| 次の晩 | AI | z-drive が変異の結果を見て 5 finalize をする |

1スライスはふつう2晩で通る（1晩目: シナリオ、採取、実装、レビュー、変異。2晩目: finalize）。スライスは重なって進むので、全体の進みは落ちない。

## z-drive

指定したスライスを、その順に直列で進める。AI のセッションは1件1つ（`claude -p`、`/migrate-item`）。

- `--slices`: legacy のコントローラーのファイル名（`Customers_api_v1.php`、`.php` は省いてよい）。スライスの名前（`S06-customers`）、番号（`6`）でもよい。どのスライスにもないコントローラーは、その場で `contracts/slices/<Snn-名前>/slice.json` を作って登録する（最初の仕事がシナリオを書くことになる）。
- 先に共通の仕事（`_shared`: 規則の変更の洗い出し、全体への答えの反映、共通コードの失敗）を片付ける。
- 1スライスの中では、AI の仕事がなくなるまで続ける。数秒の sh の工程（採取、照合、lint）は仕事を取る前に毎回流す。
- AI の仕事がなくなったら次のスライスへ進む。次が 4 変異のスライス、答え待ちのスライス、DEV_GUIDELINE の「既存バグの扱い」で中断したスライスもここで飛ばす。
- `--timeout`: 過ぎたら次の `claude -p` を起こさない（動いているセッションは最後まで待つ）。
- usage limit に当たったら、そのセッションの作業を WIP に残して終わる。
- `--stop`: 動いている z-drive を止める。作業中の変更は WIP に残り、次の z-drive が続きから始める。
- 主ツリーに未コミットの変更（保護ファイルと未追跡のファイルを除く）があると始めない。作業は worktree（var/worktrees/w1、スロット1）でして、1件ごとに主ツリーのブランチへ取り込む。
- ログ: var/drive/drive.log（`--background` のとき）、セッションごとは var/drive/sessions/。
- 環境変数: `EA_ITEM_TIMEOUT`（1件の上限、既定 1800秒）、`CLAUDE_SETTINGS`（任意。z-drive にだけ足す設定。権限は `.claude/settings.json`）、`CLAUDE_ARGS`。

## z-golden-mutate

4 変異（ミューテーションの全体）を1スライスずつ流す。トークンは使わない。1スライスで1時間かかることもあるので夜に流す。

- 既定: 3 実装が ✓、6 レビューが済んで直す指摘がなく、変異の結果がない（追加）か実装が変わったスライスだけ。順は結果の古い順。
- `--run`: 既定のまま流す（ほかの引数を付けないとき用。何か引数があれば `--run` は要らない）。知らない引数は断る（打ち間違いで既定のまま流さない）。
- `--recreate`: 結果を作り直す。結果が新しくても、3 実装が ✓ のスライスを全部流し直す（キャッシュを使わない。レビューの済み具合も見ない）。`--slices` と合わせれば、そのスライスだけ作り直す。
- `--slices`: そのスライスだけ（z-drive と同じ書き方）。
- `--until HH:MM`: 前回かかった時間で見積もり、その時刻を過ぎそうなら次のスライスに入らない。続きは次の回。
- 生き残りはここでは扱わない。殺すか理由を書く（許可リスト）のは z-drive の 5 finalize で、生き残りだけの流し直しは数秒で終わる。
- 主ツリーで、スロット `EA_MUTATE_SLOT`（既定 9）を使う。流しているあいだに実装が変わったら結果を捨てる。同時に2つは動かない。
- ログ: var/drive/mutate.log（`--background` のとき）、スライスごとは var/reports/refresh/<日付>/。`EA_NOTIFY_CMD` に結果の1行を渡せる。
- cron に登録するときは、cron の PATH が短いので先頭で PATH（claude と docker のあるディレクトリ）を書く。登録は人間がする。

## スライスの工程

| 順 | 工程 | 担当 | 済の印 | やり直しになるとき |
|---|---|---|---|---|
| 1 | シナリオを書く | AI（z-drive） | `slice.json` の `scenarios` | 規則が変わり、影響があったとき（`rules_impact`） |
| 2 | ゴールデン採取 | sh（z-drive の中で数秒） | `golden.json` | シナリオが変わったとき |
| 3 | 実装 | AI（z-drive） | 照合と PHPUnit が通る | 照合が落ちたとき、判断や答えが出たとき、レビューに直す指摘があるとき |
| 4 | 変異 | sh（z-golden-mutate） | 変異の結果がいまの実装のもの | 実装（`mutate` のファイル）が変わったとき |
| 5 | finalize | AI（z-drive） | 説明のない生き残りが0件（殺すか、許可リストに理由） | 4 で生き残りが出たとき |
| 6 | レビュー | AI（z-drive、Opus、読むだけ） | `review.json` がいまの実装のもの | 実装が変わったとき |

- 6 レビューは 3 が ✓ になったら出る（4 の前）。レビューで直すと変異をやり直すことになるので、先に済ませる。z-golden-mutate もレビューの済んだスライスだけを流す。
- レビューは、まず `lint`（PHPStan と grep）が機械で拾い、残りを Opus が DEV_GUIDELINE と一般的なプラクティスに照らして読む。直すものは次の仕事（`review-fix`）、判断が要るものは申し送り。
- 4 と 5 の結果、lint の結果は `$(git rev-parse --git-common-dir)/ai-workflow/stages/<slice>/` にある（作業ツリーをまたいで共有、git には入れない）。

## AI が使う部品（対話で頼まれたときに AI が流す）

| したいこと | コマンド | 補足 |
|---|---|---|
| 問いに1行で答える | `scripts/decide.sh docs/handoff/<ファイル> A` | /z-decide が使う。「ガイドラインに足す」を添えると、AI が案を規則の提案にする |
| 判断待ちの詳細 | `scripts/migrate.sh pending` | /z-decide が読む |
| 画面で見比べる | `scripts/migrate.sh show [<slice>...] [--diff]` | legacy と target の応答を並べた HTML（var/show/index.html） |
| シナリオを両方で再生する | `scripts/migrate.sh replay <slice> <scenario>` | DB を初期化する。`EA_SLOT=9` で流す |
| 1スライスを検証する | `scripts/migrate.sh check <slice> [--survivors\|--full]` | 既定は照合と PHPUnit だけ（数秒） |
| 機械のレビュー | `scripts/migrate.sh lint <slice>\|--all` | PHPStan + Larastan（level 6）と grep。数秒 |
| 規則の版と、変えたあと確かめていないスライス | `scripts/migrate.sh rules version\|stale\|diff` | ガイドラインを変えると、次の z-drive が最初に影響を洗い出す（`_shared/rules-<版>`） |
| 方針を1文で足す | `scripts/migrate.sh decide --policy "<文>"` | contracts/policies.json。次から AI が個別に聞かない |
| 判断の矛盾を探す | Claude Code で `/audit-rules` | 見つけた組は申し送りになり、/z-decide で答える |
| 現行の関数の場所 | `scripts/migrate.sh where <slice>\|<名前>` | 地図は `scan-legacy` で作り直す |
| 次の仕事を見るだけ | `scripts/migrate.sh next --peek [--slice <s>]` | 印を付けない |
| トークンの使い方 | `scripts/migrate.sh usage [--days N] [--sessions]` | |
| スロット、DB | `scripts/migrate.sh slot up\|down\|info`、`bootstrap [legacy\|target\|both]` | |

## 気をつけること

- スロット0は主ツリー（人が画面で見ている DB）。スロットの DB を初期化するコマンド（`replay`、`bootstrap target`、`scripts/verify-slice.sh <slice> --http`）を手で流すときは `EA_SLOT=9` を付ける。z-drive はスロット1、z-golden-mutate はスロット9を使う。
- legacy-app の「今」は `contracts/clock.env` の日時から始まり、時刻を読むたびに 100ns だけ進む（止めると PHP の `uniqid()` が止まる）。コンテナは `source scripts/lib.sh && dc_legacy up -d legacy-app` で作る（lib.sh が `EA_FAKETIME` を渡す。素の `docker compose up` では時刻が固定されず、採取の前の検査で止まる）。
- legacy の時刻は1点にしか固定できない。時間帯や期間で分かれる処理の境界は、ゴールデンでなく target の PHPUnit（`freezeClock($at)`）で確かめる（slice.json の `time_logic`、手順は `/migrate-item`）。
- 終了コード: 0 は成功、0 以外は失敗（使い方の誤りは 2）。3 はまだ作っていないコマンド（`propose`）。
- 状態は `$(git rev-parse --git-common-dir)/ai-workflow/`（drive.json、claims/、attempts/、stages/）。AI が通せなかった仕事をやり直させるときは attempts/ の該当を消す。

## なぜこの形か

困りごとと対策は `docs/design/REDESIGN.md`（入口を3つにした理由は「人間の入口を3つにする」）。Oracle で使うときは `docs/design/ORACLE.md`。
