# sh のリファレンス（人間向け）

すべて `ai-workflow/` で流す。入口は `scripts/migrate.sh`。迷ったら Claude Code で `/operate` と打つと、したいことから手順を選んで流してくれる。
推論（AI）を使うのはループ（`start`）だけ。ほかはどれも機械的に動き、何度流しても壊れない。

## 毎日使う

| したいこと | コマンド | 補足 |
|---|---|---|
| いまの状態を見る | `scripts/migrate.sh status` | 判断待ち、ループ、検証の結果、規則の変更のあとに確かめていないスライス。5分で読める量 |
| スライスごとにどの工程が済んだかを見る | `scripts/migrate.sh board`（Excel へは `scripts/migrate.sh board \| pbcopy` で貼る） | TSV。工程（シナリオ、採取、実装、人間の判断、反映、変異、規則の版）ごとに 済 / 未、次の AI の仕事、止まっている理由。端末で見るなら `\| column -t -s $'\t'` |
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
| 1スライスを検証する | `scripts/migrate.sh check <slice> [--fast\|--full]` | --fast は照合と PHPUnit だけ（数秒）、既定は変えたファイルの変異まで、--full は全部 |
| 全スライスを検証する | `scripts/migrate.sh verify-all [--mutation off\|diff\|full]` | 結果は var/reports/status.tsv |
| ゴールデンを採取する | `scripts/migrate.sh golden <slice>...\|--changed\|--all\|--check` | legacy は1つを共有し、ロックで直列 |
| 現行の関数の場所 | `scripts/migrate.sh where <slice>\|<名前>` | スライスなら入口からたどれる関数をファイルごとの行の範囲で、名前なら場所と呼ぶもの、呼ばれるもの。地図は `scan-legacy` で作り直す |
| 次の仕事を見るだけ | `scripts/migrate.sh next --peek` | 印を付けない |
| トークンの使い方 | `scripts/migrate.sh usage [--days N] [--sessions]` | 1件ごとの読み込みとトークン |
| 夜間の検証を手で | `scripts/migrate.sh night` | 採取と全スライスの full の変異（scripts/nightly.sh） |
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
| いつでも 5分 | 人間 | `status` を見て、判断待ちがあれば `/decide` |
| 常時 | AI（ループ） | worker が N 個常駐し、`next` で1件取り、「実行:」の行のモデルで `claude -p` を起こし、主ツリーのブランチへ取り込む |
| 夜 | sh | `scripts/nightly.sh`: 採取 → 全スライスの full の検証。結果から次の日の仕事（失敗、変異の不足）が導かれる |

AI の仕事はファイルにしない。`next` が契約と検証の結果から毎回導く。usage limit が出たら全員止めて待つ。

定時起動の例（crontab）。権限は設定ファイルで渡す（`scripts/loop-settings.example.json` を写し、何を許すかは利用者が決める）:

```
PATH=/usr/local/bin:/usr/bin:/bin:<claude と docker のあるディレクトリ>
*/15 * * * * cd <このディレクトリ> && CLAUDE_SETTINGS=var/loop-settings.json scripts/migrate.sh start --workers 3 >> var/loop/cron.log 2>&1
0 2 * * * cd <このディレクトリ> && scripts/nightly.sh >> var/nightly.log 2>&1
```

cron は PATH が短いので、先頭で PATH を書く。nightly.sh は `NIGHTLY_SLOT`（既定 9）で検証し、`EA_NOTIFY_CMD` に結果の1行を渡せる。
ループの環境変数: `EA_WORKERS`（数）、`EA_ITEM_TIMEOUT`（1件の上限、既定 1800秒）、`EA_IDLE_SECONDS`、`CLAUDE_SETTINGS`、`CLAUDE_ARGS`。

## スライスの段階

1. シナリオを書く（AI）: `slice.json` の `scenarios`。`auth` は `false`（なし）、`true`（API の Basic 認証）、`"session"`（管理画面に管理者でログインしたセッション。legacy はシナリオごとにログインして cookie と CSRF のトークンを付け、target は `actingAs`）。
2. 採取する（sh）: 夜間にまとめて流してよい。
3. 実装する（AI）: 照合と PHPUnit を数秒で回す。未採取のシナリオは PENDING_CAPTURE で、失敗にしない。
4. 変えたファイルだけ変異させる（AI）。
5. 全体を変異させる（sh、夜間）。基準に届かなければ、次の日の仕事として導かれる。

人間が新しいスライスを足すときは、`contracts/slices/<Snn-名前>/slice.json` に endpoints と legacy_files だけを書いて置く。シナリオを書く仕事として導かれる。

## なぜこの形か

困りごと（採取が詰まる、変異が遅い、人間が張り付けない、並列のセッション、人間が読む量）と対策は `docs/design/REDESIGN.md`。Oracle で使うときは `docs/design/ORACLE.md`。
