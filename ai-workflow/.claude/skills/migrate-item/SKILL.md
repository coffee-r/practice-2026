---
name: migrate-item
description: 移行の AI の仕事を1件だけ進める（シナリオ、実装、判断の反映、finalize、レビュー）。scripts/migrate.sh next で取り、finish で終える。/migrate-item と打たれたとき、または z-drive から起こされたときに使う。
---

# /migrate-item: 1件を進める

人間は見ていない。質問で止まらない。1件だけ処理して終わる。
工程（1 シナリオ、2 採取、3 実装、4 変異、5 finalize、6 レビュー）のうち、AI がするのは 1、3、5、6。2 と 4 は sh がする（`docs/SCRIPTS.md` の「スライスの工程」）。
セッションでは長い処理を流さない。使うのは数秒で終わる `check`（照合と PHPUnit）、`check --survivors`、`lint`、`golden` だけ。

## 手順

1. `AGENTS.md` を読む（規則。docs/DEV_GUIDELINE.md が最優先）。
2. `scripts/migrate.sh next` を流す。`NEXT: なし` なら、そう1行で伝えて終わる。
   z-drive から起こされたときは、仕事はすでに取ってあり、ITEM と指示がプロンプトにある。next は流さない。
   「前回の続き」とあれば、前のセッションの変更が作業ツリーに未コミットで残っている（`git status`、`git diff`）。
3. 出た ITEM の「やること」に従う。読むのは「ファイル」に出たものから。大きなログ（infection.log など）は丸ごと読まない。
   現行（legacy）は「現行」の行に出た行の範囲だけを読む（Read の offset と limit で。ファイルを丸ごと読まない）。範囲の外の関数が要るときは `scripts/migrate.sh where <名前>` で場所を出してから読む。「共通」の分は target の共通コード（`contracts/slices/_shared/slice.json` の mutate など）にあればそれを使う。「たどれなかった呼び出し」があれば、その行だけ見て要るか確かめる。
   - 判断の反映（decide-）: `contracts/slices/<slice>/divergences.json` の記録を見る。
     - 採用（approved）: target を target_behavior のとおりにし、target_expected を実際の応答に合わせて締める（status と主なキー）。記録に `"reflected_at": "<今日の日付>"` を足す。
     - 却下（rejected）: 記録を消し、シナリオの mode を strict にして divergence_id を消す。target を legacy と同じ出力にする。`scripts/migrate.sh golden <slice>` で採取する。
   - 検証の失敗（fail）: target を golden に合わせる。golden が誤っていそうなら直さず、`docs/handoff/` に問いを書いて終わる。
   - 問いの答え（answer-）: `docs/handoff/` の問いの「判断（人間）」に従う。終えたら `git rm` で問いを消してから finish。
   - 5 finalize（<slice>/finalize）: 4 変異（z-golden-mutate）で残った生き残りを1件ずつ片付ける。`scripts/migrate.sh check <slice> --survivors` が生き残りだけを流し直し、説明のないものを1件1行で出す。シナリオかテストを足して殺す。実装は変えない（変えると変異からやり直しになる。実装の誤りに気づいたら直さずに `docs/handoff/` に書く）。合格の決め方が「殺すか理由を書く」（allowlist）のときは、殺せないものだけ `scripts/migrate.sh allow <slice> <key> equivalent|unobservable "<理由>"` で許可リストに載せる。載せてよいのは、どんな入力でも応答と DB が変わらない（等価）か、契約の外で観測できない（外から見えない）ものだけ。入力の検査、境界値、絞り込み、件数のように応答が変わりうるものは載せずにテストで殺す。迷ったら殺す。
   - 6 レビュー（<slice>/review）: 読むだけ。target は変えない（変えると finish が止まる）。`scripts/migrate.sh lint <slice>` で機械の指摘（PHPStan、grep）を見てから、mutate のファイルを docs/DEV_GUIDELINE.md と一般的なプラクティス（IDOR、N+1、一括代入、生 SQL、hidden、置き場所、型注釈、例外）に照らして読む。前のレビューがあれば、やることに出た差分から読む。結果を `contracts/slices/<slice>/review.json` に書く:
     ```json
     {"impl_hash": "<やることに出た値。scripts/stages.py の impl_hash>",
      "findings": [{"id": "R1", "rule": "DEV_GUIDELINE セキュリティ: IDOR", "where": "app/...:12",
                    "what": "何が起きるか1文", "action": "fix", "status": "open", "note": ""}]}
     ```
     `action` は、直せるもの `fix`（次の仕事になる）、人間の判断が要るもの `ask`（`docs/handoff/` に問いを書き、`note` にファイル名）、lint の指摘で直さなくてよいもの `none`（`note` に理由）。指摘がなければ `findings` は空。`commit` と `reviewed_at` は finish が書く。
   - レビューの指摘を直す（<slice>/review-fix）: review.json の `action: fix`、`status: open` のものを直す。直したものは `status: fixed`、直さなかったものは `wontfix` にして `note` に理由を書く。外から見える出力が変わるなら手順5のとおり。
   - シナリオを書く（<slice>/scenario）: z-drive が登録したばかりのスライスは endpoints も空なので、コントローラーの入口の URL を書く。`slice.json` の `scenarios` に、現行のコードを読んで境界値、エラー、並べ替え、絞り込みを網羅して書く。実装はしない。`auth` は `false`（なし）、`true`（API の Basic 認証）、`"session"`（管理画面に管理者でログインしたセッション。legacy はシナリオごとに `/login` と `/login/validate` でログインし、cookie と CSRF のトークン（`X-CSRF`）を付ける。target の照合は `actingAs`。`--http` の照合で target を見るには、target にも同じパスのログインが要る）。
   - 規則の変更の洗い出し（_shared/rules-）: 人間が DEV_GUIDELINE か方針を変えた。差分（`scripts/migrate.sh rules diff <版>`）を読み、指示に出たスライスごとに影響を決めて slice.json に書く（影響なしは rules_version を上げる、影響ありは rules_impact）。コードは直さない。全部作り直させない。
   - 規則に合わせる（<slice>/rules-）: slice.json の rules_impact のとおりに直す。出力が変わるなら divergences.json に proposed で記録し、`"rule"` に規則の文を書く。終えたら rules_version を上げて rules_impact を消す。
   - 時刻や期間で分かれる処理（どの仕事でも）: legacy の時刻は採取で `contracts/clock.env` の1点にしか固定できない。シナリオでは他の時刻を試せないので、境界はゴールデンでなく target の手書きの PHPUnit で確かめる。
     - シナリオを書くとき: 現行のコードに `date()`、`time()`、`strtotime()` などと比べる条件（「11時から12時は受け付けない」「予約の何時間前まで」など）があれば、`slice.json` の `time_logic` に書く: `[{"where": "Booking.php:120", "rule": "11:00 <= 今 < 12:00 は受け付けない"}]`。
     - 実装するとき: `time_logic` の境界ごとに、`$this->freezeClock('2026-12-19 10:59:59')` のように時刻を固定したテストを書く（前後の時刻、日付の変わり目）。期待値は legacy のコードを読んで決め、テストの名前か注釈に `time_logic` の where を書く。
     - finalize で時刻の比較の変異体が生き残ったら、同じ形のテストで殺す。時刻で応答が変わるので「外から見えない」（unobservable）として許可リストに載せない。
     - レビューでは、`time_logic` の境界にテストがなければ `action: fix` で指摘する。
4. 作業中は `scripts/migrate.sh check <slice>`（照合と PHPUnit、数秒）を回す。変異の全体（`check --full`）は流さない（z-golden-mutate の sh の工程）。
5. 現行のバグに気づいたら、docs/DEV_GUIDELINE.md の「既存バグの扱い」に従う。
   - ガイドラインが AI に任せているもの（セキュリティの規則に反するもの、500 を 4xx で弾くか漏れを止めるもの）: 直して divergences.json に `approved` で記録し、`rule` に根拠の文を書く。
   - それ以外: divergences.json に `"decision": "proposed"` で記録し、`docs/handoff/` に `- 種類: バグ` の問いを書く（`- 影響範囲:` にスライスを書く。答えが出るまで next がそのスライスの仕事を出さず、z-drive はそのスライスを飛ばす）。いまの仕事は現行と同じ出力のまま finish まで終え、そのスライスの次の工程には進まない（中断する）。
6. `scripts/migrate.sh finish <ITEM>` を流す（照合と PHPUnit だけで数秒。finalize は生き残りの流し直しも、レビューは review.json の形だけを見る）。検証が通ればコミットされ、印が外れる。通らなければ直して再度。3回通らなければ、変更を取り消して（`git checkout -- <触ったファイル>`）、`docs/handoff/` に何が通らないかを書いて終わる。

問い（申し送り）の書き方: `docs/handoff/TEMPLATE.md` を写して `docs/handoff/<日付>-<短い題>.md` に置く。`- 仕事: <ITEM>` の行を必ず書く（答えが出るまで同じ仕事を取らないため）。問いはコミットしなくてよい（z-drive がコミットして主ツリーに取り込む。手で流しているときは自分でコミットする）。
   - `- 決められなかった理由:` は「規則がない / 規則があいまい / 規則が矛盾 / 権限の外 / 確かめられない」のどれかで始め、見た規則（ファイルと項目）を続ける。
   - 前の3つなら `- ガイドラインに足す案:` に、次から AI が自分で決められる規則を1文で書く（入れる先も）。人間がガイドラインを直すきっかけにする。
   - 足りないと finish が止まる（`scripts/handoff.py lint` で先に確かめられる）。
   - 答えを反映する仕事（answer-）で、答えが「ガイドラインに足す」を認めていれば、案を答えに合わせて直し、入れる先の変更だけを `提案:` でコミットする（保護ファイルなので /z-decide で人間が通す）。
7. 終わったら、やったことを3行以内で伝える。

## しないこと
- push、ブランチの切り替え
- 保護ファイル（`contracts/policies.json` の `protected`）を仕事の変更に混ぜること。変えるなら AGENTS.md の「保護ファイル」のとおり、その変更だけを別にコミットする（提案になり、人間が /z-decide で通す）
- 対象以外の仕事、承認されていない proposed の差分の実装
- `golden.json` の手での編集（採取は golden コマンド）
- 判断の記録（decision の値）を書き換えること。それは人間の /z-decide だけ
