# 機械が読み込むデータ

人間が渡し、スクリプトやコンテナが読み込むデータを置く。判断の材料にする文章は `docs/reference/` に置く。

## dumps/（git に入らない）
- 既存の DB の dump を置く。個人情報（氏名、メール、電話、住所など）はマスクしてから置く。
- legacy の DB コンテナ（legacy-db）に `/dumps` として読み取り専用でマウントしてある。自動では読み込まない。ゴールデンは `scripts/bootstrap.sh legacy` が入れ直した初期データで採取するので、dump を読み込んでも採取の前に入れ直される。
- 調べるために読み込むとき（主ツリーで）:
  ```
  docker compose exec -T legacy-db sh -c 'mariadb -uroot -psecret easyappointments < /dumps/<ファイル>.sql'
  ```
  終わったら `scripts/bootstrap.sh legacy` で初期データに戻す。
- マウントを足したので、初めて使う前に `docker compose up -d legacy-db` で作り直す（中身は tmpfs なので消える。そのあと `scripts/bootstrap.sh legacy`）。
