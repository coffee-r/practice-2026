---
name: migrate-item
description: 移行の AI の仕事を1件だけ進める（シナリオ、網羅、実装、判断の反映、レビュー）。scripts/migrate.sh next で取り、finish で終える。/migrate-item と打たれたとき、または z-drive から起こされたときに使う。
---

# /migrate-item: 1件を進める

人間は見ていない。質問で止まらず、1件だけ処理して終わる。AI の工程は 1 シナリオ（網羅を含む）、4 実装、5 レビュー（2 採取と 3 変異は sh）。
セッションで流すのは数秒〜1分程度の `check`、`check --survivors`（一覧表示のみ）、`lint`、`golden` だけ。`check --recheck` と `check --full` は流さない（`z-golden-mutate` に任せる）。

## 手順

1. `AGENTS.md` を読む（docs/GUIDELINES.md が最優先）。
2. `scripts/migrate.sh next` を流す。`NEXT: なし` なら1行で伝えて終わる。z-drive から起こされたときは ITEM と指示がプロンプトにあるので next は流さない。「前回の続き」とあれば前のセッションの変更が未コミットで残っている（`git status`、`git diff`）。
3. ITEM の「やること」に従う。読むのは「ファイル」に出たものから。大きなログは丸ごと読まない。
   legacy は「現行」の行の範囲だけを Read の offset と limit で読む。範囲の外は `scripts/migrate.sh where <名前>` で場所を出してから読む。「共通」の分は target の共通コード（`data/contracts/slices/_shared/slice.json` の mutate）にあればそれを使う。「たどれなかった呼び出し」はその行だけ見て要るか確かめる。
4. 作業中は `scripts/migrate.sh check <slice>` を回す。
5. 現行のバグに気づいたら GUIDELINES の「既存バグの扱い」に従う。
   - 照合の対象外のルール（`data/contracts/golden-exemptions.json` の GR-*。500 を 4xx で弾く、エラー本文を Laravel の既定や POL-002 の形にする、CSRF の 419）に当たる違い: シナリオは strict のまま target を直すだけで、divergences.json には書かない。照合が「対象外（GR-xx）」として通す。ルールは人間が決めるので、AI は足さない。
   - それ以外で AI に任されているもの（セキュリティの規則に反するなど）: 直して divergences.json に `approved` で記録し、`rule` に根拠の文を書く。
   - それ以外: divergences.json に `proposed` で記録し、`- 種類: バグ` の問いを書く（`- 影響範囲:` にスライス。答えまでそのスライスの仕事は出ない）。いまの仕事は現行と同じ出力のまま finish まで終え、次の工程には進まない。
6. `scripts/migrate.sh finish <ITEM>` を流す。通ればコミットされる。3回通らなければ `git checkout -- <触ったファイル>` で戻し、何が通らないかを `docs/handoff/` に書いて終わる。
7. やったことを3行以内で伝える。

## 仕事の種類

- 判断の反映（decide-）: divergences.json の記録を見る。
  - 採用（approved）: target を target_behavior のとおりにし、target_expected を実際の応答に合わせて締める（status と主なキー）。記録に `"reflected_at": "<今日>"` を足す。
  - 却下（rejected）: 記録を消し、シナリオを strict に戻して divergence_id を消す。target を legacy と同じ出力にし、`scripts/migrate.sh golden <slice>` で採取する。
- 検証の失敗（fail）: target を golden に合わせる。golden が誤っていそうなら直さず問いを書いて終わる。
- 問いの答え（answer-）: 問いの「判断（人間）」に従う。終えたら `git rm` で問いを消してから finish。答えが「ガイドラインに足す」を認めていれば、案を答えに合わせて `docs/GUIDELINES.md` に反映する。
- シナリオ（<slice>/scenario）: 実装はしない。登録したばかりのスライスは endpoints も空なので入口の URL を書く。`scenarios` に、現行のコードを読んで境界値、エラー、並べ替え、絞り込みを網羅する。`auth` は `false`、`true`（API の Basic 認証）、`"session"`（管理者でログインしたセッション。legacy はシナリオごとに `/login` と `/login/validate` でログインし cookie と `X-CSRF` を付ける。target の照合は `actingAs`。`--http` で照合するなら target にも同じパスのログインが要る）。
- 1 シナリオの網羅（<slice>/cover）: `check <slice> --survivors` が保存済みの説明のない legacy の変異の生き残りを1件1行で出す（流し直さない。`ESCAPED`: その行は通るが壊しても応答が golden と同じ、`UNCOVERED`: どのシナリオもその行を通らない）。legacy のその行を読み、違いが応答か DB に出る入力のシナリオを `slice.json` に足して殺す。target は変えない（足したシナリオで照合が落ちれば、次の仕事で実装を直す）。殺せないものだけ `scripts/migrate.sh allow <slice> <key>|<file>::<method> equivalent|unobservable|time "<理由>"`。載せてよいのは、どんな入力でも応答と DB が変わらない（`equivalent`、死んだコードを含む）、契約の外で観測できない（`unobservable`: ログ、外部 API、メール、画面だけの処理）、時刻でしか分けられない（`time`: `time_logic` に書き target の PHPUnit で確かめる）ものだけ。入力の検査、境界値、絞り込み、件数は載せずに殺す。迷ったらシナリオで殺す。シナリオを足したら `scripts/migrate.sh golden <slice>` で採取してから `finish` する（生き残りの流し直しはセッション内で回さず、`z-golden-mutate` に任せる）。
- 5 レビュー（<slice>/review）: 読むだけで target は変えない（変えると finish が止まる）。`lint <slice>` を見てから、mutate のファイルを GUIDELINES と一般的なプラクティス（IDOR、N+1、一括代入、生 SQL、hidden、置き場所、型注釈、例外）に照らして読む。前のレビューがあれば差分から読む。結果を `data/contracts/slices/<slice>/review.json` に書く（`commit` と `reviewed_at` は finish が書く）:
  ```json
  {"impl_hash": "<やることに出た値>",
   "findings": [{"id": "R1", "rule": "GUIDELINES セキュリティ: IDOR", "where": "app/...:12",
                 "what": "何が起きるか1文", "action": "fix", "status": "open", "note": ""}]}
  ```
  `action`: 直せるもの `fix`、人間の判断が要るもの `ask`（問いを書き `note` にファイル名）、lint の指摘で直さなくてよいもの `none`（`note` に理由）。指摘がなければ `findings` は空。
- レビューの直し（<slice>/review-fix）: `action: fix`、`status: open` を直して `fixed` に。直さないものは `wontfix` と `note` に理由。出力が変わるなら手順5。
- 規則の洗い出し（_shared/rules-）: `scripts/migrate.sh rules diff <版>` を読み、指示に出たスライスごとに、影響なしは rules_version を上げ、影響ありは rules_impact を書く。コードは直さない。
- 規則に合わせる（<slice>/rules-）: rules_impact のとおりに直す。出力が変わるなら divergences.json に proposed と `rule`。終えたら rules_version を上げて rules_impact を消す。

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
