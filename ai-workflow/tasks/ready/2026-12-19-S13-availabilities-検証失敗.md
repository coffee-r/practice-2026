# S13-availabilities の検証失敗を直す

- 種類: 作業
- 影響範囲: S13
- 起票: scripts/nightly.sh（2026-12-19 の verify-all）

---
ここから下は AI 用。人間は読まなくてよい。

## 背景

夜間の `scripts/verify-all.sh --mutation full` で S13-availabilities が FAIL になった。

- MSI 60%（escaped=106、uncovered=0、total=265）。下限 85%

詳細: `var/reports/S13-availabilities/summary.json`、`var/reports/S13-availabilities/infection.log`（生き残った変異体）、`var/reports/S13-availabilities/phpunit.log`

やること:
- 一致確認の失敗は、実装を golden に合わせる。golden が誤っていそうなら直さずに inbox に起票する。
- MSI 不足は、生き残った変異体を殺すテストを足す。外から見える出力を変えない範囲で、テストしにくい実装を整理してよい。
- `scripts/verify-slice.sh S13-availabilities --mutation full` が PASS になれば完了。

## 作業メモ

## 結果
