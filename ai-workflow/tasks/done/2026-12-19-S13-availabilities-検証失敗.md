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

- 生き残りの多くは等価変異（`$date . ' ' . $t` の連結、clone、冗長な `(int)`）。文字列埋め込みの `at()`、DateTimeImmutable、`slotInterval()`/`slotDuration()` に整理して減らした。Service は integer キャストで NOT NULL なので `(int)` は外した。
- 残り16件は主に等価: 全日ブロックの早期 return と日付条件、`substr` の有無、`max(0,...)` の int キャスト、`sort`（期間は常に昇順）、端が接する場合の `<`/`<=`。

## 結果

- MSI 60% → 91.21%（escaped 16 / total 182）。full のミューテーションで PASS、parity は strict 10/10。
- 外から見える出力は変えていない（内部の整理と境界のテスト追加のみ）。
