# Oracle の現場に持っていくとき

この実験は PostgreSQL で動かしている。Oracle では DDL が重く、自動でコミットされ、コンテナも重い。同じ考え方を次のように置き換える。

## テスト DB
- スレッドごとに DB を作る代わりに、スキーマ（ユーザー）を作る: `EA_TEST`、`EA_TEST_1..N`。`target/tests/bootstrap.php` は `TEST_TOKEN` で `DB_DATABASE` を切り替えている。Oracle では `DB_USERNAME`（とスキーマ）を切り替える。
- マイグレーションはテストの中で流さない。`prepare-test-db.sh` の Oracle 版を夜間に1回流す（マイグレーションのハッシュが変わったときだけ）。スキーマの複製は Data Pump、PDB のクローン、マイグレーションの再実行のうち速いもの。
- 各テストはトランザクションで包んでロールバックする（`EA_TEST_DB_PREPARED=1`）。テストの中で DDL（TRUNCATE を含む）を使わない。Oracle では DDL が暗黙にコミットし、ロールバックできなくなる。
- シーケンスと IDENTITY はロールバックで戻らない。テストで ID の値を決め打ちしない（PostgreSQL でも同じで、すでにそう書いている）。
- Oracle のコンテナは1つを共有し、スロットごとにスキーマを分ける。スロットごとにコンテナを立てない。

## テストを書く時間を減らす
- ゴールデンのシナリオを主なテストにする。手書きの PHPUnit は、生き残った変異体を殺すためのものに絞る。
- 業務ロジックは `app/UseCases` に置き（`docs/DEV_GUIDELINE.md`）、DB なしの単体テストで変異体を殺す。DB に触るテストより桁違いに速く、Oracle の遅さを受けない。
- ミューテーションの全体実行は夜間だけにする（`scripts/migrate/z-golden-mutate.sh`）。昼は生き残りの流し直し（`check --survivors`）だけ。

## ゴールデンの採取
- legacy の DB の初期化（`bootstrap.sh legacy`）は、再インストールでなく、スナップショットからの復元にする（フラッシュバック、Data Pump、コンテナのボリュームのコピー）。
- 採取は `scripts/migrate.sh refresh` が流す（シナリオのハッシュが変わったスライスだけ）。legacy の初期化が重ければ夜間にまとめる。
- 時刻に依存する機能は、コンテナのシステム時刻を固定して採取する（`docs/DEV_GUIDELINE.md`）。採取とテストで同じ時刻にそろえる。
