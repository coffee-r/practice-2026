シナリオの形（slice.json の scenarios の1件。採取も照合も並びの順に同じ DB で流すので、前のシナリオの書き込みは後ろに効く）:
`{"name": "<英小文字と_>", "method": "POST", "path": "/account/save", "auth": "session", "body": {...} または null, "mode": "strict"}`。
body は JSON で送る（Content-Type: application/json、Accept: application/json）。現行と変える違いは mode を "diverged" にして "divergence_id" を付ける。
auth: false（なし）、true（API の Basic 認証 administrator）、"session"（管理者でログイン。GET /login と POST /login/validate で cookie を受け、X-CSRF / X-XSRF-TOKEN を付ける。target の照合は actingAs）、"session:<ログイン名>"（仮想データの利用者でログイン）、"csrf"（ログインせず GET /login で受けた CSRF のトークンだけ付ける。パスワード再設定などログイン前の POST や、require_captcha を 1 にしてログインできないとき）。cookie はシナリオごとに取り直す。
slice.json のほかの欄: volatile_fields（照合で値を比べない項目）、time_logic（時刻で分かれる条件の場所）、seeds（仮想データ）、legacy_entries（入口のアクション）。送り方の中身は scripts/ea.py の http_call（読まなくてよい）。
