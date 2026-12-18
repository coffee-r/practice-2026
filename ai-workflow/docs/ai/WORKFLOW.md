# ワークフローの全体像

## 1日の流れ

| 時間 | 誰が | 何を |
|---|---|---|
| 朝 5分 | 人間 | `tasks/inbox/<日付>-日報.md`（20行程度）を見る。`scripts/inbox.sh` で判断待ちを一覧し、`scripts/decide.sh <ファイル> A` で答える |
| 昼 | AI（並列） | worktree ごとに1チケット。`scripts/slot.sh up` → `scripts/claim.sh` → 実装 → `verify-slice.sh`（off と diff） → コミット |
| 昼 | 人間 | 手が空いたときに worktree のブランチを取り込む。張り付かない |
| 夜 | sh | `scripts/nightly.sh --jobs 3`: 採取 → ready/ の並列処理 → フル検証 → 自動起票 → 日報 |

昼に人間がセッションを並べて見張る必要はない。昼でも `scripts/nightly.sh --jobs 3 --skip-verify` で ready/ をまとめて並列に流せる（フル検証は夜に回す）。
自分でセッションを開いて並列に進めるときは、worktree ごとに `scripts/slot.sh up` と `scripts/claim.sh <チケット>` を使い、終わったらブランチを取り込んで `scripts/claim.sh --release <チケット>` と `scripts/slot.sh down` を流す。

定時起動の例（crontab、毎晩 20 時）。権限は設定ファイルで渡す（例: `docs/ai/nightly-settings.example.json` を写して、何を許すかは利用者が決める）:
`0 20 * * * cd <このディレクトリ> && CLAUDE_SETTINGS=var/nightly-settings.json scripts/nightly.sh --jobs 3 >> var/nightly.log 2>&1`

## スライスの段階

1. シナリオを書く（AI）: `slice.json` の `scenarios`。現行のコードを読み、境界値、エラー、並べ替え、絞り込みを網羅する。
2. 採取する（sh）: `capture-golden.sh`。昼に待たず、夜間の段1でまとめて流してよい。
3. 実装する（AI）: `verify-slice.sh --mutation off` で一致確認と PHPUnit を数秒で回す。未採取のシナリオは PENDING_CAPTURE になり、失敗扱いにしない。
4. 変えたファイルだけ変異させる（AI）: 既定の `--mutation diff`。
5. 全体を変異させる（sh）: 夜間の `verify-all.sh --mutation full`。85% に届かなければ `ready/` に作業チケットが起票され、次の AI のセッションが生き残った変異体を殺す。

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
  - 判断は `scripts/decide.sh` で1行。夜間実行が翌晩に拾う。
- 並列のセッション
  - worktree ごとにスロット（compose のプロジェクト、ポート、DB）を分ける。vendor/ と .env はメインの作業ツリーから借りる。
  - 契約はスライスごとのディレクトリにし、1ファイルの書き手を1つにした。スライスをまたぐ一覧ファイルは置かない。
  - 夜間は影響範囲が重ならないチケットを組にして同時に流し、終わったら cherry-pick で取り込む。衝突したものはブランチを残し、次の夜に最新から再実行する。
- プロンプトキャッシュが切れる
  - 長い処理を AI のセッションで待たない。`AGENTS.md` には変わりやすい情報（進捗、MSI）を書かない。
- 人間が読む量が多すぎる
  - チケットの `---` より上（10行程度）だけが人間向け。日報は sh が決まった形で生成し、AI は散文を書かない。
  - done/ と完了したチケットの結果は読まなくてよい。差分は git log で追える。

## Oracle で使うとき

`docs/ai/ORACLE.md`。
