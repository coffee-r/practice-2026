# S08-secretaries の検証失敗を直す

- 種類: 作業
- 影響範囲: S08
- 起票: scripts/nightly.sh（2026-12-19 の verify-all）

---
ここから下は AI 用。人間は読まなくてよい。

## 背景

夜間の `scripts/verify-all.sh --mutation full` で S08-secretaries が FAIL になった。

- MSI 62.32%（escaped=26、uncovered=0、total=69）。下限 85%

詳細: `var/reports/S08-secretaries/summary.json`、`var/reports/S08-secretaries/infection.log`（生き残った変異体）、`var/reports/S08-secretaries/phpunit.log`

やること:
- 一致確認の失敗は、実装を golden に合わせる。golden が誤っていそうなら直さずに inbox に起票する。
- MSI 不足は、生き残った変異体を殺すテストを足す。外から見える出力を変えない範囲で、テストしにくい実装を整理してよい。
- `scripts/verify-slice.sh S08-secretaries --mutation full` が PASS になれば完了。

## 作業メモ

- 再計測: MSI 58.06%（escaped=26）。生存のおよそ半分は等価変異体（単一レコードの eager load、DB 既定値と同じ timezone/language、sync の array_values、id の int キャスト、空配列の早期 return）。
- 出力を変えずにそれらを削除し、ID の正規化を `providerIds()` にまとめた。
- テストを追加: 作成時の既定値と設定の保存、ID の重複と "2.0" の正規化、providers を省いた更新で紐付けが残ること、検証メッセージ、index のクエリ数が件数で増えないこと（eager load）。

## 結果

- `verify-slice.sh S08-secretaries --mutation full` が PASS（MSI 100%、48/48）。golden との一致は 6/6、diverged 2/2。
- 等価変異体になっていた冗長な実装を削除し、テストを5件追加した。外から見える出力は変わらない。
