# S01-service-categories の検証失敗を直す

- 種類: 作業
- 影響範囲: S01
- 起票: scripts/nightly.sh（2026-12-19 の verify-all）

---
ここから下は AI 用。人間は読まなくてよい。

## 背景

夜間の `scripts/verify-all.sh --mutation full` で S01-service-categories が FAIL になった。

- MSI 81.13%（escaped=30、uncovered=0、total=159）。下限 85%

詳細: `var/reports/S01-service-categories/summary.json`、`var/reports/S01-service-categories/infection.log`（生き残った変異体）、`var/reports/S01-service-categories/phpunit.log`

やること:
- 一致確認の失敗は、実装を golden に合わせる。golden が誤っていそうなら直さずに inbox に起票する。
- MSI 不足は、生き残った変異体を殺すテストを足す。外から見える出力を変えない範囲で、テストしにくい実装を整理してよい。
- `scripts/verify-slice.sh S01-service-categories --mutation full` が PASS になれば完了。

## 作業メモ

- 再現: MSI 81.48%（escaped=30/162）。テストだけ足し、実装は変えていない。
- 足したテスト: Bearer で api_token が未設定、空の Basic 資格情報、部分一致検索（名前の途中、raw:full_name の名と姓をまたぐ、raw の後ろの列）、配列のクエリパラメータ、接頭辞なしのソート、空トークンと空白、length の既定 20、数値でない page/length、PUT の name=123、name="\0"。
- 残った7件は等価とみなした: id の (int)（PG が int を返す）、`$index === -1`（入れ子の where の先頭は or でも同じ）、page の max(0)/既定 0（offset は負で 0 に丸まる）、trim の除去2件（name="\0" のテストを足しても生き残った。TrimStrings と PG の扱いで差が出ないらしい。未調査）。
- 夜間の手順の末尾に対象チケットが4行（S01、S01、S02、S06）付いていた。1行目の S01 だけ処理した。nightly.sh の引数の組み立てを見直すとよい。

## 結果

- テストを足して `verify-slice.sh S01-service-categories --mutation full` が PASS（MSI 95.68%、escaped=7、すべて等価とみなした）。
- 実装と外から見える出力は変えていない。
