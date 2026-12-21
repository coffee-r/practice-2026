反映先は {{slice}} だけ（5 実装へ差し戻し）。ほかの反映先（{{others}}）は別の仕事なので触らない。
答えに合わせて target（slice.json の mutate）と契約（divergences.json、出力が変わる diverged のシナリオ）を直し、照合と PHPUnit を通す。
問いが divergences.json の記録（DIV-…）の採否を聞いていたら、decision は手で書き換えず `scripts/migrate.sh decide <ID> a|b [補足]` で書く（decided_at も入る）。
target がまだ実装されていなければ、契約（divergences.json とシナリオの mode）だけ直して終える。実装は 5 実装の仕事が答えを読んでする。
docs/GUIDELINES.md、scripts/、.claude/skills/ は変えない（変えるべき答えなら docs/handoff/ に書いて終わる）。
問いは消さない。finish がこのスライスの印（slice.json の answer_impact）を外し、反映先が全部済めば問いを消す。
