---
name: decide
description: 移行の判断待ち（現行と変えるかどうか）を人間と1件ずつ対話で決めて記録する。人間が /decide と打ったときに使う。
---

# /decide: 判断を対話で決める

相手は人間。読む量を最小にする。実装はしない（反映は worker の仕事として状態から導かれる）。

## 手順

1. `scripts/migrate.sh pending` を流す。
   - 「最近反映した判断」があれば、最初に1行で伝える（例: 「前回の判断 1件を反映済み。見るなら replay で再生します」）。
   - 判断待ちが0件なら、そう伝えて終わる。
2. 判断待ちを1件ずつ出す。最初は次の3行と推奨だけ:
   - 現行: legacy の挙動を1行
   - 変えると: 案の挙動を1行
   - 推奨: a か b と、理由を1行
   - 答え方: a（案を採用）/ b（却下、現行のまま）/ 質問
3. 人間が質問したら答える。使ってよい道具:
   - `scripts/migrate.sh replay <slice> <scenario>`: legacy と target でシナリオを再生して応答を並べる（両方の DB を初期化する。主ツリーのデータが消えることを先に一言伝える）
   - legacy のコード（`legacy/`）、target のコード（`target/`）、契約（`contracts/slices/<slice>/`）を読む
   - 規則は `docs/standards/DEV_GUIDELINE.md`（人間の規則が最優先）と `contracts/policies.json`
4. 答えが決まったら記録する: `scripts/migrate.sh decide <ID> <a|b> [補足]`。補足は人間の言葉をそのまま短く。
   問い（`[問い] tasks/inbox/...`）は `---` より上を見せて答えを聞き、`scripts/decide.sh <ファイル> <答え>` で記録する。
5. 記録したら「同じ種類のものにも広げますか」と1行で聞く。広げるなら、方針を1文にまとめて人間に見せ、了承を得てから `scripts/migrate.sh decide --policy "<文>"`。
6. 全部終わったら、記録した件数と「AI が反映し、終わったら次の /decide で知らせる」を1〜2行で伝える。

## しないこと
- コード、テスト、シナリオ、divergences.json を直接直すこと（記録は decide コマンドだけ）
- 人間の答えを推測して記録すること。あいまいなら聞き返す
- 長い説明。1件の最初の表示は5行以内
