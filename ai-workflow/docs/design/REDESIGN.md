# 設計の記録（いまの形と理由）

いまの形と、そう決めた理由だけを書く。経緯、試した案、実測の詳細は git の履歴（2026-12-19 までの版）にある。
コマンドは `docs/SCRIPTS.md`、AI の手順は `/migrate-item`。

## 基本の考え方

- 仕事はチケットにせず、契約（contracts/）と git から毎回導く（`scripts/migrate.py` の work_items、`scripts/stages.py`）。状態を持たないので、落ちても流し直せばよい。チケットの衝突も、人間が読む Markdown の増加もない。
- 人間に届くのは判断の待ち行列だけ（`/z-decide`）。判断の待ちで AI は止まらない（`proposed` のまま現行と同じ出力で進める）。
- 費用は「往復の回数 × 文脈の大きさ」で決まる（トランスクリプトで実測）。だからセッションで長い処理を待たない、出力を短くする（`check` は生き残りを1件1行）、大きなファイルを丸ごと読ませない（`next` が legacy の行の範囲を渡す）。

## 人間の入口を3つにする

- 人間が打つのは `scripts/migrate/z-status.sh`、`z-drive.sh`、`z-golden-mutate.sh` と `/z-decide` だけ。ほかは `/operate` で AI に頼む。`scripts/migrate.sh` は AI とスクリプトの部品。
- 昼はトークンと人間の時間（判断、受け入れテスト）、夜は CPU の時間（変異）に分ける。3 変異は legacy を対象にし実装を待たないので、帰る前に `z-drive` と `z-golden-mutate` を同時に裏で流せる。
- z-drive: スライスを legacy のコントローラーで明示し、その順に直列で進める。worker は1つ（worktree w1、スロット1）。先に `_shared` の仕事。変異待ちや答え待ちのスライスは飛ばす。usage limit では待たずに終わる（朝の `/z-decide` の分を残すため）。どのスライスにもないコントローラーを渡すと slice.json を作って登録する。
- 採取（数秒）は z-drive の中で流す。3 変異は実装を止めず、並行して裏で流せる。
- z-drive と z-golden-mutate は引数なしで説明だけを出す（うっかり長い処理を起こさない）。z-golden-mutate は知らない引数を断る（打ち間違いで既定のまま流さない）。
- 1件1セッション（`claude -p`）。落ちたセッションの未コミットの変更は `wip/<仕事>` に残し、同じ仕事の次のセッションに「前回の続き」として渡す（1日を超えたら捨てる）。

## 工程

1 シナリオ（AI）、2 採取（sh）、3 変異（sh、legacy）、4 実装（AI）、5 レビュー（AI、Opus）。表は `docs/SCRIPTS.md`。

- AI のセッションでは推論と長い処理を混ぜない。finish は照合と PHPUnit（cover では生き残りの流し直し）だけ。5分を超えるとプロンプトキャッシュが切れる。
- 変異は target ではなく legacy にかける（`scripts/legacy_mutate.py`、`legacy_mutants.php`）。legacy のコードを1か所ずつ壊して全シナリオを再生し、golden と違う応答になれば「殺した」と数える。pcov でどのシナリオも通らない行は流さず生き残り（`uncovered`）として出す。
- 変異用の legacy は採取用とは別の compose プロジェクト（全体用 18085、流し直し用 18086）で立て、OPcache を切る（偽の時計がほとんど進まずファイルの見直しが起きないため）。採取と干渉しないので z-drive と同時に流せる。
- 説明のない生き残りが出ると 1 シナリオが「再」になり、AI の仕事（`<slice>/cover`）でシナリオを足して殺すか、殺せないものだけ許可リストに載せる。流し直し（`check --survivors`）は生き残りだけを再生する。
- 結果の新しさはハッシュで見る。3 変異は `legacy_hash` と `scenarios_hash`、5 レビューは実装のハッシュ（`stages.impl_hash`、mutate のファイル）、照合は入力のハッシュ（`ea.input_hash`）。実装を変えても 3 変異は再にならない。
- 5 レビューは 4 実装が ✓ になったら出す。機械で拾えるもの（PHPStan + Larastan level 6、grep）は `lint` が先に拾う。
- 仕事の順: 規則の洗い出し → 判断の反映 → 規則に合わせる → シナリオ → 網羅（cover） → 4 実装の失敗 → 答えの反映 → meta → レビューの直し → レビュー（人間の答えとシナリオの網羅を先にする）。
- ゴールデンの照合は PHPUnit の中（`target/tests/Golden/GoldenScenarioTest.php`）。HTTP の照合と13スライスで同じ結果になることを確かめて置き換えた（`check --http` で旧方式）。

## 速さ（実測の要点）

- 採取1スライス約3秒、照合と PHPUnit 数秒。遅いのは計算でなく「待つ」運用だった。
- legacy の変異（S01 実測）: 全体は変異体88件（殺した66件）で約2分50秒、生き残り22件の流し直しは約50秒。pcov で通らない行を省き、流し直しは生き残りだけを再生する。
- テスト DB はスレッドごとにテンプレートから複製する（`prepare-test-db.sh`）。

## 共通コード（_shared）

- 共通のファイル（ApiQuery、認証ミドルウェア、UserAccountService など）は `contracts/slices/_shared/slice.json` の mutate に1回だけ入れ、単体テストとレビューの対象にする。
- finish は全スライスのゴールデン照合も流し、HEAD のときから落ちていたものは数えない（`golden-baseline/<sha>.json`）。

## 変異の合格: 殺すか理由を書く（allowlist）

- 割合（MSI 85%）は、契約の境界やエラーの道の穴が数件残っても通し、等価な変異体で落ちる。だから、生き残りを1件ずつシナリオで殺すか、`allowed-mutants.json` に理由を書く。
- 理由は3種類だけ: `equivalent`（どんな入力でも応答と DB が変わらない。死んだコードを含む）、`unobservable`（契約の外で観測できない: ログ、外部 API、メール、画面だけの処理）、`time`（時刻でしか分けられない。`slice.json` の `time_logic` に書き target の PHPUnit で確かめる）。どのシナリオも通らない行（`uncovered`）も同じ扱い（legacy のコードは消せないので、契約の外なら理由を書く）。
- 鍵はファイル、メソッド、変異の種類、変える前と後のコードのハッシュ（行番号は使わない）。
- 穴を「等価」と書いて逃げる危険への対策: 理由を3種類に絞る、許可が変異体の15%を超えたら status で知らせる、差分で人間が読める。
- 決め方は `contracts/policies.json` の `mutation_gate`（`scripts/mutation_gate.py`）。

## 時刻

- legacy の「今」は clock.env の日時から始まり、読むたびに 100ns 進む（`FAKETIME="@<日時> i0.0000001"`）。止めると PHP の `uniqid()` が永久に待ち、採取が全部止まった。
- シナリオごとに legacy の時刻を変える案は全部やめた（毎回読み直すと遅い、Apache の再起動で固まる、読み直しで実時刻が漏れる）。legacy に Carbon はなく、PHP の中で差し替えても `new DateTime()` を覆えない。
- だから時間帯や期間の境界は target の PHPUnit（`freezeClock($at)`）で確かめる。期待値は legacy のコードを読んで決めるので、ゴールデンほどの保証はない。手順は `/migrate-item`。
- legacy の回数制限（120秒に100回）は偽の時刻で数えるので期限が切れない。`bootstrap.sh legacy` のたびに記録を消す。1スライスのシナリオは100回まで。

## 保護ファイルと提案

- 書き手でなく「変えるのに人間の承認が要るか」で分ける。一覧は `contracts/policies.json` の `protected`。
- 取り込み（`loop.py integrate`、`scripts/proposals.py`）は、worker のコミットを plumbing で2つに分ける: 保護ファイルだけの提案（`refs/heads/proposal/<sha7>`）と残り。残りは取り込み、提案は `/z-decide` で a（cherry-pick）か b（捨てて patch-id を覚える）。仕事は止まらない。
- 主ツリーで直接コミットしたもの（人間、判断の記録）はこの仕組みを通らない。止めるのは worker の取り込みだけ。
- 主ツリーの index を触るもの（取り込み、判断の記録、主ツリーで流した finish）は同じロック（integrate.lock）の下で動く。

## ガイドラインが変わったとき

- 影響を洗い出して該当だけ直す（全部作り直さない。過去の判断の反映と足したテストを捨てることになり、規則と関係ないところまで壊す）。
- 規則の版は DEV_GUIDELINE と方針（POL-*）のハッシュ12桁。slice.json の `rules_version` と違えば `_shared/rules-<版>`（1セッションで全スライスの影響を決める）、影響ありのスライスは `rules_impact` を書いて `<slice>/rules-<版>` で直す。出力が変わるなら `proposed` と `rule` を書き、/z-decide は同じ規則のものをまとめて聞く。
- AGENTS.md と docs/reference は版に入れない（出力の規則でないか、人間が判断する前提の資料）。
- grep で検査できる規則は lint に足すのが次の一歩（まだ一部）。

## 人間の判断の矛盾

- 集めるのは機械（`rules ledger`）、矛盾かどうかは AI（`/audit-rules`）、どちらを正にするかは人間。同じ言葉が違う範囲を指すことが多く（「Laravel 標準」がステータスだけか本文もか）、正規表現では判断できないため。
- 申し送りの選択肢に「共存（範囲で分ける）」を必ず入れる。

## モデルの段

- 仕事の種類は sh が知っているので、モデルとエフォートは推論なしで決める（`migrate.py` の `LADDER` と `START_RUNG`）。段は sonnet/medium → opus/high → fable/xhigh。
- 機械的な仕事（採用の反映など）は下から、legacy を読んで考える仕事（失敗、シナリオ）は中から、共通コードは上から。通らないたびに1段上げ（`attempts/`）、上まで通らなければ「人間の番」。
- `--max-budget-usd` で1試行の上限。見直しは `migrate.sh usage` の通過率とトークンで。

## legacy の地図

- `scripts/legacy_index.php`（nikic/php-parser）が関数ごとにファイル、行の範囲、呼び出しを出し、`scan_legacy.py` が呼び出し先を解決する。`next` の「現行」の行と `where` が使う。
- 効くのは大きなコントローラーやライブラリの一部だけを使うスライス（S12、S13、S15 で読む行が 1/2〜1/5）。範囲だけを読ませたセッションが S15 の7シナリオの応答を全部当てた。
- たどれないもの: CodeIgniter 本体、config/、定数、言語ファイル、初期データ、ビューの中の PHP、JS、ルーティング。

## まだないもの

- 画面のスライス。比べるのは見た目でなく情報と操作（DEV_GUIDELINE）。案: legacy を Playwright で操作して画面の契約（項目、入力、送るリクエスト）を採取し、target の薄い E2E で同じ項目とリクエストを確かめる。どこまで寄せるかは最初に2画面を試作して方針にする。受け入れテストは6番目の工程として足す。
- 大きな現場: 判断の件数が増えるので方針にする割合を上げる。印とロックを git の ref に移せば複数の機械で使える。Oracle は `docs/design/ORACLE.md`。
