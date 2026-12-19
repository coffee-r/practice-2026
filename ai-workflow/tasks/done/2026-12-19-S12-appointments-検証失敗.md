# S12-appointments の検証失敗を直す

- 種類: 作業
- 影響範囲: S12
- 起票: scripts/nightly.sh（2026-12-19 の verify-all）

---
ここから下は AI 用。人間は読まなくてよい。

## 背景

夜間の `scripts/verify-all.sh --mutation full` で S12-appointments が FAIL になった。

- MSI 70.55%（escaped=48、uncovered=0、total=163）。下限 85%

詳細: `var/reports/S12-appointments/summary.json`、`var/reports/S12-appointments/infection.log`（生き残った変異体）、`var/reports/S12-appointments/phpunit.log`

やること:
- 一致確認の失敗は、実装を golden に合わせる。golden が誤っていそうなら直さずに inbox に起票する。
- MSI 不足は、生き残った変異体を殺すテストを足す。外から見える出力を変えない範囲で、テストしにくい実装を整理してよい。
- `scripts/verify-slice.sh S12-appointments --mutation full` が PASS になれば完了。

## 作業メモ

- 夜間のプロンプトに対象チケットが複数行並んでいたが、スロット s3 は組の3番目なので S12 だけを処理した。
- 実装は変えず、テストだけを足した（絞り込みの除外、不可用枠の除外、既定値、検証メッセージと境界、更新で欠けた項目を保つこと）。
- JSON の `end: ""` はミドルウェアで null になり、終了時刻が自動計算されて 201 になる（現行の挙動。テストからは外した）。
- 残り14体は主に `with()` の先読みや `(int)` のキャストなど、出力に差が出ない変異体。

## 結果

- テストを5件足した。`verify-slice.sh S12-appointments --mutation full` が PASS（MSI 71.15% → 91.03%）。
- 実装は変えていない。外から見える出力の変化はない。
