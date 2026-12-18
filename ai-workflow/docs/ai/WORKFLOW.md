# AI-Driven Replacement Workflow Experiment Report

**Subject**: Migrating **Easy!Appointments 1.6.1** (CodeIgniter 3 + MariaDB 11.4) to **Laravel 13.47.0** (PHP 8.5 + PostgreSQL 17)
**Outcome**: All **13/13 REST API v1 slices** implemented, live Golden Master verified, PostgreSQL PHPUnit tested (22 tests / 413 assertions), and PCOV Infection mutation-hardened (**85.51%–100% MSI** per slice).

---

## 1. Core Architectural Answers from This Experiment

### Q1. 成果物単位の駆動開発（Artifact-Driven）は良い選択か？
**結論: 「横割り成果物（Layer単位）」は悪手、「縦割りBehavior Sliceバンドル単位」が最適解。**
- もし「全Migration作成 → 全Model作成 → 全Controller作成 → 全Test作成」のように水平レイヤ単位で進めると、途中で動くエンドポイントが一切なく、後半まで仕様誤認に気付けない。また並列AIセッション同士が同じマイグレーション・ルーティング・共通サービスタッチで競合する。
- 代わりに **1スライス =「Golden Master契約 + Postgres Migration/Model + Controller + PHPUnit + Mutation検証」の縦割りバンドル** にし、進行台帳を [contracts/slices.tsv](file:///Users/coffee-r/Documents/2_software/practice-2026/ai-workflow/contracts/slices.tsv) に切り出すことで、1セッション＝1スライスで独立・並列スケール可能になる。

### Q2. 移行先の共通部品（Shared Components）をどのタイミングでどう探索・設計するか？
**結論: 全コードを人間・AIが頭から舐める必要はない。「1秒の静的Fan-Inスキャン + Rule-of-2昇格」の2段階にする。**
1. **Day-0 静的ファンイン探索（[scripts/scan-legacy.sh](file:///Users/coffee-r/Documents/2_software/practice-2026/ai-workflow/scripts/scan-legacy.sh)）**:
   - 全57コントローラ（API v1: 13本）、15モデル、18ライブラリを走査し、被参照数（Fan-In）で自動分類（出力18行、[var/inventory/legacy-map.json](file:///Users/coffee-r/Documents/2_software/practice-2026/ai-workflow/var/inventory/legacy-map.json)）。
   - `Fan-In >= 5` の横断インフラ（例: `accounts` [26], `api` [13]）だけを **Day-0 Thin Kernel** として最初に設計・実装した（`LegacyApiAuthMiddleware`, `ApiQuery`, エラーエンベロープ）。
2. **Domain Shared 部品の遅延抽出（Rule-of-2）**:
   - `Fan-In 2..4` やドメイン処理は事前設計しない。最初のスライス内に閉じて書き、2つ目以降のスライスで重複した瞬間に `app/Services/` へ昇格させた。
   - 実例1: `S06-customers` → `S07-admins` / `S08-secretaries` / `S09-providers` で共通化した `UserAccountService`（21行以上の重複デフォルト配列やスタッフ認証・ロール別メール重複検証を集約し、`S07-admins` で **MSI 100%** を達成）。
   - 実例2: `S13-availabilities` 実装時にスケジュール計算を `AvailabilityService` へ分離。

### Q3. 移行元のイケていない実装・バグがある場合の判断迷いをどう解決するか？
**結論: 「勝手な修正」も「バグの無思考コピー」も禁止し、`contracts/divergences.json` による 3状態パリティ（Tri-State Parity）に外出しする。**
1. `strict`: 現行のライブスナップショット（[contracts/golden/*.json](file:///Users/coffee-r/Documents/2_software/practice-2026/ai-workflow/contracts/golden)）と 100% 一致させる。
2. `diverged` + `decision: "approved"`: 明白なバグ・500クラッシュ修正。検証スクリプトが `target_expected` を自動アサート。
3. `diverged` + `decision: "proposed"`: 判断が割れる仕様変更。AIは安全なワイヤー互換デフォルトを維持したまま [contracts/divergences.json](file:///Users/coffee-r/Documents/2_software/practice-2026/ai-workflow/contracts/divergences.json) に記録し、`verify-slice.sh` が毎回 `proposed -> review` として人間へトリアージ通知する。

#### 実際にライブ検証で発見・登録された Easy!Appointments 1.6.1 の実在バグ群
| Divergence ID | Slice | 発見した現行（CodeIgniter 3）の実在不具合・奇癖 | Decision |
|---|---|---|---|
| `DIV-S01-01` | `S01` | `empty("   ")` が `false` のため空白のみカテゴリ名が `201` で登録される | `approved` (400拒否) |
| `DIV-S01-02` | `S01` | バリデーションエラーメッセージに PHP `print_r()` の生配列ダンプが混入 | `proposed` (クリーン400維持、文言互換要確認) |
| `DIV-S02-01` | `S02` | `if (!empty($service['duration']))` のため `duration: 0` が最小5分チェックを素通りし `201` になる（`1` は `400`） | `approved` (400拒否) |
| `DIV-S02-02` | `S02` | `Services_model` が `color` を入力検証・保存するのに `api_encode()` でレスポンスから欠落させる | `proposed` (既存スキーマ互換のため出力省略維持) |
| `DIV-S03-01/02` | `S03` | JSON API なのに 403/400 で `abort()` を呼び `<!doctype html>` ページを返す | `approved` (JSONエラー返却) |
| `DIV-S05-01` | `S05` | `Webhooks_model::$api_resource` の typo (`'action' => 'action'`) により `?sort=action` が **SQL 500 クラッシュ** を起こす | `approved` (`actions` に安全マップし200) |
| `DIV-S10-01` | `S10` | `Unavailabilities_model::search()` が `SELECT *` + `INNER JOIN users AS providers` を行い、**プロバイダの `id`/`notes` が予定の `id`/`notes` を上書き破壊する** | `approved` (正確な予約不可レコード返却) |

### Q4. プロンプトキャッシュ保護・最小限のルールファイル・決定的な `.sh` オフロード
- **誘導MDの最小化**: [AGENTS.md](file:///Users/coffee-r/Documents/2_software/practice-2026/ai-workflow/AGENTS.md) は **わずか28行** の完全に静的なルールファイルに凍結。スライス進捗やバグ判定など可変情報は `AGENTS.md` に書かず、`contracts/slices.tsv` と `contracts/divergences.json` に分離することで、セッション間のシステムプロンプト・キャッシュを一切壊さない。
- **重たい処理のオフロード**: DB初期化・ライブHTTP比較・PostgreSQL PHPUnit・PCOV Infection ミューテーションテストは全て `./scripts/verify-slice.sh <slice>` に閉じ込め、詳細ログは `var/reports/<slice>/` に逃がし、標準出力は **8行以内** に抑制した。
- **PostgreSQL 固有の罠の実証**: `RefreshDatabase` で SQLite ではなく実 PostgreSQL（`ea_target_test`）を使ったことで、①`LIKE`（大文字小文字区別）→ `ILIKE` の必要性、②トランザクションロールバックしても Postgres シーケンスは巻き戻らないテスト順序依存、③`ConvertEmptyStringsToNull` による `?aggregates` パラメータ消失の3点を即座に検出できた。

---

## 2. 13スライス検証スコアボード

| Slice | Endpoint | Strict Parity | Diverged Parity | PHPUnit | Mutation MSI | Status |
|---|---|---|---|---|---|---|
| `S01-service-categories` | `/api/v1/service_categories` | 13/13 | 2/2 | PASS | 96.62% | PASS |
| `S02-services` | `/api/v1/services` | 14/14 | 2/2 | PASS | 93.94% | PASS |
| `S03-settings` | `/api/v1/settings` | 5/5 | 3/3 | PASS | 93.55% | PASS |
| `S04-blocked-periods` | `/api/v1/blocked_periods` | 10/10 | 0/0 | PASS | 92.75% | PASS |
| `S05-webhooks` | `/api/v1/webhooks` | 10/10 | 1/1 | PASS | 90.24% | PASS |
| `S06-customers` | `/api/v1/customers` | 8/8 | 0/0 | PASS | 86.01% | PASS |
| `S07-admins` | `/api/v1/admins` | 8/8 | 0/0 | PASS | 100% | PASS |
| `S08-secretaries` | `/api/v1/secretaries` | 8/8 | 0/0 | PASS | 85.51% | PASS |
| `S09-providers` | `/api/v1/providers` | 8/8 | 0/0 | PASS | 86.49% | PASS |
| `S10-unavailabilities` | `/api/v1/unavailabilities` | 8/8 | 1/1 | PASS | 93.16% | PASS |
| `S11-working-plan-exceptions` | `/api/v1/working_plan_exceptions` | 10/10 | 0/0 | PASS | 90.53% | PASS |
| `S12-appointments` | `/api/v1/appointments` | 9/9 | 0/0 | PASS | 86.5% | PASS |
| `S13-availabilities` | `/api/v1/availabilities` | 10/10 | 0/0 | PASS | 93.21% | PASS |

---

## 3. クォータ節約と Claude Opus 併用のための運用プレイブック

本ワークフローでは **すべてのルールと検証基盤がモデル非依存（[AGENTS.md](file:///Users/coffee-r/Documents/2_software/practice-2026/ai-workflow/AGENTS.md) + `scripts/*.sh` + `contracts/`）** になっているため、Web UI 移行フェーズ（第2段階）等でモデルを柔軟に切り替えられる：

1. **ローカル `claude` CLI についての検証結果**:
   - `~/.local/bin/claude` (2.1.333) は存在するが、実行時に課金ステータスエラー（`subscription payment is past due`）により非対話実行不可であったため、本実験では Gemini の Plan/Execute 分離＋決定論的 `.sh` オフロードでトークン消費を最小化した。
2. **Gemini 残クォータを守りつつ Opus でスケールする実践手順**:
   - **Antigravity UI の Model Selection を Claude Opus に切替**し、新規会話（または `/swarm`）を開いて以下を指示するだけで即座に次のスライスへ引き継げる：
     > 「`AGENTS.md` を読み、`contracts/slices.tsv` の次の未着手スライスを実装して `./scripts/verify-slice.sh <slice>` でパスさせてください。」
   - `/swarm` を使う場合は、`contracts/slices.tsv` の独立した複数スライス（例: 管理画面系）をそれぞれ `workspace: "share"` のワーカーに割り当て、Opus を設計/複雑スライスに、`flash` を定型テスト生成や調査に配分するとコストと速度の両方を最適化できる。
