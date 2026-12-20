"""migrate.sh finish: AI の仕事を検証して、通ればコミットし、印を外す。推論は使わない。

長い処理は流さない（照合と PHPUnit だけ。変異は sh の工程）。仕事の種類ごとの確かめ方は finish() の説明。
"""

from datetime import datetime
import json
import os
import re
import subprocess
import sys
import time

import handoff
import mutation_gate
import rules
import stages
from ea import (HANDOFF_REL, REPORTS_DIR, ROOT, SHARED, SLICES_DIR, git, integrate_lock, load_json, load_slice, scenarios_hash,
                shared_state_dir, write_json)
from items import attempts_file, closable_questions, release_claim, work_items


def verify(*args):
    """verify-slice.sh を流す。変異は渡したときだけ（既定は照合と PHPUnit だけ）。"""
    r = subprocess.run([str(ROOT / "scripts" / "verify-slice.sh"), *args], cwd=ROOT, capture_output=True, text=True)
    status = next((l.split(":", 1)[1].strip() for l in r.stdout.splitlines() if l.startswith("STATUS:")), "FAIL")
    return r, status


def golden_all():
    """全スライスのゴールデン照合。戻り値は落ちたシナリオの集合（"<slice>/<scenario>"）。"""
    verify("--golden-all")
    return set((load_json(REPORTS_DIR / "golden-all.json", {}) or {}).get("failures", []))


def baseline_path(sha: str):
    return shared_state_dir() / "golden-baseline" / f"{sha}.json"


def golden_baseline():
    """HEAD のコミットで落ちていた照合（finish の前から落ちているもの）。コミットごとに1回だけ数えて共有する。
    なければ変更を一時的に stash して HEAD の状態で流す。"""
    sha = git("rev-parse", "HEAD", check=True).stdout.strip()
    bp = baseline_path(sha)
    if bp.exists():
        return set(load_json(bp, {}).get("failures", []))
    # refs/stash は全部の作業ツリーで1つなので、ほかの worker の finish と同時に stash すると pop で取り違える
    # （実験で、2つの worker の変更が入れ替わってコミットされた）。作業ツリーをまたぐロックを取って順に流す。
    import fcntl
    lockf = shared_state_dir() / "stash.lock"
    lockf.parent.mkdir(parents=True, exist_ok=True)
    with open(lockf, "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        if bp.exists():  # 待っているあいだにほかの worker が数えた
            return set(load_json(bp, {}).get("failures", []))
        before = len(git("stash", "list").stdout.splitlines())
        git("stash", "push", "-u", "-q", "-m", "migrate.sh finish: HEAD の照合を数える", "--", "data/contracts", "target")
        stashed = len(git("stash", "list").stdout.splitlines()) > before
        try:
            fails = golden_all()
        finally:
            if stashed:
                git("stash", "pop", "-q", check=True)
        write_json(bp, {"failures": sorted(fails), "at": time.time()})
    return fails


def shared_changed(base="HEAD"):
    meta = load_json(SLICES_DIR / SHARED / "slice.json", {}) or {}
    files = [f"target/{f}" for f in meta.get("mutate", [])]
    if not files:
        return False
    diff = git("diff", "--name-only", base, "--", *files).stdout.strip()
    untracked = git("ls-files", "--others", "--exclude-standard", "--", *files).stdout.strip()
    return bool(diff or untracked)


def finish(args):
    """検証して通ればコミットし、印を外す。長い処理は流さない（照合と PHPUnit だけ。変異は sh の工程）。
    検証は 1) 自分のスライスの照合と PHPUnit 2) 共通のコードを変えていれば _shared の照合と PHPUnit
    3) 全スライスのゴールデン照合（HEAD のときから落ちていたものは数えない）。仕事の種類で足すもの、減らすもの:
    - <slice>/cover: シナリオを足して golden を採取済み、または許可リストの追加で説明のない生き残りが0件であること
      （生き残りの流し直しは z-golden-mutate が行う）。scenario と同じく自分のスライスの照合の失敗は数えない（実装は次の仕事）
    - <slice>/review: 読むだけなので target を変えていないこと、review.json がいまの実装のものであること。検証は流さない
    - <slice>/optimize: 読むだけなので target・scripts・GUIDELINES・スキルを変えないこと、optimize.json がいまの実装のものであること。検証は流さない
    - <slice>/scenario: 実装を禁じているので、採取すると自分のスライスの照合は必ず落ちる。そのため自分のスライスの
      照合の失敗（と全スライスの照合の自分のスライスの分）は数えず、PHPUnit とほかのスライスを壊していないことだけを見る
      （問い 2026-12-19-シナリオの仕事のfinishが通らない の答え A）
    - 未実装のスライス（slice.json の mutate が空）: どの仕事でも scenario と同じく自分のスライスの照合の失敗は数えない
      （POL-003。問い 2026-12-20-未実装のスライスへの問いの答えがfinishを通らない の答え A）"""
    peek = "--peek" in args
    note, rest = "", []
    for n, a in enumerate(args):
        if a.startswith("--note="):
            note = a.split("=", 1)[1]
        elif a == "--note" and n + 1 < len(args):
            note = args[n + 1]
        elif a != "--peek" and not (n and args[n - 1] == "--note"):
            rest.append(a)
    args = rest
    if not args:
        sys.exit("使い方: migrate.sh finish <item> [--peek] [--note <本文>]（next が出した ITEM。--peek は検証だけでコミットも"
                 "印の解除もしない。--note はコミットの本文に足す: 調べ方の grep の式、取りこぼし: <シナリオ名> など）")
    key = args[0]
    slc = key.split("/")[0]
    # シナリオを書いたあとは work_items から消えるので、種類は key から見る
    scenario_item = slc != SHARED and key == f"{slc}/scenario"
    review_item = key == f"{slc}/review"
    optimize_item = key == f"{slc}/optimize"
    cover_item = key == f"{slc}/cover"
    # 答えをスライスごとに反映する仕事（反映先の印 answer_impact）。1 シナリオへの差し戻しはシナリオの仕事と同じに扱う
    m_ans = re.match(rf"{re.escape(slc)}/answer-(.+)$", key)
    ans_name = f"{m_ans.group(1)}.md" if m_ans else None
    ans_impact = handoff.impact_of(slc, ans_name) if ans_name and slc != SHARED else None
    if ans_impact and not (ROOT / HANDOFF_REL / ans_name).exists():
        sys.exit(f"FINISH: 問いはほかのスライスの反映にも使うので消さない（最後のスライスの finish が消す）。"
                 f"git checkout -- {HANDOFF_REL}/{ans_name} で戻す。印は残す")
    if ans_impact and ans_impact.get("from") == "scenario":
        scenario_item = True
    # 未実装のスライスは照合が通りようがないので、自分のスライスの照合の失敗は数えない（POL-003）
    unimplemented = slc != SHARED and not load_slice(slc)[0].get("mutate")
    skip_own = scenario_item or cover_item or unimplemented
    item = next((i for i in work_items() if i["key"] == key), None)
    title = item["title"] if item else key
    now_all = set()
    if review_item:
        meta = load_slice(slc)[0]
        touched = (git("diff", "--name-only", "HEAD", "--", "target").stdout.strip()
                   or git("ls-files", "--others", "--exclude-standard", "--", "target").stdout.strip())
        if touched:
            sys.exit(f"FINISH: レビューは読むだけ。target を変えている（{touched.splitlines()[0]} など）のでコミットしない。"
                     f"git checkout -- target で戻す。直すことは review.json の findings に action: fix で書く。印は残す")
        rv = stages.review(slc)
        bad = []
        if not rv:
            bad.append(f"{stages.review_path(slc).relative_to(ROOT)} がない")
        else:
            if rv.get("impl_hash") != stages.impl_hash(slc, meta):
                bad.append(f"impl_hash がいまの実装（{stages.impl_hash(slc, meta)}）と違う")
            for n, f in enumerate(rv.get("findings", [])):
                miss = [k for k in ("rule", "where", "what", "action") if not f.get(k)]
                if miss or f.get("action") not in ("fix", "ask", "none"):
                    bad.append(f"findings[{n}] に {', '.join(miss) or 'action（fix / ask / none）'} がない")
        if bad:
            sys.exit("FINISH: review.json の形が合わないのでコミットしない（" + "。".join(bad[:5]) + "）。印は残す")
        print(f"FINISH: レビュー {len(rv.get('findings', []))} 件（直す {len(stages.open_fixes(rv))} 件）")
    elif optimize_item:
        meta = load_slice(slc)[0]
        ro_paths = ("target", "scripts", "docs/GUIDELINES.md", ".claude/skills")
        touched = (git("diff", "--name-only", "HEAD", "--", *ro_paths).stdout.strip()
                   or git("ls-files", "--others", "--exclude-standard", "--", *ro_paths).stdout.strip())
        if touched:
            sys.exit(f"FINISH: 最適化は読むだけ。提案は docs/handoff/ に書く（{touched.splitlines()[0]} などを直接変えている）。"
                     "変更を戻してから finish する。印は残す")
        opt = stages.optimize(slc)
        bad = []
        if not opt:
            bad.append(f"{stages.optimize_path(slc).relative_to(ROOT)} がない")
        else:
            if opt.get("impl_hash") != stages.impl_hash(slc, meta):
                bad.append(f"impl_hash がいまの実装（{stages.impl_hash(slc, meta)}）と違う")
            if not isinstance(opt.get("proposals", []), list):
                bad.append("proposals が配列ではない")
            for n, p in enumerate(opt.get("proposals", []) if isinstance(opt.get("proposals", []), list) else []):
                if not isinstance(p, dict) or not p.get("what") or not p.get("handoff"):
                    bad.append(f"proposals[{n}] に what と handoff が必要")
        if bad:
            sys.exit("FINISH: optimize.json の形が合わないのでコミットしない（" + "。".join(bad[:5]) + "）。印は残す")
        print(f"FINISH: 最適化 提案 {len(opt.get('proposals', []))} 件")
    else:
        r, status = verify(slc)
        print(r.stdout.strip())
        if status not in ("PASS", "PENDING_CAPTURE"):
            summ = load_json(REPORTS_DIR / slc / "summary.json", {}) or {}
            if not (skip_own and (summ.get("phpunit") or {}).get("ok")):
                sys.exit(f"FINISH: 検証が通らないのでコミットしない（{status}）。印は残す")
            why = ("1 シナリオへの差し戻し" if ans_impact else "シナリオの仕事") if (scenario_item or cover_item) else "未実装のスライス（POL-003）"
            print(f"FINISH: {why}なので、自分のスライスの照合の失敗は数えない（PHPUnit は通った）")
        if cover_item:
            meta_c, golden_c, _ = load_slice(slc)
            rec = stages.legacy_mutation(slc)
            cur_hash = scenarios_hash(meta_c["scenarios"], meta_c.get("seeds")) if meta_c["scenarios"] else None
            scenarios_changed = bool(rec and cur_hash and cur_hash != rec.get("scenarios_hash"))
            allow_rel = (SLICES_DIR / slc / mutation_gate.ALLOW_FILE).relative_to(ROOT).as_posix()
            shown = git("show", f"HEAD:./{allow_rel}")
            try:
                before = json.loads(shown.stdout) if shown.returncode == 0 else {}
            except ValueError:
                before = {}
            no_tried = mutation_gate.missing_tried(slc, before or {})
            if no_tried:
                sys.exit(f"FINISH: 新しい許可 {len(no_tried)} 件に「何を試したか」（tried）がない（{no_tried[0]} など）。"
                         "殺すシナリオを書いて試したか、試せなかったわけを allow の --tried に書く。印は残す")
            gate = mutation_gate.judge(slc, rec) if rec else None
            if not scenarios_changed and not (gate and gate["ok"]):
                left_n = gate["unexplained"] if gate else "?"
                sys.exit(f"FINISH: シナリオが変わっておらず、説明のない生き残りも {left_n} 件残っている。"
                         "シナリオを足すか allow で理由を書く（決められなければ docs/handoff/ に問いを書く）。印は残す")
            if scenarios_changed and golden_c.get("scenarios_hash") != cur_hash:
                sys.exit(f"FINISH: シナリオを変えたが golden.json が古い。先に scripts/migrate.sh golden {slc} で採取する。印は残す")
            if scenarios_changed:
                print("FINISH: シナリオの追加と採取を確かめた（生き残りの流し直しは ./z-golden-mutate が行う）")
            else:
                print("FINISH: 許可リストの追加で説明のない生き残りが 0 件になった")
        if slc != SHARED and shared_changed():
            r, st2 = verify(SHARED)
            print("\n".join(l for l in r.stdout.splitlines() if l.startswith(("STATUS", "  照合", "PHPUNIT"))).replace("STATUS:", "STATUS(_shared):"))
            if st2 not in ("PASS", "PENDING_CAPTURE"):
                sys.exit(f"FINISH: 共通のコード（_shared）の検証が通らないのでコミットしない（{st2}）。印は残す")
        now_all = golden_all()
        # コミットのあとの基準（HEAD で落ちている照合）には自分のスライスの分も含めるので、now_all は残す
        now = {f for f in now_all if not f.startswith(f"{slc}/")} if skip_own else now_all
        base = golden_baseline() if now else set()
        new = sorted(now - base)
        print(f"GOLDEN_ALL: 落ちたシナリオ {len(now)} 件（前から {len(now & base)} 件、新しく {len(new)} 件）")
        for f in new[:10]:
            print(f"  NEW_FAIL: {f}")
        if new:
            sys.exit("FINISH: ほかのスライスの照合を新しく壊したのでコミットしない。印は残す")
    changed_q = (git("diff", "--name-only", "--relative", "-z", "HEAD", "--", HANDOFF_REL).stdout.split("\0")
                 + git("ls-files", "--others", "--exclude-standard", "-z", "--", HANDOFF_REL).stdout.split("\0"))
    changed_q = [ROOT / f for f in changed_q if f]
    if changed_q and handoff.lint(changed_q):
        sys.exit("FINISH: 申し送りに「決められなかった理由」か「ガイドラインに足す案」が足りないのでコミットしない（docs/handoff/TEMPLATE.md）。印は残す")
    if peek:
        print("FINISH(--peek): 検証は通った。コミットも印の解除もしていない")
        return
    if ans_impact:
        handoff.set_impact(slc, ans_name)  # このスライスの分は済んだ
    for q in closable_questions():  # 反映先が全部済んだ問いを消す（並列の取り込みで残ったものもここで拾う）
        (ROOT / HANDOFF_REL / q["name"]).unlink(missing_ok=True)
        print(f"FINISH: 反映先のスライスが全部済んだので問いを消す: {HANDOFF_REL}/{q['name']}")
    paths = [f"data/contracts/slices/{slc}", "target", HANDOFF_REL]
    if slc == SHARED:
        paths = ["data/contracts/slices", "target", HANDOFF_REL]
    if "/answer-" in key:
        # 答えはガイドラインへの追記や、採取・変異のスクリプト、スキル・文書の直しを伴うことがある。答えの仕事の変更は一緒にコミットする
        paths += ["docs/GUIDELINES.md", "scripts", ".claude/skills", "docs/SCRIPTS.md", "docs/design"]
    if review_item:
        rv = stages.review(slc)
        rv["commit"] = git("rev-parse", "HEAD").stdout.strip()  # 読んだ版。次のレビューが差分を読む起点
        rv.setdefault("reviewed_at", datetime.now().strftime("%Y-%m-%d"))
        write_json(stages.review_path(slc), rv)
        paths = [str(stages.review_path(slc).relative_to(ROOT)), HANDOFF_REL]
    elif optimize_item:
        opt = stages.optimize(slc)
        opt["commit"] = git("rev-parse", "HEAD").stdout.strip()
        opt.setdefault("analyzed_at", datetime.now().strftime("%Y-%m-%d"))
        opt["analyzed_ts"] = time.time()
        opt.setdefault("proposals", [])
        write_json(stages.optimize_path(slc), opt)
        paths = [str(stages.optimize_path(slc).relative_to(ROOT)), HANDOFF_REL]
    if slc != SHARED and not rules.slice_meta(slc).get("rules_version"):
        rules.stamp([slc])  # 初めての finish: いまの規則で作ったスライスとして印を付ける
    with integrate_lock():  # 主ツリーで流したとき、z-drive の取り込みと index を取り合わない
        git("add", "-A", "--", *paths, check=True)
        empty = git("diff", "--cached", "--quiet").returncode == 0
        if not empty:
            body = f"{note.strip()}\n\n" if note.strip() else ""
            git("commit", "-q", "-m", f"ai-workflow: {title}\n\n{body}Item: {key}", check=True)
    if empty:
        print("FINISH: 変更なし（コミットしない）")
    else:
        sha = git("rev-parse", "HEAD").stdout.strip()
        if not review_item and not optimize_item:
            write_json(baseline_path(sha), {"failures": sorted(now_all), "at": time.time()})
        print(f"FINISH: コミットした {sha[:7]}")
    m = re.search(r"/rescue-([0-9a-f]{7,})$", key)
    if m:  # 付け直しで直ると rescue の仕事は work_items から消えるので、item ではなく key から記録する
        sha = git("rev-parse", "--verify", "-q", m.group(1) + "^{commit}").stdout.strip()
        rf = shared_state_dir() / "loop" / "rescued.json"
        write_json(rf, sorted(set(load_json(rf, []) or []) | {sha or m.group(1)}))
    if not os.environ.get("EA_CLAIM_PID"):  # z-drive の中では、z-drive が取り込みのあとで外す
        release_claim(key, os.environ.get("EA_SLOT"))
    attempts_file(key).unlink(missing_ok=True)
    left = [i for i in work_items() if i["key"] != key]
    if item and any(i["key"] == key for i in work_items()):
        print("注意: この仕事はまだ状態に残っている（判断の反映なら reflected_at を付けたか、記録を消したか確かめる）")
    print(f"残りの AI の仕事: {len(left)}件")

