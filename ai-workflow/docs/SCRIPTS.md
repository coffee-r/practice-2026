# sh のリファレンス（人間向け）

すべて `ai-workflow/` で流す。入口は `scripts/migrate.sh`。迷ったら Claude Code で `/operate` と打つと、したいことから手順を選んで流してくれる。
推論（AI）を使うのはループ（`start`）だけ。ほかはどれも機械的に動き、何度流しても壊れない。
長い処理（変異）は AI のセッションでは流さない。夜間に sh で流す（下の「夜間」）。

## 毎日使う

| したいこと | コマンド | 補足 |
|---|---|---|
| いまの状態を見る | `scripts/migrate.sh status` | ループ（worker ごとの着手中の仕事とセッションのログの場所）、着手予定（next が取る順に5件）、判断待ち、規則の変更のあとに確かめていないスライス、sh の工程の待ち。最後に board の表 |
| スライスごとにどの工程にいるかを見る | `scripts/migrate.sh board`（Excel へは `scripts/migrate.sh board --tsv \| pbcopy`） | 6工程（下の「スライスの工程」）ごとに ✓（済）、再（再実行が必要）、空欄（未着手）。右端に「判断待ち」か「中断」 |
| 判断待ちに答える | Claude Code で `/decide` | 差分、AI の問い、保護ファイルの提案を1件ずつ聞かれる |
| 問いに1行で答える | `scripts/decide.sh docs/handoff/<ファイル> A` | `"B。ただし S02 だけ"` も可。「ガイドラインに足す」を添えると、AI が案を規則の提案にする |
| 問いの一覧 | `scripts/inbox.sh` | 1件数行。理由（規則がない、矛盾など）とガイドラインに足す案も出る |
| AI のループを動かす | `scripts/migrate.sh start [--workers N]` | 動いていれば何もしない。既定 N=2、上限 8 |
| AI のループを止める | `scripts/migrate.sh stop` | 作業中の変更は WIP として次のセッションに渡る |
| 画面で見比べる | `scripts/migrate.sh show [<slice>...] [--diff]` | legacy と target の応答を並べた HTML（var/show/index.html）を開く |

## ガイドラインや判断を変えたとき

| したいこと | コマンド | 補足 |
|---|---|---|
| 規則の版を見る | `scripts/migrate.sh rules version` | docs/DEV_GUIDELINE.md と方針 POL-* のハッシュ |
| 変えたあと確かめていないスライス | `scripts/migrate.sh rules stale` | ガイドラインを変えると、AI が影響を洗い出す仕事（`_shared/rules-<版>`）が先頭に来る。全スライスを作り直すことはしない |
| 規則の差分 | `scripts/migrate.sh rules diff [<版>]` | |
| 方針を1文で足す | `scripts/migrate.sh decide --policy "<文>"` | contracts/policies.json。次から AI が個別に聞かない |
| 判断の矛盾を探す | Claude Code で `/audit-rules` | 材料は `scripts/migrate.sh rules ledger --topics`。見つけた組は申し送りになり、/decide で答える |
| 保護ファイルの提案に答える | `/decide`（`scripts/migrate.sh decide PROP-<sha> a\|b`） | AI は DEV_GUIDELINE、AGENTS.md、policies.json などを直接変えず、「提案:」のコミットにする |

## 調べるとき

| したいこと | コマンド | 補足 |
|---|---|---|
| 判断待ちの詳細 | `scripts/migrate.sh pending` | /decide が読むもの |
| シナリオを両方で再生する | `scripts/migrate.sh replay <slice> <scenario>` | DB を初期化する。`EA_SLOT=9` で流す |
| 1スライスを検証する | `scripts/migrate.sh check <slice> [--survivors\|--full]` | 既定は照合と PHPUnit だけ（数秒）。--survivors は最後の変異の生き残りだけを流し直す。--full は変異の全体（長い） |
| 機械のレビュー | `scripts/migrate.sh lint <slice>\|--all` | PHPStan + Larastan（level 6、target/phpstan.neon）と grep（request->all()、生 SQL、hidden、置き場所、空の catch）。数秒 |
| 数秒の sh の工程を流す | `scripts/migrate.sh refresh [--list]` | 採取、照合、lint のうち結果が古いものだけ。ループは仕事を取る前に毎回流す |
| 全スライスを検証する | `scripts/migrate.sh verify-all [--mutation off\|full]` | 結果は var/reports/status.tsv |
| ゴールデンを採取する | `scripts/migrate.sh golden <slice>...\|--changed\|--all\|--check` | legacy は1つを共有し、ロックで直列 |
| 現行の関数の場所 | `scripts/migrate.sh where <slice>\|<名前>` | スライスなら入口からたどれる関数をファイルごとの行の範囲で、名前なら場所と呼ぶもの、呼ばれるもの。地図は `scan-legacy` で作り直す |
| 次の仕事を見るだけ | `scripts/migrate.sh next --peek` | 印を付けない |
| トークンの使い方 | `scripts/migrate.sh usage [--days N] [--sessions]` | 1件ごとの読み込みとトークン |
| 夜間の変異を手で | `scripts/migrate.sh mutate --stale [--until HH:MM] [<slice>...]` | 下の「夜間」 |
| スロット | `scripts/migrate.sh slot up\|down\|info` | worktree ごとのコンテナ、ポート、DB |
| DB を作り直す | `scripts/migrate.sh bootstrap [legacy\|target\|both]` | target はいまのスロット、legacy は共有の1つ |

AI だけが使うもの（`next`、`finish`、`allow`、`integrate`、`release`、`propose`）は `scripts/migrate.sh help --all` に一覧がある。

## 気をつけること

- スロット0は主ツリー（人が画面で見ている DB）。スロットの DB を初期化するコマンド（`replay`、`bootstrap target`、`scripts/verify-slice.sh <slice> --http`）を手で流すときは `EA_SLOT=9` を付ける。9 はループが使わない。
- 終了コード: 0 は成功、0 以外は失敗（検証が落ちた、ファイルがないなど。使い方の誤りは 2）。3 はまだ作っていないコマンド（`propose`）。
- ループの状態は `$(git rev-parse --git-common-dir)/ai-workflow/`（loop.pid、claims/、attempts/）、ログは var/loop/。ループが止まっているのに仕事が取られない、と見えたら claims/ の残りを見る。

## 1日の流れ

| 時間 | 誰が | 何を |
|---|---|---|
| いつでも 5分 | 人間 | `status` か `board` を見て、判断待ちがあれば `/decide` |
| 常時 | AI（ループ） | worker が N 個常駐し、数秒の sh の工程（`refresh`）を流してから `next` で1件取り、「実行:」の行のモデルで `claude -p` を起こし、主ツリーのブランチへ取り込む |
| 夜 | sh | `scripts/migrate.sh mutate --stale --until 07:00`: 実装が変わったスライスの変異を1つずつ。結果から次の日の仕事（5 finalize）が導かれる |

AI の仕事はファイルにしない。`next` が契約と検証の結果から毎回導く。usage limit が出たら全員止めて待つ。

## 夜間

変異は1スライスで1時間かかることもあるので、AI のセッションでは待たず、夜間に sh で流す。いつ流すか（cron など）は利用者が決めて登録する。このプロジェクトには定時の設定を置かない。

- `scripts/migrate.sh mutate --stale --until HH:MM`: 3 実装が ✓ で、変異の結果がないか実装が変わったスライスを1つずつ流す。
  - 順番: レビューが済んで直す指摘のないスライス → ほか（結果の古い順）。AI が作業中のスライスは後回し。
  - `--until`: 前回かかった時間で見積もり、その時刻を過ぎそうなら次のスライスに入らない。続きは次の回。
  - 主ツリーで、スロット `EA_MUTATE_SLOT`（既定 9）を使う。流しているあいだに実装が変わったら結果を捨てる。
  - 同時に2つは動かない（2つ目はすぐ終わる）。ログは var/reports/refresh/<日付>/。`EA_NOTIFY_CMD` に結果の1行を渡せる。
- cron は PATH が短いので、登録するときは先頭で PATH（claude と docker のあるディレクトリ）を書く。

ループの環境変数: `EA_WORKERS`（数）、`EA_ITEM_TIMEOUT`（1件の上限、既定 1800秒）、`EA_IDLE_SECONDS`、`CLAUDE_SETTINGS`（任意。ループにだけ足す設定。権限は `.claude/settings.json` で、対話のセッションとループで同じ）、`CLAUDE_ARGS`。

## スライスの工程

| 順 | 工程 | 担当 | 済の印 | 再実行が必要になるとき |
|---|---|---|---|---|
| 1 | シナリオを書く | AI | `slice.json` の `scenarios` | 規則が変わり、影響があったとき（`rules_impact`） |
| 2 | ゴールデン採取 | sh（`refresh`） | `golden.json` | シナリオが変わったとき |
| 3 | 実装 | AI | 照合と PHPUnit が通る | 照合が落ちたとき、判断や答えが出たとき、レビューに直す指摘があるとき |
| 4 | 変異 | sh（夜間の `mutate --stale`） | 変異の結果がいまの実装のもの | 実装（`mutate` のファイル）が変わったとき |
| 5 | finalize | AI | 説明のない生き残りが0件（殺すか、許可リストに理由） | 4 で生き残りが出たとき |
| 6 | レビュー | AI（Opus、読むだけ） | `review.json` がいまの実装のもの | 実装が変わったとき |

- 6 レビューは 3 が ✓ になったら出る（4 の前）。レビューで直すと夜間の変異をやり直すことになるので、先に済ませる。夜間の変異もレビューの済んだスライスから流す。
- レビューは、まず `lint`（PHPStan と grep）が機械で拾い、残りを Opus が DEV_GUIDELINE と一般的なプラクティスに照らして読む。直すものは次の仕事（`review-fix`）、判断が要るものは申し送り。
- 4 と 5 の結果、lint の結果は `$(git rev-parse --git-common-dir)/ai-workflow/stages/<slice>/` にある（作業ツリーをまたいで共有、git には入れない）。
- 人間が新しいスライスを足すときは、`contracts/slices/<Snn-名前>/slice.json` に endpoints と legacy_files だけを書いて置く。シナリオを書く仕事として導かれる。

## なぜこの形か

困りごと（採取が詰まる、変異が遅い、人間が張り付けない、並列のセッション、人間が読む量）と対策は `docs/design/REDESIGN.md`。Oracle で使うときは `docs/design/ORACLE.md`。
