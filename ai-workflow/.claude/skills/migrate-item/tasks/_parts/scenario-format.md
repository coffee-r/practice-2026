シナリオの形（slice.json の scenarios の1件。採取も照合も並びの順に同じ DB で流すので、前のシナリオの書き込みは後ろに効く）:
`{"name": "<英小文字と_>", "method": "POST", "path": "/account/save", "auth": "session", "body": {...} または null, "mode": "strict"}`。
body は JSON で送る（Content-Type: application/json、Accept: application/json）。現行と変える違いは mode を "diverged" にして "divergence_id" を付ける。
auth: false（なし）、true（API の Basic 認証 administrator）、"session"（管理者でログイン。GET /login と POST /login/validate で cookie を受け、X-CSRF / X-XSRF-TOKEN を付ける。target の照合は actingAs）、"session:<ログイン名>"（仮想データの利用者でログイン）、"csrf"（ログインせず GET /login で受けた CSRF のトークンだけ付ける。パスワード再設定などログイン前の POST や、require_captcha を 1 にしてログインできないとき。ログインしていない POST の権限を試すときも "csrf" にする。false だと CSRF の 403 で止まり、権限の判定まで届かない）。cookie はシナリオごとに取り直し、legacy のキャッシュもシナリオの前ごとに消す。
連番の id や作成日時が本文に出るなら、作る順に左右されないように並べる（並べ替えの指定か、volatile_fields に足す）。
cache（任意）: `"cache": {"customer-token-<32桁>": 1}` のように書くと、そのシナリオを送る直前に legacy のファイルキャッシュと target のキャッシュへ同じキーで入れる（キャッシュはシナリオごとに消えるので、別の画面がキャッシュに入れた値を読む経路はこれで状態を作る。キーは英数字と _ . - だけ）。
slice.json のほかの欄: volatile_fields（照合で値を比べない項目）、time_logic（時刻で分かれる条件。`[{"where": "<ファイル>:<行>", "rule": "<条件>"}]`）、seeds（仮想データ）、legacy_entries（入口のアクション）。送り方の中身は scripts/ea.py の http_call（読まなくてよい）。
