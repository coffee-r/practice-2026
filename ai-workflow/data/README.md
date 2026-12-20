# スクリプトとテストが読むデータ

スクリプト、コンテナ、target の PHPUnit が読み込むデータを置く。人が読む文章は `docs/`（判断の材料にする参照資料は `docs/reference/`）に置く。

## contracts/
- 移行前後で守る約束と、ワークフローの設定。スクリプトと target のテストが読む（target コンテナには読み取り専用でマウントしてある）。
- `slices/<slice>/`: シナリオ（`slice.json`）、ゴールデン（`golden.json`、スクリプト専用）、仕様差分の判断（`divergences.json`）、レビュー、ミューテーションの許可リスト。
- `clock.env`: 採取とテストの「今」。`workflow.json`: ミューテーションの合格基準などの設定。どちらも AI が勝手に編集しないこと。
- 人間の決めた規則と方針は `docs/GUIDELINES.md` にまとめてあり、ここには置かない。

## contracts/seeds/
- 仮想データ。初期データ（console install と target の DatabaseSeeder が作る行）だけでは採取できない状態を足す。
  人間が書いて置き、AI は書き換えない（足りなければ docs/handoff/ に提案として書かせる）。
- 1ファイルが1組。legacy の表と列の名前で書く（形は `scripts/seeds.py` の先頭）。id は 100 以上にして初期データと重ねない。
  パスワードは bcrypt のハッシュで書き、平文は `logins` に書く（シナリオの auth `"session:<ログイン名>"` が使う）。
- スライスは `slice.json` の `"seeds": ["staff", ...]` で選ぶ。選んだスライスだけ、採取（capture_golden.py）、変異（legacy_mutate.py）、
  照合（GoldenScenarioTest と --http）、replay の初期化で両方の DB に入る。legacy は `scripts/seeds.py` が SQL にして入れ、
  target は `target/database/seeders/LegacyFixtureSeeder.php` が target の表と列に読み替えて入れる（target の表を変えたら読み替えも直す）。
- ファイルの中身もゴールデンのハッシュに入るので、変えると選んでいるスライスは取り直しになる。`scripts/seeds.py list` で一覧。

## dumps/（git に入らない）
- 既存の DB の dump を置く。個人情報（氏名、メール、電話、住所など）はマスクしてから置く。
- legacy の DB コンテナ（legacy-db）に `/dumps` として読み取り専用でマウントしてある。自動では読み込まない。ゴールデンは `scripts/bootstrap.sh legacy` が入れ直した初期データで採取するので、dump を読み込んでも採取の前に入れ直される。
- 調べるために読み込むとき（主ツリーで）:
  ```
  docker compose exec -T legacy-db sh -c 'mariadb -uroot -psecret easyappointments < /dumps/<ファイル>.sql'
  ```
  終わったら `scripts/bootstrap.sh legacy` で初期データに戻す。
- マウントを足したので、初めて使う前に `docker compose up -d legacy-db` で作り直す（中身は tmpfs なので消える。そのあと `scripts/bootstrap.sh legacy`）。
