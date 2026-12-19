# sh のリファレンス

すべて `ai-workflow/` で流す。人間の入口は `scripts/migrate/` の3つと `/z-decide` だけ。ほかは Claude Code に頼む（`/operate`）。
`scripts/migrate.sh` は AI とスクリプトの部品（一覧は `scripts/migrate.sh help --all`）。設計の理由は `docs/design/REDESIGN.md`。

## 人間の入口

| したいこと | コマンド | 補足 |
|---|---|---|
| 進捗を見る | `scripts/migrate/z-status.sh`（Excel へは `--tsv \| pbcopy`） | 5工程（✓ 済、再 やり直し、空欄 未着手）と「次」の列。動いているものと判断待ちの件数 |
| AI に作業させる | `scripts/migrate/z-drive.sh --slices=<a,b,...> --timeout=<3h> [--provider=claude\|gemini] [--background]`、止めるのは `--stop` | 説明は引数なしで出る。`--provider` の既定は `claude`（`gemini` は Antigravity の `agy` CLI） |
| 変異を流す | `scripts/migrate/z-golden-mutate.sh --run \| [--recreate] [--slices=...] [--until HH:MM] [--background]` | 説明は引数なしで出る |
| 判断に答える | Claude Code で `/z-decide` | 申し送りの問い、差分、保護ファイルの提案を1件ずつ |

「次」の列: `z-drive`（AI の仕事がある）、`z-golden-mutate`（変異の待ち）、`/z-decide`（答え待ち。`（中断）` はバグの問いで止めている）、`人間の番`（AI が上のモデルまで試して通せなかった）、`完了`。

## 1日の流れ

| いつ | 誰が | 何を |
|---|---|---|
| 朝 | 人間 | `z-status`、判断待ちがあれば `/z-decide`、受け入れテスト（ゴールデンが見ていない画面など） |
| 帰る前 | 人間 | `z-drive.sh --slices=... --timeout=10h --background` と `z-golden-mutate.sh --until 07:00 --background` を裏で流す（同時に流してよい） |
| 夜 | AI、sh | z-drive がトークンの続くかぎり進め、z-golden-mutate が採取済みのスライスの legacy を変異にかける |

3 変異（legacy）は実装を待たないので、z-drive と同時に流せる。生き残りが出たスライスは z-drive の AI（`<slice>/cover`）がシナリオを足して殺す。

## z-drive と z-golden-mutate の補足

- z-drive は主ツリーに未コミットの変更（保護ファイルと未追跡を除く）があると始めない。別コマンドで複数本を同時に流せる（空いている worktree `var/worktrees/w1..w8`・スロット 1..8 を自動確保し、他が実行中のスライスは飛ばす）。1件ごとに主ツリーのブランチへ取り込む。止めるのは `--stop`（全件）または `--stop=w2` / `--stop=<pid>`。
- z-drive のログ: var/drive/drive.log（`--background`）、セッションごとは var/drive/sessions/。環境変数: `EA_ITEM_TIMEOUT`（1件の上限、既定1800秒）、`CLAUDE_SETTINGS`（z-drive にだけ足す設定）、`CLAUDE_ARGS`、`AGY_BIN` / `AGY_SETTINGS` / `AGY_ARGS`（`--provider=gemini` のとき）。
- z-golden-mutate は変異用の legacy コンテナ（採取用と別の compose プロジェクト: 全体用 18085、流し直し用 18086。OPcache 無効）で流すため、z-drive と同時に動かせる。ログ: var/drive/mutate.log、スライスごとは var/reports/refresh/<日付>/。`EA_NOTIFY_CMD` に結果の1行を渡せる。
- cron に登録するときは先頭で PATH（claude と docker のあるディレクトリ）を書く。登録は人間がする。

## スライスの工程

| 順 | 工程 | 担当 | 済の印 | やり直しになるとき |
|---|---|---|---|---|
| 1 | シナリオ | AI | `slice.json` の `scenarios`（3 変異の説明のない生き残りが0件） | 規則が変わって影響があった（`rules_impact`）、3 変異で説明のない生き残りが出た |
| 2 | 採取 | sh（z-drive の中で数秒） | `golden.json` | シナリオが変わった |
| 3 | 変異 | sh（z-golden-mutate、legacy） | legacy の変異の結果がいまのシナリオと現行のもの | シナリオが変わった（生き残りの流し直し）、legacy の範囲が変わった |
| 4 | 実装 | AI | 照合と PHPUnit が通る | 照合が落ちた、判断や答えが出た、レビューに直す指摘がある |
| 5 | レビュー | AI（Opus、読むだけ） | `review.json` がいまの実装のもの | 実装が変わった |

- 4 実装は 3 変異を待たずに進められる。5 レビューは 4 実装が ✓ になったら出る。
- 3 変異、lint の結果は `$(git rev-parse --git-common-dir)/ai-workflow/stages/<slice>/`（作業ツリーで共有、git に入れない）。

## AI が使う部品

| したいこと | コマンド | 補足 |
|---|---|---|
| 問いに答えを書く | `scripts/decide.sh docs/handoff/<ファイル> A` | 「ガイドラインに足す」を添えると規則の提案になる |
| 判断待ちの詳細 | `scripts/migrate.sh pending` | /z-decide が読む |
| 応答を見比べる | `scripts/migrate.sh show [<slice>...] [--diff]` | var/show/index.html |
| シナリオを両方で再生 | `EA_SLOT=9 scripts/migrate.sh replay <slice> <scenario>` | DB を初期化する |
| 1スライスを検証 | `scripts/migrate.sh check <slice> [--survivors\|--full]` | 既定は照合と PHPUnit（数秒）。`--survivors` は採取して legacy 変異の生き残りだけを流し直す |
| 機械のレビュー | `scripts/migrate.sh lint <slice>\|--all` | PHPStan + Larastan（level 6）と grep |
| 規則の版 | `scripts/migrate.sh rules version\|stale\|diff\|ledger` | |
| 方針を1文で足す | `scripts/migrate.sh decide --policy "<文>"` | contracts/policies.json |
| 判断の矛盾を探す | `/audit-rules` | |
| 現行の関数の場所 | `scripts/migrate.sh where <slice>\|<名前>` | 地図は `scan-legacy` で作り直す |
| 次の仕事を見るだけ | `scripts/migrate.sh next --peek [--slice <s>]` | |
| トークンの使い方 | `scripts/migrate.sh usage [--days N] [--sessions]` | |
| スロット、DB | `scripts/migrate.sh slot up\|down\|info`、`bootstrap [legacy\|target\|both]` | |

## 気をつけること

- スロット0は主ツリー（人が画面で見ている DB）。DB を初期化するコマンド（`replay`、`bootstrap target`、`verify-slice.sh --http`）を手で流すときは `EA_SLOT=9`。
- legacy-app は `source scripts/lib.sh && dc_legacy up -d legacy-app` で作る（lib.sh が `EA_FAKETIME` を渡す。素の `docker compose up` では時刻が固定されず、採取の前の検査で止まる）。時間帯の境界は target の PHPUnit で確かめる（`/migrate-item`）。
- 終了コード: 0 は成功、0 以外は失敗（使い方の誤りは 2）。
- 状態は `$(git rev-parse --git-common-dir)/ai-workflow/`（drive.json、claims/、attempts/、stages/）。通せなかった仕事をやり直させるときは attempts/ の該当を消す。
- Oracle で使うときは `docs/design/ORACLE.md`。
