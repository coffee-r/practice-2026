# ワークフローの評価: Booking 系4コントローラーの移植（2026-12-20）

人間役を Claude が1人で務め、docs/SCRIPTS.md と /operate だけを頼りに、Booking.php、Booking_cancellation.php、Booking_confirmation.php、Booking_settings.php の移植を試した記録です。AI のセッション（claude -p）はこの環境ではログインできないため、CLAUDE_BIN を差し替えて、.claude/settings.json の許可を真似た Opus のエージェントで代わりに流しました。

## 結果

| スライス | 1 シナリオ | 2 採取 | 3 変異 | 4 実装 |
|---|---|---|---|---|
| S20 予約の取り消し | 33件 | ✓ | 283体: 殺した125、許可158（56%） | ✓ 照合 strict 12/12、PHPUnit 26件 |
| S21 予約の確認画面 | 31件 | ✓ | 30体: 殺した7、説明なし23 | 未着手 |
| S22 予約の設定 | 58件+1 | ✓ | 50体: 殺した18、説明なし32 | 未着手 |
| S23 予約画面と登録（手で作成） | 77件 | ✓ | 40分たっても終わらず | 未着手 |
| S15（既存、空き時間） | - | - | 301体: 殺した95、説明なし206 | - |

- AI のセッションは12回（重複して取られた1回は止めた）。どれも finish が1回目で通った。1回あたり 1〜10分、18万〜32万トークン。
- 5 レビューまで進んだスライスはない。03:45 に z-drive を止めた。

## 人間の手作業

1. 初回の準備: legacy のソースと config.php、target の .env と composer install、Docker イメージ、rsync。どれも文書に手順がない（約1時間）。
2. `./z-drive --slices=Booking.php` は既存の S15 にしか結びつかない。index、register、reschedule の分は S23 として slice.json を手で作った（legacy_entries の書き方は文書にない）。
3. 判断6件に /z-decide で回答（下の「仮の判断」）。問いの質は良く、理由、選択肢、おすすめ、規則への追記案がそろっていた。
4. 共有のキャッシュ（legacy/storage/cache/cancellation_attempts_*）を手で消した。
5. 答えで GUIDELINES.md と scripts/ が変わる仕事は finish がコミットしないため、手でコミットした。

## 見つかった問題（重い順）

1. data/contracts/golden-exemptions.json がない。SKILL、SCRIPTS、プロンプトはこのファイルを前提にしている（500 を 4xx で弾く、エラー本文、419）。S20 の実装では、AI がその代わりに DIV-S20-03〜05 を approved で書いて通した。
2. 答えがスクリプトに入らない。S20 の答え A（cancellation_attempts_* も消す）は GUIDELINES に1行足しただけで、capture_golden.py、legacy_mutate.py、bootstrap.sh は変わっていない。変異の再生が回数制限に当たり、S20 で殺した125体の多くは見かけだけの可能性がある（AI 自身の指摘）。
3. 共通の仕事の重複: w2 が _shared/rules を終えて claim を外してから取り込むまでの約80秒に、w1 が同じ仕事を取った（loop.py の run_shared）。
4. 変異の許可が多い: S20 は許可56%（目安15%）。理由は正直に書かれていた（CalDAV と Google の同期、通知メール、ログが unobservable）が、シナリオで殺す努力はしていない。外部への送信を観測できない限り、予約系は許可が増え続ける。
5. S23 の where は5060行（register が通知と同期まで引き込む）。変異も終わらない。1スライスが大きすぎる。
6. 規則に1行足すたびに、23スライス全部の洗い出しが走る（今回2回、各7〜10分）。
7. allowlist に grep がない。ほぼ全セッションがパイプや git grep で許可の外に出た（全員が正直に申告）。
8. 文書のずれ: AGENTS.md の scripts/migrate/z-golden-mutate.sh と contracts/clock.env、docs/reference/README の inputs/、AGENTS.md の slot.sh up が allowlist にない。

## 仮の判断（このブランチだけ。main には入れていない）

- S20: 答え A。予約の取り消し回数の記録（cancellation_attempts_*）もシナリオごとに消す。GUIDELINES に追記。
- S21: 答え A。リダイレクトはたどらず、ステータスと Location を照合する。GUIDELINES と ea.py を変更。
- S22: 答え B。名前の大文字小文字が違っても既存の設定は書き換えない（追記なし）。反映の仕事は停止時点で未処理。
- S23: 答え B。ログインのない公開画面から、既存の利用者のレコードを書き換えない。GUIDELINES のセキュリティに追記。
- DIV-S22-01 と DIV-S23-02: 採用。
- 手作業: S23 の slice.json の作成、キャッシュの削除。

## 改善の提案（おすすめ順）

1. golden-exemptions.json を戻すか、関係する文書とプロンプトから外す。
2. 答えがスクリプトの変更を伴うときは、answer の仕事で scripts/ と GUIDELINES.md まで直してコミットするよう、finish の対象に入れる。
3. loop.py で、共通の仕事の claim を取り込みのあとに外す。
4. `z-drive --slices=<legacy ファイル>` で、既存スライスに入っていない入口を新しいスライスとして登録する。少なくとも SCRIPTS.md に legacy_entries の書き方を載せる。
5. 初回の準備の手順を SCRIPTS.md に足す（legacy、.env、composer、イメージ、rsync）。
6. 外部送信（メール、CalDAV、Google）を記録するスタブを legacy 側に入れ、unobservable を観測できるようにする。
7. allowlist に grep（または Grep ツール）を入れる。
8. Booking.php の register のような大きい入口は、where の行数を見て分ける目安を作る。
