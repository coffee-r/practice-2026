反映先は {{slice}} だけ（1 シナリオへ差し戻し）。ほかの反映先（{{others}}）は別の仕事なので触らない。
答えに合わせて slice.json の scenarios（と seeds）を直し、`scripts/migrate.sh golden {{slice}}` で採り直す。target は直さない（変異の確かめと網羅のあとで実装の仕事が出る）。
docs/GUIDELINES.md、scripts/、.claude/skills/ は変えない（変えるべき答えなら docs/handoff/ に書いて終わる）。
問いは消さない。finish がこのスライスの印（slice.json の answer_impact）を外し、反映先が全部済めば問いを消す。
