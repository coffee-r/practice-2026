# sh のリファレンス

すべて `ai-workflow/` で流す。人間の入口は `scripts/migrate/` の3つと `/z-decide` だけ。ほかは Claude Code に頼む（`/operate`）。
`scripts/migrate.sh` は AI とスクリプトの部品（一覧は `scripts/migrate.sh help --all`）。設計の理由は `docs/design/REDESIGN.md`。

## 人間の入口

| したいこと | コマンド | 補足 |
|---|---|---|
| 進捗を見る | `scripts/migrate/z-status.sh`（Excel へは `--tsv \| pbcopy`） | 6工程（✓ 済、再 やり直し、空欄 未着手）と「次」の列。動いているものと判断待ちの件数 |
| AI に作業させる | `scripts/migrate/z-drive.sh --slices=<a,b,...> --timeout=<3h> [--background]`、止めるのは `--stop` | 説明は引数なしで出る |
| 変異を流す | `scripts/migrate/z-golden-mutate.sh --run \| [--recreate] [--slices=...] [--until HH:MM] [--background]` | 説明は引数なしで出る |
| 判断に答える | Claude Code で `/z-decide` | 申し送りの問い、差分、保護ファイルの提案を1件ずつ |

「次」の列: `z-drive`（AI の仕事がある）、`z-golden-mutate`（変異の待ち）、`/z-decide`（答え待ち。`（中断）` はバグの問いで止めている）、`人間の番`（AI が上のモデルまで試して通せなかった）、`完了`。

## 1日の流れ

| いつ | 誰が | 何を |
|---|---|---|
| 朝 | 人間 | `z-status`、判断待ちがあれば `/z-decide`、受け入れテスト（ゴールデンが見ていない画面など） |
| 帰る前 | 人間 | `z-drive.sh --slices=... --timeout=10h ; z-golden-mutate.sh --until 07:00` を1行で裏に流す |
| 夜 | AI、sh | z-drive がトークンの続くかぎり進め、終わったら z-golden-mutate がその晩の実装を変異にかける |

1スライスはふつう2晩（1晩目: シナリオから変異まで、2晩目: finalize）。

## z-drive と z-golden-mutate の補足

- z-drive は主ツリーに未コミットの変更（保護ファイルと未追跡を除く）があると始めない。作業は worktree（var/worktrees/w1、スロット1）でし、1件ごとに主ツリーのブランチへ取り込む。
- z-drive のログ: var/drive/drive.log（`--background`）、セッションごとは var/drive/sessions/。環境変数: `EA_ITEM_TIMEOUT`（1件の上限、既定1800秒）、`CLAUDE_SETTINGS`（z-drive にだけ足す設定）、`CLAUDE_ARGS`。
- z-golden-mutate は主ツリーのスロット `EA_MUTATE_SLOT`（既定9）で流す。ログ: var/drive/mutate.log、スライスごとは var/reports/refresh/<日付>/。`EA_NOTIFY_CMD` に結果の1行を渡せる。
- cron に登録するときは先頭で PATH（claude と docker のあるディレクトリ）を書く。登録は人間がする。

## スライスの工程

| 順 | 工程 | 担当 | 済の印 | やり直しになるとき |
|---|---|---|---|---|
| 1 | シナリオ | AI | `slice.json` の `scenarios` | 規則が変わって影響があった（`rules_impact`） |
| 2 | 採取 | sh（z-drive の中で数秒） | `golden.json` | シナリオが変わった |
| 3 | 実装 | AI | 照合と PHPUnit が通る | 照合が落ちた、判断や答えが出た、レビューに直す指摘がある |
| 4 | 変異 | sh（z-golden-mutate） | 変異の結果がいまの実装のもの | 実装（`mutate` のファイル）が変わった |
| 5 | finalize | AI | 説明のない生き残りが0件 | 4 で生き残りが出た |
| 6 | レビュー | AI（Opus、読むだけ） | `review.json` がいまの実装のもの | 実装が変わった |

- 6 は 3 が ✓ になったら出る（4 の前）。z-golden-mutate はレビューが済んで直す指摘のないスライスだけを流す。
- 4、5、lint の結果は `$(git rev-parse --git-common-dir)/ai-workflow/stages/<slice>/`（作業ツリーで共有、git に入れない）。

## AI が使う部品

| したいこと | コマンド | 補足 |
|---|---|---|
| 問いに答えを書く | `scripts/decide.sh docs/handoff/<ファイル> A` | 「ガイドラインに足す」を添えると規則の提案になる |
| 判断待ちの詳細 | `scripts/migrate.sh pending` | /z-decide が読む |
| 応答を見比べる | `scripts/migrate.sh show [<slice>...] [--diff]` | var/show/index.html |
| シナリオを両方で再生 | `EA_SLOT=9 scripts/migrate.sh replay <slice> <scenario>` | DB を初期化する |
| 1スライスを検証 | `scripts/migrate.sh check <slice> [--survivors\|--full]` | 既定は照合と PHPUnit（数秒） |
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
