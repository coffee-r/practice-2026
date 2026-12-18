# Development Guideline (Laravel 13 + PostgreSQL)

## 1. 構造・責務境界
- お手本実装の踏襲: CRUD は `target/app/Http/Controllers/Api/V1/ServiceController.php` と `target/tests/Feature/ServicesApiTest.php`、ドメイン計算は `target/app/Services/AvailabilityService.php` を型にする。
- 作らない層: `Repository` 層、単一実装に対する `Interface`、HTML リダイレクト前提の `FormRequest` は作らない。
- 共通化の時期: ドメイン共通部品は事前設計せず、2つ目のスライスで重複した時点でのみ `app/Services/` へ抽出する（Rule of 2）。
- 純粋計算の分離: 請求金額・税額・単価決定・枠計算などのコア計算は Eloquent 非依存の純粋クラスに切り出す。

## 2. 金額・日時・PostgreSQL
- 金額・数量の型: 金額や税率の計算で `float` 演算と標準 `round()` 直呼びを使わない。DB は `numeric` / `decimal` を用い、丸め規則は専用クラス1箇所に集約する。
- 日時とタイムゾーン: `DateTimeImmutable` または `CarbonImmutable` を使い、`Y-m-d H:i:s` 等の形式検証とタイムゾーン指定を明示する。
- PostgreSQL 検索: 大文字小文字を区別しない部分一致には `LIKE` ではなく `ILIKE` を使う。
- PostgreSQL シーケンス: トランザクションロールバックでシーケンスは巻き戻らないため、テストで固定の自動採番 ID（`id = 1` 等）を前提にしない。初期 Seeder で明示 ID を入れた場合は `setval()` でシーケンスを同期する。

## 3. レガシー互換と仕様差分
- デフォルト厳密一致: 原則 `strict` パリティとし、HTTP ステータス、JSON キー・型、204/404 の空ボディ、エラー形式（`ApiQuery::error`）を現行スナップショットと一致させる。
- クエリ処理の統一: 一覧系の検索・ソート・ページング・項目絞り込みは `ApiQuery::apply` と `ApiQuery::project` を通し、ソート対象カラムは必ずホワイトリストで制限する。
- バグ・仕様差分の扱い: 現行バグの無断修正も無断踏襲も行わない。差分はすべて `contracts/divergences.json` に記録し、判断が割れるものは `decision: "proposed"` として人間決裁に回す。

## 4. テスト・品質・Markdown 書式
- 実 DB テストと永続化確認: テストは SQLite ではなく実 PostgreSQL（`ea_target_test`）で実行し、更新系テストではレスポンスだけでなく DB 永続化後の再取得結果も検証する。
- ミューテーション閾値の濃淡: 通常スライスは MSI 85% 以上、純粋計算クラスは 90〜95% 以上を目標とし、等価ミュータント撃破のための不自然なコード変形（100% 強制）は行わない。
- Markdown 低ノイズ原則: `.md` を書く際は太字（`**`）、絵文字、水平線（`---`）、比喩表現を使わず、見出し・インラインコード・表・1階層箇条書きのみで簡潔に記述する。
