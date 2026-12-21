---
name: migrate-item
description: 移行の AI の仕事を1件だけ進める（シナリオ、網羅、実装、判断の反映、レビュー、最適化）。scripts/migrate.sh next で取り、finish で終える。/migrate-item と打たれたとき、または z-drive から起こされたときに使う。
---

# /migrate-item: 1件を進める

人間は見ていない。質問で止まらず、1件だけ処理して終わる。AI の工程は 1 シナリオ、4 網羅、5 実装、6 レビュー、7 最適化（2 採取と 3 変異は sh）。
セッションで流すのは数秒〜1分程度の `check`、`check --survivors`（一覧表示のみ）、`lint`、`golden` だけ。`check --recheck` と `check --full` は流さない（`z-golden-mutate` に任せる）。

## 手順

1. `AGENTS.md` を読む（docs/GUIDELINES.md が最優先）。
2. `scripts/migrate.sh next` を流す。`NEXT: なし` なら1行で伝えて終わる。z-drive から起こされたときは ITEM と指示がプロンプトにあるので next は流さない。「前回の続き」とあれば前のセッションの変更が未コミットで残っている（`git status`、`git diff`）。
3. ITEM の「やること」に従う。読むのは「ファイル」に出たものから。大きなログは丸ごと読まない。slice.json と golden.json も丸ごと読まず、`scripts/migrate.sh scenarios <slice>`（1件1行）と `scenarios <slice> <名前>`（そのシナリオと golden の要約）で見る。`scripts/` は、使い方なら `scripts/migrate.sh help --all`、finish が止まった理由ならその出力で足りる。中を読むのはスクリプトを直す仕事か、出力で原因が分からないときだけで、`grep -n 'def <名前>'` で場所を出して範囲だけ読む。
   legacy は「現行」の行の範囲だけを Read の offset と limit で読む。範囲の外は `scripts/migrate.sh where <名前>` で場所を出してから読む。「共通」の分は target の共通コード（`data/contracts/slices/_shared/slice.json` の mutate）にあればそれを使う。「たどれなかった呼び出し」はその行だけ見て要るか確かめる。
4. 作業中は `scripts/migrate.sh check <slice>` を回す。
5. 現行のバグに気づいたら GUIDELINES の「既存バグの扱い」に従う。
   - GUIDELINES で AI に任されている違い（500 を 4xx で弾く、エラー本文を Laravel の既定や POL-002 の形にする、CSRF の 419、セキュリティの規則に反する挙動など）: 直して divergences.json に `approved` で記録し、`rule` に根拠の文を書き、シナリオを diverged にする。
   - それ以外: divergences.json に `proposed` で記録し、`- 種類: バグ` の問いを書く（`- 影響範囲:` にスライス。答えまでそのスライスの仕事は出ない）。いまの仕事は現行と同じ出力のまま finish まで終え、次の工程には進まない。
6. `scripts/migrate.sh finish <ITEM>` を流す。通ればコミットされる（本文に残すことは `--note "<本文>"`）。3回通らなければ `git checkout -- <触ったファイル>` で戻し、何が通らないかを `docs/handoff/` に書いて終わる。
7. やったことを3行以内で伝える。

## 仕事の種類

仕事ごとの具体的な指示は `.claude/skills/migrate-item/tasks/<種類>.md` にあり、`scripts/migrate.sh next` が「やること」として展開する。

- `decide-approved.md` / `decide-rejected.md`: 差分の判断の反映
- `scenario.md`: シナリオの作成とゴールデン採取
- `cover.md`: 未検出ミュータントをカバーするシナリオの追加
- `fail.md`: 照合・PHPUnit の失敗修正（`_shared` の `global` も同じファイルを使う）
- `answer.md`: 確認事項（handoff）への回答の反映。反映先で中身が変わる（`answer-impl.md` / `answer-scenario.md`: スライスごとの差し戻し、`answer-once.md`: `_shared` で1回）
- `meta.md`: `slice.json` の `mutate` と `tests` の記入
- `review.md` / `review-fix.md`: コードレビューと指摘の修正
- `optimize.md`: セッション群のトークン効率の振り返りと改善提案の申し送り作成
- `rescue.md`: 取り込みで衝突したコミットの付け直し
- `rules.md` / `rules-conform.md`: ルール変更の影響洗い出しと反映

## 時刻や期間で分かれる処理

legacy の時刻は `data/contracts/clock.env` の1点にしか固定できないので、境界はゴールデンでなく target の手書きの PHPUnit で確かめる。
- シナリオ: `date()`、`time()`、`strtotime()` などと比べる条件があれば `slice.json` の `time_logic` に書く: `[{"where": "Booking.php:120", "rule": "11:00 <= 今 < 12:00 は受け付けない"}]`。
- 実装: 境界ごとに `$this->freezeClock('2026-12-19 10:59:59')` で前後の時刻と日付の変わり目のテストを書く。期待値は legacy のコードを読んで決め、テストの名前か注釈に where を書く。
- 網羅（cover）: 時刻の比較の変異体は `time` で許可リストに載せ、`slice.json` の `time_logic` に書く（`unobservable` にしない）。
- レビュー: 境界にテストがなければ `action: fix`。

## 問い（申し送り）の書き方

`docs/handoff/TEMPLATE.md` を写して `docs/handoff/<日付>-<短い題>.md` に置く。足りないと finish が止まる（`scripts/handoff.py lint` で確かめられる）。
- `- 仕事: <ITEM>` を必ず書く（答えまで同じ仕事を取らない）。
- `- 決められなかった理由:` は「規則がない / 規則があいまい / 規則が矛盾 / 権限の外 / 確かめられない」で始め、見た規則（ファイルと項目）を続ける。前の3つなら `- ガイドラインに足す案:` に次から AI が決められる1文と入れる先を書く。
- コミットは z-drive がする。手で流しているときは自分でコミットする。

## しないこと

- push、ブランチの切り替え
- 対象以外の仕事、承認されていない proposed の差分の実装
- `golden.json` の手での編集、判断の記録（decision の値）の書き換え
