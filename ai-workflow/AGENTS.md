# AGENTS.md（CI3 -> Laravel 13 + PostgreSQL）

規則は `docs/DEV_GUIDELINE.md` が最優先。ここには、ガイドラインにない AI の権限と、物の置き場所だけを書く。
人間の入口は `scripts/migrate/` の z-status、z-drive、z-golden-mutate と `/z-decide` だけ。手順はスキル（`/migrate-item`、`/z-decide`、`/operate`）、コマンドは `docs/SCRIPTS.md` と `scripts/migrate.sh help --all`、設計の理由は `docs/design/REDESIGN.md`。

## 置き場所
- `docs/` には人や AI が読む文章だけを置く。スクリプトが読むデータは外に置く（契約は `contracts/`、DB の dump は `inputs/dumps/`。dump は個人情報をマスクしてから置く）。
- `docs/SCRIPTS.md`: sh のリファレンス。コマンドを足したら表にも足す。`docs/design/`: 設計の記録（英語でもよい）。`docs/handoff/`: AI から人間への問い。`docs/reference/`: 人間が渡す資料。
- `contracts/slices/<slice>/`: `slice.json`、`divergences.json`、`review.json` は AI が書く（`decision` は人間が決める）。`golden.json` は採取のスクリプトだけが書く。
- 1ファイルの書き手は1つにする。スライスをまたぐ一覧ファイルは作らない。
- `.md` では `**` を使わない。人間に読ませる文章は短くし、経緯は申し送りの `---` より下に書く。

## 保護ファイル
- 一覧は `contracts/policies.json` の `protected`。
- 変えるときは仕事の変更と混ぜず、`git commit -m "提案: <何を、なぜ>" -- <ファイル>` で単独でコミットする（理由は本文に書く）。取り込みはそこだけ止めて提案にし、人間が `/z-decide` で通したものだけが入る。それまでは今の main の規則で進める。

## AI が決めてよい範囲
- 外から見える出力（HTTP のステータス、ヘッダー、本文、DB の副作用）を変えないもの: 内部構造、テスト、スクリプト、docs/design。
- 出力を変えるもの: DEV_GUIDELINE が AI に任せているもの（「既存バグの扱い」）だけ。直したら divergences.json に `approved` で記録して `rule` に根拠の文を書き、コミットのメッセージで報告する。
- それ以外の出力の変更と、golden が見ていない画面・バッチ・メール: divergences.json に `proposed` で記録する（判断が出るまで現行と同じ出力）か、`docs/handoff/` に問いを書く。

## 現行のバグ
- 挙動ごとに `strict`（golden と一致）か `diverged`（divergences.json に記録）に分ける。扱いは DEV_GUIDELINE の「既存バグの扱い」に従う。
- 却下されたら記録を消し、シナリオを `strict` に戻す。

## 並列のセッション
- worktree で作業を始めたら `scripts/slot.sh up`、終わったら `scripts/slot.sh down`。legacy は1つを共有する（採取はロックで直列に動く）。
- 同じスライスを2つのセッションで触らない。影響範囲が「全体」の作業はほかと並行しない。
- 共通ロジックは2つ目のスライスで要ったときだけ `target/app/UseCases/Shared/` に切り出す。共通のコードはスライスの `mutate` でなく `contracts/slices/_shared/slice.json` の `mutate` に入れる。

## 守ること
- 「今」は `contracts/clock.env` の1つ。target で今を読むコードは Carbon で読む（`new DateTime('now')`、`date()` は固定されない）。シナリオの日付はこの日時から見て書く。
- 長い処理（ミューテーション）をセッションで流さない。夜の sh（`scripts/migrate/z-golden-mutate.sh`）に任せて次に移る。
- 場当たりのコマンドを避け、`scripts/migrate.sh` を使う。`var/reports/` は失敗したときだけ読む。
- 1件の完了は `scripts/migrate.sh finish <ITEM>` が通ること。スライスの完了は、`scripts/migrate/z-status.sh` で6工程がすべて ✓ になること（変異の生き残りは全部「殺した」か「許可リストに理由がある」。載せてよい条件は `/migrate-item`）。
