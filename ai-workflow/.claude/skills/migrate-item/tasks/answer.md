{{handoff_path}} の問い（または提案）と答え（「判断（人間）」の欄）に従って作業する。
答えがガイドラインに足すことを認めていれば（「ガイドラインに足す」「ルールにする」など）、問いの「ガイドラインに足す案」を答えに合わせて docs/GUIDELINES.md（広いルールは該当の節、狭い判断は「個別の方針」の節に POL-xxx で）に反映する。
答えが採取、変異、DB の初期化の動き（`scripts/` の capture_golden.py、legacy_mutate.py、bootstrap.sh など）を変えるものなら、ガイドラインに書くだけでなく `scripts/` も直す（ガイドラインの文とスクリプトの動きがずれたままにしない）。採取が変わるなら `scripts/migrate.sh golden <slice>` で採り直す。
種類が「提案」（7 最適化からの改善案）で採用された場合は、変更先（`scripts/`、`.claude/skills/`、`docs/GUIDELINES.md`、`docs/SCRIPTS.md` など）に反映する。見送り・却下なら何も変えずに申し送りだけ消す。
`docs/GUIDELINES.md`、`scripts/`、`.claude/skills/`、`docs/SCRIPTS.md`、`docs/design/` の変更も finish が一緒にコミットする（ほかの場所は触らない）。
終えたら `git rm {{handoff_path}}` で問いを消してから finish する（finish が一緒にコミットする）。
