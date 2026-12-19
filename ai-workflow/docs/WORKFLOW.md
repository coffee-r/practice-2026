# ワークフローの全体像

## 1日の流れ

| 時間 | 誰が | 何を |
|---|---|---|
| いつでも 5分 | 人間 | `scripts/migrate.sh status` を見る。判断待ちがあれば `/decide` で答える |
| 常時 | AI（ループ） | `scripts/migrate.sh start` で worker が N 個常駐する。worker は `next` で1件取り、その「実行:」の行のモデルで `claude -p` を起こし、終わったら主ツリーのブランチへ取り込む |
| 夜 | sh | `scripts/nightly.sh`: 採取 → 全スライスのフル検証。結果から次の日の仕事（失敗、MSI 不足）が導かれる |

AI の仕事はファイルにしない（チケット、日報、自動起票はやめた）。`next` が契約と検証の結果から毎回導く。
ループは crontab から何度流してもよい（動いていれば何もしない）。usage limit を見つけたら全員止めて待ち、落ちたセッションの作業は WIP として次のセッションに渡す。

定時起動の例（crontab）。権限は設定ファイルで渡す（例: `scripts/loop-settings.example.json` を写して、何を許すかは利用者が決める）:
```
*/15 * * * * cd <このディレクトリ> && CLAUDE_SETTINGS=var/loop-settings.json scripts/migrate.sh start --workers 3 >> var/loop/cron.log 2>&1
0 2 * * * cd <このディレクトリ> && scripts/nightly.sh >> var/nightly.log 2>&1
```
cron は PATH が短いので、`claude` と `docker` が見つかるように crontab の先頭で PATH を書く。

## スライスの段階

1. シナリオを書く（AI）: `slice.json` の `scenarios`。現行のコードを読み、境界値、エラー、並べ替え、絞り込みを網羅する。
   - `auth`: `false`（なし）、`true`（API の Basic 認証）、`"session"`（管理画面に管理者でログインしたセッション。legacy はシナリオごとに `/login` と `/login/validate` でログインし、cookie と CSRF のトークン（`X-CSRF`）を付ける。target の照合は `actingAs`）。`--http` の照合で target を見るには、target にも同じパスのログインが要る。
2. 採取する（sh）: `capture-golden.sh`。昼に待たず、夜間の段1でまとめて流してよい。
3. 実装する（AI）: `verify-slice.sh --mutation off` で一致確認と PHPUnit を数秒で回す。未採取のシナリオは PENDING_CAPTURE になり、失敗扱いにしない。
4. 変えたファイルだけ変異させる（AI）: 既定の `--mutation diff`。
5. 全体を変異させる（sh）: 夜間の `verify-all.sh --mutation full`。85% に届かなければ next が MSI 不足の仕事として導き、ループの次のセッションが生き残った変異体を殺す。

## 困りごとと対策

- ゴールデンの採取が詰まる
  - 書く（AI）と取る（sh）を分けた。`golden.json` にシナリオのハッシュを持たせ、変わったスライスだけを夜間に取り直す。
  - legacy は1つを共有し、ロックで直列にする。AI は採取を待たずに実装へ進める。
- ミューテーションテストが遅い
  - 段階化: 作業中は `off`、区切りは `diff`（変えたファイルだけ）、全体は夜間の `full`。
  - テスト DB の取り合いをなくした。以前は Infection の4スレッドが1つの DB を共有し、変異体ごとに migrate:fresh が走っていた。テストが巻き添えで落ち、それが変異体を殺したと数えられていた（S06 で 4スレッドは MSI 86.69%、1スレッドは 55.29%）。いまはスレッドごとの DB をテンプレートから複製し（`prepare-test-db.sh`）、migrate:fresh を飛ばす。S06 の full は 80秒から59秒になり、MSI は毎回同じ値になった。
  - `--only-covering-test-cases` で、変異した行を通るテストだけを流す。テストのパスは Infection に渡さない（渡すと、そのテストが通らない行の変異体が黙って除かれる）。
- 人間が張り付けない
  - 判断が分かれるものは `proposed` のまま現行の出力で進め、判断を待って止まらない。
  - 判断は `/decide` で対話で決める。記録すると反映が AI の仕事として導かれ、ループがすぐ拾う。
- 並列のセッション
  - worktree ごとにスロット（compose のプロジェクト、ポート、DB）を分ける。vendor/ と .env はメインの作業ツリーから借りる。
  - 契約はスライスごとのディレクトリにし、1ファイルの書き手を1つにした。スライスをまたぐ一覧ファイルは置かない。
  - worker は印（claims）で同じ仕事を取らない。終わったら cherry-pick で取り込み、衝突したものは捨てる（仕事はまた導かれ、最新から再実行される）。
- プロンプトキャッシュが切れる
  - 長い処理を AI のセッションで待たない。`AGENTS.md` には変わりやすい情報（進捗、MSI）を書かない。
- 人間が読む量が多すぎる
  - 人間向けは `status` の出力と、問いの `---` より上（10行程度）だけ。AI は散文の報告を書かない。差分は git log で追える。

## Oracle で使うとき

`docs/design/ORACLE.md`。
