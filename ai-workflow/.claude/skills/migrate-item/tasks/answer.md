{{handoff_path}} の問いと答え（「判断（人間）」の欄）に従って作業する。
答えがガイドラインに足すことを認めていれば（「ガイドラインに足す」「ルールにする」など）、問いの「ガイドラインに足す案」を答えに合わせて docs/GUIDELINES.md（広いルールは該当の節、狭い判断は「個別の方針」の節に POL-xxx で）に反映する。
答えが採取、変異、DB の初期化の動き（`scripts/` の capture_golden.py、legacy_mutate.py、bootstrap.sh など）を変えるものなら、ガイドラインに書くだけでなく `scripts/` も直す（ガイドラインの文とスクリプトの動きがずれたままにしない）。採取が変わるなら `scripts/migrate.sh golden <slice>` で採り直す。
`docs/GUIDELINES.md` と `scripts/` の変更も finish が一緒にコミットする（ほかの場所は触らない）。
終えたら `git rm {{handoff_path}}` で問いを消してから finish する（finish が一緒にコミットする）。
