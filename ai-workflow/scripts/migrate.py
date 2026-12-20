#!/usr/bin/env python3
"""scripts/migrate.sh の Python の部品。推論は使わない。

  migrate.py status [--tsv]                 z-status: 進捗の表（7工程と「次」）、動いているもの、判断待ちの件数
  migrate.py board [--tsv]                  表だけ。--tsv は Excel に貼れる形
  migrate.py flag <slice>                   そのスライスの「次」（z-drive が飛ばした理由に使う）
  migrate.py decide <ID> <a|b> [補足...] [--no-commit]
                                            差分の判断を記録する。a=差分を採用、b=却下（現行のまま）
  migrate.py decide --policy <文> [--no-commit]
                                            方針を docs/GUIDELINES.md の「個別の方針」に記録する

  migrate.py pending                        判断待ちの詳細（/z-decide が読む）と、最近反映した判断
  migrate.py replay <slice> <scenario>      legacy と target を初期化し、シナリオを先頭から再生して応答を並べる
  migrate.py next [--peek] [--slice <s,...>]  次の1件を選んで印を付け、指示を出す。--peek は印を付けない。
                                            --slice はそのスライスの仕事だけ（z-drive が使う）
  migrate.py finish <item> [--peek]         検証して通ればコミットし、印を外す。--peek は検証だけ
                                            （そのスライスに rules_version がなければ、いまの規則の版を付ける）

仕事の状態は契約と git から導く（保存しない）:
  判断待ち   divergences.json の decision が proposed、答えのない docs/handoff の申し送り
  未反映     decision が rejected（記録を消してシナリオを strict に戻す仕事が残っている）
             decided_at があり reflected_at がない（判断のあと、まだ worker が反映していない）
             decision が approved なのに、その ID を diverged で使うシナリオがない
  工程       スライスの7工程の状態（scripts/stages.py。board が表にする）から、AI の仕事を導く:
             1 シナリオ、4 網羅（3 変異で説明のない生き残りが出た。合格の決め方は scripts/mutation_gate.py）、
             5 実装の失敗（照合か PHPUnit）、6 レビュー（5 が ✓ になったら）とその直す指摘、
             7 最適化（6 が ✓ になったら。トークン効率を振り返って docs/handoff/ に提案を出す）
  規則の変更 スライスの rules_version がいまの規則の版と違う（scripts/rules.py）

  migrate.py allow <slice> <key>|<file>::<method> <equivalent|unobservable|time> <理由...>
                                            legacy の変異の生き残りを許可リスト（data/contracts/slices/<slice>/allowed-mutants.json）に
                                            載せる。<file>::<method> はそのメソッドの生き残り全部
"""

from datetime import datetime
import json
from pathlib import Path
import os
import re
import socket
import subprocess
import sys
import time

import handoff
import mutation_gate
import rules
import stages
from ea import HANDOFF_REL, LEGACY_BASE, ROOT, REPORTS_DIR, SHARED, SLICES_DIR, TARGET_BASE, all_slices, handoff_files, http_call, integrate_lock, legacy_lock, load_json, load_slice, scenarios_hash, write_json

ANSWERS = {
    "a": "approved", "approve": "approved", "approved": "approved", "採用": "approved",
    "b": "rejected", "reject": "rejected", "rejected": "rejected", "却下": "rejected",
}


def git(*args, check=False):
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=check)


def shared_state_dir():
    common = git("rev-parse", "--git-common-dir", check=True).stdout.strip()
    return (ROOT / common).resolve() / "ai-workflow"


def ago(ts: float) -> str:
    m = int((time.time() - ts) / 60)
    return f"{m}分前" if m < 60 else f"{m // 60}時間前" if m < 48 * 60 else f"{m // 1440}日前"


def collect():
    """判断待ち、未反映の判断、スライスごとの行（工程の状態 state を含む。scripts/stages.py）、答えのない問い。"""
    pending, unreflected, rows = [], [], []
    questions_all = inbox_questions()
    answered = {}
    for q in questions_all:
        if q["answer"]:
            for s in answer_slices(q):
                answered.setdefault(s, []).append(q["name"])
    for s in all_slices() + [SHARED]:
        meta, golden, divs = load_slice(s)
        used = {sc.get("divergence_id") for sc in meta["scenarios"] if sc["mode"] == "diverged"}
        mine = []
        for did, d in divs.items():
            if d.get("decision") == "proposed":
                pending.append((did, d.get("target_behavior", "")))
            elif (d.get("decision") == "rejected"
                  or (d.get("decided_at") and not d.get("reflected_at"))
                  or (d.get("decision") == "approved" and did not in used
                      # 採取で確かめられない差分（scenario が null。target の PHPUnit で守る）は reflected_at で反映済みとみなす
                      and not (d.get("scenario") is None and d.get("reflected_at")))):
                unreflected.append((did, d.get("decision")))
                mine.append(did)
        reasons = ([f"判断の反映 {len(mine)} 件"] if mine else []) + ([f"問いの答え {len(answered[s])} 件"] if s in answered else [])
        st = stages.slice_state(s, reasons)
        summ = st["summary"]
        rows.append({
            "slice": s,
            "status": summ.get("status", "?") if summ else "未検証",
            "failed": summ is not None and stages.fast_failed(summ),
            "stale": st["stages"][stages.CAPTURE] == stages.REDO,
            "mtime": (REPORTS_DIR / s / "summary.json").stat().st_mtime if summ else None,
            "state": st,
        })
    questions = sorted(q["name"] for q in questions_all if not q["answer"])
    return pending, unreflected, rows, questions


def inbox_questions():
    """docs/handoff/ の申し送り（AI が書き、人間が decide.sh か /z-decide で答える）。答えのついた問いは AI の仕事になる。"""
    out = []
    for p in handoff_files():
        text = p.read_text(encoding="utf-8")
        m = re.search(r"^## 判断（人間）[^\n]*\n(.*?)(?=^## |^---$|\Z)", text, re.M | re.S)
        answer = re.sub(r"<!--.*?-->", "", m.group(1), flags=re.S).strip() if m else ""
        answer = re.sub(handoff.TARGETS_RE + r"\n?", "", answer, flags=re.M).strip()
        targets, start = handoff.targets_of(text)
        km = re.search(r"^- 仕事:\s*(\S+)", text, re.M)
        scope = re.search(r"^- 影響範囲:\s*(.*)$", text, re.M)
        sid = re.findall(r"S\d\d", scope.group(1)) if scope else []
        slc = next((x for x in all_slices() if sid and x.startswith(sid[0])), SHARED)
        title = re.search(r"^# (.+)$", text, re.M)
        out.append({"name": p.name, "answer": answer, "item": km.group(1) if km and not km.group(1).startswith("なし") else None, "slice": slc,
                    "kind": handoff.field(text, "種類"),
                    "title": title.group(1).strip() if title else p.stem,
                    "reason": handoff.reason_of(text), "plan": handoff.field(text, "ガイドラインに足す案"),
                    "target": handoff.field(text, "変更先"), "effect": handoff.field(text, "期待効果"),
                    "targets": targets, "start": start})
    return out


def answer_slices(q) -> list:
    """答えのついた問いを反映するスライス（まだ印が残っているもの）。反映先が「なし」なら [_shared]。
    反映先の記録がない（この仕組みより前の）答えは、影響範囲の最初のスライスで1回。全部済めば []（finish が問いを消す）。"""
    if q["targets"] is None:
        return [q["slice"]]
    if not q["targets"]:
        return [SHARED]
    return [s for s in q["targets"] if handoff.impact_of(s, q["name"])]


def closable_questions() -> list:
    """反映先のスライスが全部済んだ（印が残っていない）答えの問い。finish が消す。"""
    return [q for q in inbox_questions() if q["answer"] and q["targets"] and not answer_slices(q)]


def active_drives(state=None) -> list:
    """生存中の全 z-drive の状態（drive-w*.json と旧 drive.json）。"""
    state = state or shared_state_dir()
    out, seen = [], set()
    files = sorted(state.glob("drive-w*.json")) + ([state / "drive.json"] if (state / "drive.json").exists() else [])
    for f in files:
        try:
            d = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        if not isinstance(d, dict) or not pid_alive(d.get("pid")) or d["pid"] in seen:
            continue
        seen.add(d["pid"])
        d = dict(d)
        d.setdefault("worker", 1)
        out.append(d)
    return out


def active_mutates(state=None) -> list:
    """生存中の全 z-golden-mutate の状態（mutate-w*.json）。"""
    state = state or shared_state_dir()
    out = []
    for f in sorted(state.glob("mutate-w*.json")):
        try:
            mj = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        if isinstance(mj, dict) and pid_alive(mj.get("pid")):
            out.append(mj)
    return out


def item_stage_index(item_key: str) -> int:
    part = item_key.split("/", 1)[1] if "/" in item_key else item_key
    if part == "scenario":
        return stages.SCENARIO
    if part == "cover":
        return stages.COVER
    if part == "review":
        return stages.REVIEW
    if part == "optimize":
        return stages.OPTIMIZE
    return stages.IMPL


def status(args):
    """z-status: 進捗の表（board）と、動いているもの、判断待ちの件数だけ。"""
    pending, _, rows, questions = collect()
    board([a for a in args if a == "--tsv"], rows)
    if "--tsv" in args:
        return
    state = shared_state_dir()
    print()
    for d in active_drives(state):
        now = ""
        if d.get("item"):
            eta = f"、終了予測 {datetime.fromtimestamp(d['eta']):%H:%M}" if d.get("eta") else ""
            now = f"。いま {d['item']}（{d.get('log', '')}{eta}）"
        prov = f"、{d['provider']}" if d.get("provider") else ""
        w = f"w{d.get('worker', 1)} " if d.get("worker") else ""
        print(f"z-drive({w.strip()}): 動作中（pid {d['pid']}{prov}、{datetime.fromtimestamp(d['deadline']):%m-%d %H:%M} まで）{now}")
    for mj in active_mutates(state):
        eta = f"、終了予測 {datetime.fromtimestamp(mj['eta']):%H:%M}" if mj.get("eta") else ""
        print(f"z-golden-mutate(w{mj.get('worker', 1)}): 動作中（pid {mj['pid']}、{mj['slice']} を {ago(mj['since'])}から{eta}）")
    n = len(pending) + len(questions)
    if n:
        print(f"判断待ち: {n}件 → /z-decide")
    if rules.stale()[1] and rules_deferred():
        print(f"規則の洗い出し: 答えの反映が終わるまで待っている（変わってから最大 {RULES_MAX_DEFER_MIN} 分。EA_RULES_MAX_DEFER_MIN）")


def commit(path, message, enabled):
    """判断の記録をコミットする。呼び手が integrate_lock() を持っていること
    （z-drive の取り込みと同時に主ツリーの index を触ると、どちらかが index.lock で落ちる）。"""
    if not enabled:
        return
    rel = str(path.relative_to(ROOT))
    git("add", "--", rel, check=True)
    git("commit", "-q", "-m", message, "--", rel, check=True)


def find_divergence(did: str):
    # DIV-S06-03 → data/contracts/slices/S06-*/divergences.json。見つからなければ全スライスを探す
    parts = did.split("-")
    prefix = parts[1] if len(parts) >= 3 else ""
    candidates = sorted(SLICES_DIR.glob(f"{prefix}-*/divergences.json")) if prefix else []
    for path in candidates + sorted(SLICES_DIR.glob("*/divergences.json")):
        data = load_json(path, {})
        if did in data:
            return path, data
    return None, None


def decide(args):
    do_commit = "--no-commit" not in args
    args = [a for a in args if a != "--no-commit"]
    today = datetime.now().strftime("%Y-%m-%d")

    if args and args[0] == "--policy":
        text = " ".join(args[1:]).strip()
        if not text:
            sys.exit("使い方: migrate.sh decide --policy <文>")
        with integrate_lock():
            pid = rules.add_policy(text, today)  # docs/GUIDELINES.md の「個別の方針」に足す
            commit(ROOT / rules.GUIDELINE, f"ai-workflow: 方針 {pid}", do_commit)
        print(f"POLICY: {pid} {text}")
        return

    if len(args) < 2:
        sys.exit(__doc__.split("\n\n")[1])
    did, answer, note = args[0], args[1].lower(), " ".join(args[2:]).strip()
    decision = ANSWERS.get(answer)
    if decision is None:
        sys.exit(f"答えは a（差分を採用）か b（却下、現行のまま）: {args[1]}")
    with integrate_lock():  # 読んでから書いてコミットするまで、取り込みと重ならないように
        path, data = find_divergence(did)
        if path is None:
            sys.exit(f"見つからない: {did}（data/contracts/slices/*/divergences.json）")
        before = data[did].get("decision")
        data[did]["decision"] = decision
        data[did]["decided_at"] = today
        data[did].pop("reflected_at", None)  # 判断し直したら、反映もやり直す
        if note:
            data[did]["decision_note"] = note
        else:
            data[did].pop("decision_note", None)
        write_json(path, data)
        label = "採用" if decision == "approved" else "却下"
        commit(path, f"ai-workflow: 判断 {did} {label}", do_commit)
    print(f"DECIDED: {did} {before} -> {decision}" + (f"（{note}）" if note else ""))


LEASE_SECONDS = 2 * 3600  # 印の期限。落ちたセッションの印はこれを過ぎると取り直せる


def slice_of(div_id: str):
    path, data = find_divergence(div_id)
    return (path.parent.name, data[div_id]) if path else (None, None)


def route_missing(slc: str) -> bool:
    """照合の失敗に「現行は 404 でないのに target が 404」があるか（ルートがまだない印）。"""
    summ = load_json(REPORTS_DIR / slc / "summary.json", {}) or {}
    for f in summ.get("parity", {}).get("failures", []):
        exp, act = (f.get("expected") or {}).get("status"), (f.get("actual") or {}).get("status")
        m = re.search(r"expected=(\d+) actual=(\d+)", f.get("reason", ""))  # diverged は reason にだけ書かれる
        if m and exp is None:
            exp, act = int(m.group(1)), int(m.group(2))
        if act == 404 and exp not in (None, 404):
            return True
    return False


TASK_PROMPTS_DIR = ROOT / ".claude" / "skills" / "migrate-item" / "tasks"
TASK_PROMPT_ALIAS = {"global": "fail"}


def task_prompt_path(kind: str) -> Path:
    name = TASK_PROMPT_ALIAS.get(kind, kind)
    return TASK_PROMPTS_DIR / f"{name}.md"


def render_task_prompt(kind: str, **params) -> str:
    """仕事ごとのプロンプトを .claude/skills/migrate-item/tasks/<kind>.md から読んで変数を埋める。"""
    path = task_prompt_path(kind)
    text = path.read_text(encoding="utf-8").strip()
    return re.sub(r"\{\{(\w+)\}\}", lambda m: str(params[m.group(1)]) if m.group(1) in params else m.group(0), text)


def work_items():
    """AI の仕事を優先度の順に導く（順は下の組み立てのとおり）。
    仕事ごとの指示文は .claude/skills/migrate-item/tasks/<kind>.md に置く。"""
    pending, unreflected, rows, _ = collect()
    items = []
    for did, decision in unreflected:
        s, d = slice_of(did)
        label = "採用" if decision == "approved" else "却下"
        note = f"（補足: {d['decision_note']}）" if d.get("decision_note") else ""
        kind = f"decide-{decision}"
        items.append({"key": f"{s}/decide-{did}", "slice": s, "kind": kind,
                      "title": f"判断 {did}（{label}）を反映する",
                      "why": f"人間が {did} を「{label}」と決めた{note}。{d.get('legacy_behavior', '')[:100]}",
                      "todo": render_task_prompt(kind, slice=s)})
    # シナリオがまだないスライス（人間が endpoints と legacy_files だけを書いて置いたもの）は「シナリオを書く」仕事
    for s in all_slices():
        meta = load_slice(s)[0]
        if not meta["scenarios"]:
            items.append({"key": f"{s}/scenario", "slice": s, "kind": "scenario",
                          "title": f"{s} のシナリオを書いて採取する",
                          "why": f"slice.json にシナリオがない（現行: {', '.join(meta.get('legacy_files', []))}）",
                          "todo": render_task_prompt("scenario", slice=s)})
    # 4 網羅: 3 変異（legacy）で説明のない生き残りが出た。実装より先に、シナリオを揃える
    for r in rows:
        st = r["state"]
        g = st["gate"]
        if r["slice"] == SHARED or not g or g["ok"]:
            continue
        unc = sum(1 for x in g["unexplained_survivors"] if x["kind"] == "uncovered")
        items.append({"key": f"{r['slice']}/cover", "slice": r["slice"], "kind": "cover",
                      "title": f"{r['slice']} のシナリオを足して、legacy の変異の生き残りを殺す",
                      "why": f"説明のない生き残り {g['unexplained']} 件（どのシナリオも通らない行 {unc} 件）。"
                             "golden のシナリオが現行の機能を網羅していない",
                      "todo": render_task_prompt("cover", slice=r["slice"])})
    for r in rows:
        if r["failed"]:
            summ = r["state"]["summary"] or {}
            fails = [f["scenario"] for f in summ.get("parity", {}).get("failures", [])][:5]
            why = f"照合の失敗: {', '.join(fails)}" if fails else "PHPUnit が落ちている"
            kind = "global" if r["slice"] == SHARED else "fail"
            items.append({"key": f"{r['slice']}/fail", "slice": r["slice"], "kind": kind,
                          "title": f"{r['slice']} の検証の失敗を直す", "why": why,
                          "todo": render_task_prompt(kind, slice=r["slice"])})
    for q in inbox_questions():
        if not q["answer"]:
            continue
        handoff_path = f"{HANDOFF_REL}/{q['name']}"
        for s in answer_slices(q):
            per_slice = s != SHARED and bool(q["targets"])
            start = (handoff.impact_of(s, q["name"]) or {}).get("from", "impl") if per_slice else ""
            scope = (render_task_prompt(f"answer-{start}", slice=s, others=", ".join(x for x in q["targets"] if x != s) or "なし")
                     if per_slice else render_task_prompt("answer-once", where=(
                         "反映先は _shared で1回だけ（スライスの工程は差し戻さない）。" if q["targets"] is not None else
                         "反映先の記録がない（差し戻しの仕組みより前の）答え。影響範囲のスライスの分も含めて、この仕事で1回で反映する。")))
            items.append({"key": f"{s}/answer-{Path(q['name']).stem}", "slice": s, "kind": "answer",
                          "title": f"問いの答えを反映する: {q['title']}" + (f"（{s}）" if per_slice else ""),
                          "why": f"人間が {handoff_path} に答えた: {q['answer'][:80]}",
                          "todo": render_task_prompt("answer", handoff_path=handoff_path, scope=scope)})
    # 実装は通ったのに slice.json の mutate が空（変異とレビューの対象がない）
    for r in rows:
        if r["slice"] != SHARED and not r["failed"] and r["state"]["stages"][stages.IMPL] == stages.DONE \
                and not load_slice(r["slice"])[0].get("mutate"):
            items.append({"key": f"{r['slice']}/meta", "slice": r["slice"], "kind": "meta",
                          "title": f"{r['slice']} の slice.json に mutate と tests を書く",
                          "why": "照合は通ったが、slice.json の mutate が空で、レビューができない",
                          "todo": render_task_prompt("meta", slice=r["slice"])})
    # 6 レビューの指摘のうち直すもの（5 実装の再）。直したら実装が変わり、レビューがもう一度出る
    for r in rows:
        st = r["state"]
        if st["fixes"] and not r["failed"]:
            review_path = str(stages.review_path(r["slice"]).relative_to(ROOT))
            items.append({"key": f"{r['slice']}/review-fix", "slice": r["slice"], "kind": "review-fix",
                          "title": f"{r['slice']} のレビューの指摘を直す",
                          "why": f"レビューの直す指摘 {len(st['fixes'])} 件: " + "／".join(f.get("what", "")[:40] for f in st["fixes"][:3]),
                          "todo": render_task_prompt("review-fix", review_path=review_path)})
    # 6 レビュー: 5 実装が ✓ になったら出す
    for r in rows:
        st = r["state"]
        meta = load_slice(r["slice"])[0]
        if (meta.get("mutate") and st["stages"][stages.IMPL] == stages.DONE and "verify" not in st["sh"]
                and st["stages"][stages.REVIEW] != stages.DONE and not st["fixes"]):
            prev = st["review"] or {}
            since = (f"前のレビュー（{prev['commit'][:7]}）からの差分（git diff {prev['commit']} -- <mutate のファイル>）を中心に"
                     if prev.get("commit") else "")
            review_path = str(stages.review_path(r["slice"]).relative_to(ROOT))
            items.append({"key": f"{r['slice']}/review", "slice": r["slice"], "kind": "review",
                          "title": f"{r['slice']} をレビューする",
                          "why": "レビューがまだない" if not prev else "前のレビューから実装が変わった",
                          "todo": render_task_prompt("review", slice=r["slice"], since=since,
                                                     review_path=review_path, impl_hash=st["impl_hash"])})
    # 7 最適化: 6 レビューが ✓ になり、未振り返りの再試行があるときだけ出す（なければスキップ）
    for r in rows:
        st = r["state"]
        meta = load_slice(r["slice"])[0]
        if (meta.get("mutate") and st["stages"][stages.IMPL] == stages.DONE
                and st["stages"][stages.REVIEW] == stages.DONE and "verify" not in st["sh"]
                and st["stages"][stages.OPTIMIZE] not in (stages.DONE, stages.SKIP) and not st["fixes"]):
            ret = st.get("retries") or []
            ret_summary = "、".join(f"{x.get('item')}({x.get('attempt')}回目)" for x in ret[:5])
            opt_path = str(stages.optimize_path(r["slice"]).relative_to(ROOT))
            items.append({"key": f"{r['slice']}/optimize", "slice": r["slice"], "kind": "optimize",
                          "title": f"{r['slice']} のトークン効率を振り返る",
                          "why": f"再試行 {len(ret)} 件あり（{ret_summary}）",
                          "todo": render_task_prompt("optimize", slice=r["slice"],
                                                     optimize_path=opt_path, impl_hash=st["impl_hash"])})
    # 取り込みで衝突して捨てられたコミットは、仕事がまだ残っていれば「付け直す」仕事にする。
    # 一から作り直すより、捨てられたコミットを主ツリーの先頭に cherry-pick して衝突を解くほうが安い。
    open_keys = {i["key"] for i in items}
    rescued = set(load_json(shared_state_dir() / "loop" / "rescued.json", []) or [])
    rescues = []
    for sha in reversed(load_json(shared_state_dir() / "loop" / "dropped.json", []) or []):
        if sha in rescued or sha[:7] in rescued:
            continue
        msg = git("log", "-1", "--format=%B", sha).stdout
        m = re.search(r"^Item: (\S+)", msg, re.M)
        if not m or m.group(1) not in open_keys or any(r["slice"] == m.group(1).split("/")[0] for r in rescues):
            continue
        orig = m.group(1)
        rescues.append({"key": f"{orig.split('/')[0]}/rescue-{sha[:7]}", "slice": orig.split("/")[0], "kind": "rescue",
                        "sha": sha, "orig": orig, "title": f"取り込みで衝突した {orig} を付け直す",
                        "why": f"{orig} は finish まで通ったが、取り込みで主ツリーと衝突して捨てられた（{sha[:7]}）",
                        "todo": render_task_prompt("rescue", sha=sha)})
    if rescues:
        origs = {r["orig"] for r in rescues}
        items = rescues + [i for i in items if i["key"] not in origs]
    # 規則（GUIDELINES とその個別の方針）が変わったら、既存のスライスに当てる（scripts/rules.py）。
    # まず1セッションで全スライスの影響を洗い出し、影響のあるスライスだけを直す。全部を作り直さない。
    cur, unchecked, impacted = rules.stale()
    if unchecked and not rules_deferred():
        groups = {}
        for s in unchecked:  # 最後に確かめた版ごとに、読む差分の起点が違う（前回の洗い出しより前の変更は読み直さない）
            groups.setdefault(rules.checked_version(rules.slice_meta(s)), []).append(s)
        parts = []
        for v, ss in groups.items():
            b = rules.base(v)
            left = [s for s in ss if rules.slice_meta(s).get("rules_impact")]
            parts.append(f"{', '.join(x.split('-')[0] for x in ss)} は " +
                         (f"`scripts/migrate.sh rules diff {v}`（{b[:7]} から）" if b else "全文（変わる前が見つからない）") +
                         (f"。{', '.join(x.split('-')[0] for x in left)} には前の版の rules_impact が残っている（前の差分は洗い出し済み。"
                          "todo は消さずに、この差分の影響だけを足す）" if left else ""))
        diff = "（" + "／".join(parts) + "）"
        items.insert(0, {"key": f"{SHARED}/rules-{cur[:8]}", "slice": SHARED, "kind": "rules",
                         "title": f"規則の変更の影響を洗い出す（版 {cur[:8]}）",
                         "why": f"人間が規則を変えた。まだ確かめていないスライス: {', '.join(unchecked)}",
                         "todo": render_task_prompt("rules", diff=diff, cur=cur)})
    conform = []
    for s in impacted:
        imp = rules.slice_meta(s).get("rules_impact") or {}
        conform.append({"key": f"{s}/rules-{cur[:8]}", "slice": s, "kind": "rules-conform",
                        "title": f"{s} を変わった規則に合わせる",
                        "why": f"規則の変更: {imp.get('rule', '')[:80]}",
                        "todo": render_task_prompt("rules-conform", imp_todo=imp.get("todo", ""),
                                                   imp_where=imp.get("where", ""), cur=cur)})
    if conform:
        at = max((n for n, i in enumerate(items) if i["kind"].startswith("decide-") or i["kind"] == "rules"), default=-1)
        items[at + 1:at + 1] = conform
    # まだ実装のないスライス（照合で現行にある URL が target では 404）は、判断の反映より先に実装（fail）をする。
    # 判断の反映は小さな変更の段から始まるが、実装がなければ finish が通らず、試行と段を使い切るだけなので。
    unbuilt = {r["slice"] for r in rows if r["failed"] and route_missing(r["slice"])}
    decides = [i for i in items if i["kind"].startswith("decide-") and i["slice"] in unbuilt]
    items = [i for i in items if i not in decides]
    fail_at = max((n for n, i in enumerate(items) if i["kind"] == "fail"), default=len(items) - 1)
    items[fail_at + 1:fail_at + 1] = decides
    # 答え待ちの問いが出ている仕事は取らない（同じところで止まるだけなので）
    asked = {q["item"] for q in inbox_questions() if not q["answer"] and q["item"]}
    # 人間の判断が要る問い（種類: 判断、バグ）を出したスライスは、その工程を終えたところで止め、
    # 答えが出てその反映（answer の仕事）が終わるまで、answer 以外の仕事を取らない。
    # 答えを待たずに先へ進むと、答えと違う形で網羅や実装が進んだり、同じ仕事が空回りしたりするため。
    halted = halted_slices()
    # 前工程が終わっていないスライスの実装の仕事は出さない（stages.upstream_ready）。変異の穴は cover で先に埋める
    blocked = {r["slice"] for r in rows if not stages.upstream_ready(r["state"])}
    return [i for i in items if i["key"] not in asked and (i["slice"] not in halted or i["kind"] == "answer")
            and not (i["kind"] in stages.IMPL_KINDS and i["slice"] in blocked)]


RULES_MAX_DEFER_MIN = int(os.environ.get("EA_RULES_MAX_DEFER_MIN", "120"))


def rules_deferred() -> bool:
    """規則の洗い出し（_shared/rules-*）を待つか。答えのついた問いの反映（answer の仕事）が残っているあいだは待つ。
    答えでガイドラインが続けて変わると、変わるたびに全スライスの洗い出しが走るため（2026-12-20 の評価では7回）。
    ただし規則が変わってから EA_RULES_MAX_DEFER_MIN 分（デフォルト 120）を過ぎたら待たない（答えの仕事が通らずに
    残り続けても、洗い出しが止まったままにならないように）。0 で待たない。"""
    if RULES_MAX_DEFER_MIN <= 0 or not any(q["answer"] and answer_slices(q) for q in inbox_questions()):
        return False
    t = git("log", "-1", "--format=%ct", "--", *rules.RULE_FILES).stdout.strip()
    return bool(t) and time.time() - int(t) < RULES_MAX_DEFER_MIN * 60


def halts(q) -> bool:
    """スライスを止める問いか。人間の判断が要る問い（種類: 判断、バグ）は、答えの反映が済んで問いが消えるまで止める。
    提案（ワークフローの改善）はスライスを止めない。"""
    return q["kind"].startswith("バグ") or q["kind"].startswith("判断")


def halted_slices() -> dict:
    """止まっているスライス → 止めている問い（{"name", "answered"}）。答えのない問いを優先して1つ返す。"""
    out = {}
    for q in sorted(inbox_questions(), key=lambda q: bool(q["answer"])):
        if halts(q):
            # 答えが出たら、反映先のスライスを反映が済むまで止める（答えのないうちは問いを出したスライスだけ）
            for s in (answer_slices(q) if q["answer"] else [q["slice"]]):
                out.setdefault(s, {"name": q["name"], "answered": bool(q["answer"])})
    return out


# claude -p に渡すモデルとエフォートの段。試行が通らないたびに1段上げ、段が尽きたら人間の番にする。
LADDER = [("sonnet", "medium"), ("opus", "high"), ("fable", "xhigh")]
# 仕事の種類ごとの最初の段。手順が決まっていて機械的なものは下から、legacy を読んで考えるものは中から。
START_RUNG = {
    "decide-approved": 0,  # target_expected を締める、小さな変更
    "cover": 0,            # legacy の変異の生き残りを殺すシナリオを足す。行と差分が絞られているので sonnet から始める
    "review": 1,           # GUIDELINES に照らして読む（Opus）。読むだけ
    "review-fix": 1,       # レビューの指摘を直す
    "decide-rejected": 1,  # legacy の挙動を読んで実装し直す
    "answer": 1,           # 問いへの人間の答えに従う
    "fail": 1,             # golden との違いの原因を legacy から探す
    "scenario": 1,         # シナリオを書いて採取する。後の全部の質を決める
    "global": 2,           # 共通コード（_shared）の失敗。影響が広い
    "rescue": 0,           # 捨てられたコミットを付け直して衝突を解く
    "meta": 0,             # slice.json の mutate と tests を書くだけ
    "rules": 1,            # 規則の変更の影響を全スライスで洗い出す。読むだけで直さない
    "rules-conform": 1,    # 変わった規則にスライスを合わせる
    "optimize": 0,         # トークン効率の振り返り。読むだけで提案を申し送りに出す
}
BUDGET_USD = {"sonnet": 3, "opus": 10, "fable": 20}  # 1試行の上限。超えたら失敗として次の段へ


def attempts_file(key: str):
    # 作業ツリーをまたいで共有する（worker が違っても同じ仕事の試行は同じ数）
    return shared_state_dir() / "attempts" / key.replace("/", "__")


def attempts(key: str) -> int:
    f = attempts_file(key)
    return int(f.read_text()) if f.exists() else 0


def run_spec(item, attempt: int):
    """attempt は1から。段が尽きたら None（人間の番）。"""
    rung = START_RUNG.get(item.get("kind"), 1) + attempt - 1
    if rung >= len(LADDER):
        return None
    model, effort = LADDER[rung]
    # 混んでいるときの代わりは1段下のモデル（いちばん下の段には代わりを付けない）
    return {"model": model, "effort": effort, "budget": BUDGET_USD[model], "fallback": LADDER[rung - 1][0] if rung > 0 else None}


def claim_dir(key: str):
    return shared_state_dir() / "claims" / key.replace("/", "__")


def pid_alive(pid) -> bool:
    try:
        os.kill(int(pid), 0)
        return True
    except (OSError, ValueError, TypeError):
        return False


def claim_alive(key: str) -> bool:
    """印が生きているか。期限（2時間）を過ぎたか、持ち主のプロセス（z-drive の pid。EA_CLAIM_PID で渡す）が
    同じ機械で消えていれば死んでいる。人が手で next を流したときは持ち主を見ず、期限だけで決める。"""
    d = claim_dir(key)
    owner = d / "owner"
    if not d.exists():
        return False
    try:
        info = json.loads(owner.read_text())
        if info.get("owner_pid") and info.get("host") == socket.gethostname() and not pid_alive(info["owner_pid"]):
            return False
        return time.time() - info["at"] < LEASE_SECONDS
    except (OSError, ValueError, KeyError):
        return time.time() - d.stat().st_mtime < LEASE_SECONDS


def take_claim(key: str) -> bool:
    d = claim_dir(key)
    d.parent.mkdir(parents=True, exist_ok=True)
    if d.exists() and not claim_alive(key):
        for f in d.iterdir():
            f.unlink()
        d.rmdir()  # 期限切れの印は取り直す
    try:
        d.mkdir()  # 不可分
    except FileExistsError:
        return False
    (d / "owner").write_text(json.dumps({"pid": os.getppid(), "owner_pid": os.environ.get("EA_CLAIM_PID") or None,
                                         "slot": os.environ.get("EA_SLOT"), "host": socket.gethostname(), "at": time.time(), "tree": str(ROOT)}))
    return True


def release_claim(key: str, slot=None):
    """印を外す。slot を渡したときは、その slot が取った印だけを外す（同じ drive のほかのセッションが
    取り直した印を、前の持ち主の後片付けで外さないため）。"""
    d = claim_dir(key)
    if slot is not None:
        try:
            owner_slot = json.loads((d / "owner").read_text()).get("slot")
        except (OSError, ValueError):
            owner_slot = None
        if owner_slot is not None and owner_slot != slot:
            return
    if d.exists():
        for f in d.iterdir():
            f.unlink()
        d.rmdir()


def legacy_brief(slice_id: str, meta: dict) -> list:
    """現行のうち、このスライスの移植に要る関数の行の範囲（scripts/scan_legacy.py の関数単位の地図）。
    地図を作れなければ空（next は従来どおりファイル名だけを出す）。"""
    try:
        import scan_legacy
        data = scan_legacy.load_map()
        if data is None:
            return []
        return scan_legacy.brief_lines(data, dict(meta, slice=slice_id))
    except Exception as e:  # 地図は補助。壊れていても仕事は配る
        print(f"注意: 現行の範囲を出せなかった: {e}", file=sys.stderr)
        return []


def next_item(args):
    peek = "--peek" in args
    only = {x for n, a in enumerate(args) if a == "--slice" and n + 1 < len(args) for x in args[n + 1].split(",")}
    # 同じスライスの仕事は同時に配らない（slice.json、divergences.json、同じコントローラを触るので、取り込みで衝突する）
    busy = {p.name.split("__")[0] for p in (shared_state_dir() / "claims").glob("*")
            if claim_alive(p.name.replace("__", "/", 1))} if (shared_state_dir() / "claims").exists() else set()
    items = [i for i in work_items() if not claim_alive(i["key"]) and i["slice"] not in busy
             and run_spec(i, attempts(i["key"]) + 1) and (not only or i["slice"] in only)]
    halted = halted_slices()
    if not items:
        print("NEXT: なし（AI が進められる仕事はない。スライスごとの次は ./z-status の「次」の列）")
    for slc, name in sorted(halted.items()):
        if only and slc not in only:
            continue
        why = "答えの反映待ち" if name["answered"] else "答え待ち"
        print(f"中断: {slc}（問い {HANDOFF_REL}/{name['name']} の{why}）")
    if not items:
        return
    item = items[0]
    if not peek and not take_claim(item["key"]):
        sys.exit("NEXT: ほかのセッションが同時に取った。もう一度流す")
    n = attempts(item["key"]) + 1
    if not peek:
        attempts_file(item["key"]).parent.mkdir(parents=True, exist_ok=True)
        attempts_file(item["key"]).write_text(str(n))
        if n >= 2:
            stages.record_retry(item["slice"], item["key"], n)
    spec = run_spec(item, n)
    meta = load_slice(item["slice"])[0]
    print(f"ITEM: {item['key']}{'（--peek: 印は付けていない）' if peek else ''}")
    print(f"題名: {item['title']}")
    print(f"理由: {item['why']}")
    print(f"手順: {task_prompt_path(item['kind']).relative_to(ROOT)}")
    print(f"やること:\n{item['todo']}")
    if item["kind"] == "rules":
        print("ファイル: 各スライスの data/contracts/slices/<slice>/slice.json（mutate に target のファイル）、docs/GUIDELINES.md")
    elif item["kind"] in ("review", "review-fix"):
        print(f"ファイル: {stages.review_path(item['slice']).relative_to(ROOT)}、docs/GUIDELINES.md、"
              + "、".join(f"target/{f}" for f in meta["mutate"]))
    elif item["kind"] == "optimize":
        print(f"ファイル: {stages.optimize_path(item['slice']).relative_to(ROOT)}、docs/handoff/TEMPLATE.md")
    else:
        print(f"ファイル: data/contracts/slices/{item['slice']}/、" + "、".join(f"target/{f}" for f in meta["mutate"] + meta["tests"]))
    legacy = legacy_brief(item["slice"], meta) if item["kind"] not in ("rules", "review", "optimize") else []
    if legacy:
        print("\n".join(legacy))
    elif meta.get("legacy_files"):
        print(f"現行: legacy/application/ の " + "、".join(meta["legacy_files"]))
    if item["kind"] in ("scenario", "cover"):
        import seeds
        print(f"仮想データ（slice.json の seeds で選ぶ。いま: {', '.join(meta.get('seeds') or []) or 'なし'}）:")
        print("\n".join(f"  {line}" for line in seeds.describe()) or "  （data/contracts/seeds/ にない）")
    if item["kind"] == "review":
        print(f"確かめる: scripts/migrate.sh lint {item['slice']}（機械の指摘）")
    elif item["kind"] == "optimize":
        print(f"確かめる: scripts/migrate.sh usage --slice {item['slice']} --sessions（このスライスのセッション集計）")
    elif item["kind"] == "cover":
        print(f"確かめる: scripts/migrate.sh check {item['slice']} --survivors（説明のない生き残り一覧を表示）、"
              f"scripts/migrate.sh golden {item['slice']}（シナリオ追加後の採取）")
    else:
        print(f"確かめる: scripts/migrate.sh check {item['slice']}（照合と PHPUnit、数秒）")
    print(f"終える: scripts/migrate.sh finish {item['key']}")
    fb = f" --fallback-model {spec['fallback']}" if spec["fallback"] else ""
    print(f"実行: claude -p --model {spec['model']} --effort {spec['effort']}{fb} "
          f"--max-budget-usd {spec['budget']}（試行 {n}/{len(LADDER) - START_RUNG.get(item.get('kind'), 1)}。z-drive が使う）")
    if len(items) > 1:
        print(f"残り: {len(items) - 1}件")


def allow(args):
    """legacy の変異の生き残りを許可リストに載せる。key は check --survivors の出力の key=。
    <file>::<method>（file は application/ からの相対パスか、その末尾）なら、そのメソッドの生き残り全部。"""
    tried = None
    rest = []
    for n, x in enumerate(args):
        if x.startswith("--tried="):
            tried = x.split("=", 1)[1]
        elif x == "--tried" and n + 1 < len(args):
            tried = args[n + 1]
        elif n == 0 or args[n - 1] != "--tried":
            rest.append(x)
    args = rest
    if len(args) < 4 or not (tried or "").strip():
        sys.exit("使い方: migrate.sh allow <slice> <key>|<file>::<method> <reason> --tried=<試したこと> <理由...>\n"
                 "  --tried は必須: 殺すために試したシナリオ（名前と入力）か、試せなかったわけ。\n"
                 + "\n".join(f"  {k}: {v}" for k, v in mutation_gate.REASONS.items()))
    slc, key, reason, why = args[0], args[1], args[2], " ".join(args[3:])
    load_slice(slc)
    surv = (stages.legacy_mutation(slc) or {}).get("survivors", [])
    if "::" in key:
        f, meth = key.rsplit("::", 1)
        hit = [x for x in surv if x["method"] == meth and x["file"].endswith(f)]
    else:
        hit = [x for x in surv if x.get("key") == key]
    if not hit:
        sys.exit(f"ALLOW: {slc} の生き残りに {key} がない（scripts/migrate.sh check {slc} --survivors の出力の key= を使う）")
    probed = set(((stages.legacy_mutation(slc) or {}).get("probe") or {}).get("tried") or [])
    path = mutation_gate.add_allowed(slc, hit, reason, why, datetime.now().strftime("%Y-%m-%d"), tried=tried, probed=probed)
    for x in hit:
        print(f"ALLOWED: {x['key']} {x['file']}:{x['line']} {x['mutator']}（{reason}）")
    print(f"→ {path.relative_to(ROOT)}")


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
    args = [a for a in args if a != "--peek"]
    if not args:
        sys.exit("使い方: migrate.sh finish <item> [--peek]（next が出した ITEM。--peek は検証だけでコミットも印の解除もしない）")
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
        files = [f"target/{f}" for f in meta["mutate"]]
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
            git("commit", "-q", "-m", f"ai-workflow: {title}\n\nItem: {key}", check=True)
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


def pending(args):
    pend, _, _, questions = collect()
    week = time.time() - 7 * 86400
    done = []
    for s in all_slices():
        for did, d in load_slice(s)[2].items():
            ra = d.get("reflected_at")
            if ra and datetime.strptime(ra, "%Y-%m-%d").timestamp() >= week:
                done.append((did, d))
    if done:
        print(f"最近反映した判断: {len(done)}件（scripts/migrate.sh replay で確かめられる）")
        for did, d in done:
            print(f"  {did} {d.get('decision')} {d.get('reflected_at')} scenario={d.get('scenario')}")
    print(f"判断待ち: {len(pend) + len(questions)}件")
    for did, _ in pend:
        s, d = slice_of(did)
        meta = load_json(SLICES_DIR / s / "slice.json")
        sc = next((x for x in meta["scenarios"] if x["name"] == d.get("scenario")), {})
        print(f"\n[{did}] slice={s} scenario={d.get('scenario')}")
        print(f"  リクエスト: {sc.get('method')} {sc.get('path')} {json.dumps(sc.get('body'), ensure_ascii=False) if sc.get('body') else ''}")
        print(f"  現行: {d.get('legacy_behavior')}")
        print(f"  案: {d.get('target_behavior')}")
        print(f"  理由: {d.get('reason')}")
        if d.get("rule"):
            print(f"  規則の変更で出た差分（同じ規則のものはまとめて聞く）: {d['rule']}")
        print(f"  確かめる: scripts/migrate.sh replay {s} {d.get('scenario')}")
    info = {q["name"]: q for q in inbox_questions()}
    for q in questions:
        tag = "提案" if info[q]["kind"].startswith("提案") else "問い"
        print(f"\n[{tag}] {HANDOFF_REL}/{q}")
        if info[q]["target"]:
            print(f"  変更先: {info[q]['target']}")
        if info[q]["effect"]:
            print(f"  期待効果: {info[q]['effect']}")
        if info[q]["reason"]:
            print(f"  AI が決められなかった理由: {info[q]['reason']}")
        if info[q]["plan"] and not info[q]["plan"].startswith("なし"):
            print(f"  ガイドラインに足す案: {info[q]['plan']}")
        if tag == "問い":
            names, amb = handoff.scope_slices((ROOT / HANDOFF_REL / q).read_text(encoding="utf-8"))
            cand = ", ".join(names + amb) or "なし（全体。_shared で1回）"
            print(f"  反映先の候補（影響範囲から）: {cand}" + ("。複数に当たる番号は --slices で選ぶ" if amb else ""))


def replay(args):
    if len(args) < 2:
        sys.exit("使い方: migrate.sh replay <slice> <scenario>")
    slc, name = args[0], args[1]
    meta, golden, divs = load_slice(slc)
    names = [x["name"] for x in meta["scenarios"]]
    if name not in names:
        sys.exit(f"シナリオがない: {name}（{', '.join(names)}）")
    out = {}
    # legacy は1つを共有するので、採取と同じロックの中で初期化して流す（採取の途中の DB を壊さない）
    with legacy_lock():
        for mode in ("legacy", "target"):
            subprocess.run([str(ROOT / "scripts" / "bootstrap.sh"), mode], cwd=ROOT, check=True, capture_output=True,
                           env=dict(os.environ, EA_SEED_SLICE=slc))
        for sc in meta["scenarios"][: names.index(name) + 1]:
            for label, base in (("legacy", LEGACY_BASE), ("target", TARGET_BASE)):
                out[label] = http_call(base, sc["method"], sc["path"], sc["auth"], sc.get("body"))
    sc = meta["scenarios"][names.index(name)]
    print(f"{sc['method']} {sc['path']} {json.dumps(sc.get('body'), ensure_ascii=False) if sc.get('body') else ''}")
    print(f"（先頭から {names.index(name) + 1} 件を再生。DB は両方とも初期化した）")
    for label in ("legacy", "target"):
        body = json.dumps(out[label]["body"], ensure_ascii=False, indent=1)
        lines = body.splitlines()
        print(f"--- {label}: HTTP {out[label]['status']}")
        print("\n".join(lines[:25]) + ("\n  …" if len(lines) > 25 else ""))
    same = out["legacy"] == out["target"]
    print(f"=== {'同じ' if same else '違う'}（mode={sc['mode']}{', ' + sc['divergence_id'] if sc.get('divergence_id') else ''}）")


def display_width(text: str) -> int:
    import unicodedata
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in text)


def next_steps(rows=None) -> dict:
    """スライス → 次に流すもの（board の「次」の列。z-drive が飛ばした理由にも使う）:
    z-drive（AI の仕事がある）、z-golden-mutate（3 変異の待ち）、/z-decide（答え待ち。中断は判断かバグの問い）、
    人間の番（AI が上の段まで試して通せなかった）、完了（7工程すべて ✓）。"""
    rows = rows if rows is not None else collect()[2]
    items = work_items()
    runnable = {i["slice"] for i in items if run_spec(i, attempts(i["key"]) + 1)}
    stuck = {i["slice"] for i in items if not run_spec(i, attempts(i["key"]) + 1)}
    halted = halted_slices()
    waiting = {s for s in all_slices() + [SHARED]
               if any(d.get("decision") == "proposed" for d in load_slice(s)[2].values())}
    waiting |= {q["slice"] for q in inbox_questions() if not q["answer"]}
    out = {}
    for r in rows:
        s, st = r["slice"], r["state"]
        if s in halted and not halted[s]["answered"]:
            out[s] = "/z-decide（中断）"
        elif s in runnable:
            out[s] = "z-drive"
        elif "mutate" in st["sh"] or "recheck" in st["sh"]:
            out[s] = "z-golden-mutate"  # 変異（全体または生き残りの流し直し）が終わるまで実装の仕事は出ない（stages.upstream_ready）
        elif any(x in st["sh"] for x in ("golden", "verify", "lint")):
            out[s] = "z-drive"  # 数秒の sh の工程も z-drive が流す
        elif s in stuck:
            out[s] = "人間の番"
        elif all(x in (stages.DONE, stages.NA, stages.SKIP) for x in st["stages"]):
            out[s] = "完了"
        elif s in waiting:
            out[s] = "/z-decide"
        else:
            out[s] = ""
    return out


def board(args, rows=None):
    """スライスごとの7工程の状態（✓ 済、再 再実行が必要、実行中、空欄 未着手）と、右端に次に流すもの（next_steps）。
    既定は端末で揃えて見る形、--tsv は Excel に貼れる形。status もこの表を出す（rows を渡す）。"""
    if rows is None:
        rows = collect()[2]
    nxt = next_steps(rows)
    state = shared_state_dir()
    running_drive = {}
    queued_drive = {}
    for d in active_drives(state):
        wid = d.get("worker", 1)
        cur_slc = str(d["item"]).split("/")[0] if d.get("item") else None
        if cur_slc:
            running_drive[cur_slc] = (item_stage_index(str(d["item"])), wid)
        pending_s = d.get("pending_slices")
        if pending_s is None:
            slcs = list(d.get("slices") or [])
            if cur_slc in slcs:
                pending_s = slcs[slcs.index(cur_slc) + 1:]
            else:
                pending_s = slcs
        for s in pending_s:
            if s != cur_slc:
                queued_drive.setdefault(s, wid)
    running_mutate = {mj["slice"]: mj.get("worker", 1) for mj in active_mutates(state)}
    queued_mutate = {x for mj in active_mutates(state) for x in (mj.get("pending_slices") or [])} - set(running_mutate)
    halted_stage = {}
    for q in inbox_questions():
        if halts(q):
            halted_stage[q["slice"]] = item_stage_index(q["item"]) if q.get("item") else stages.IMPL
    head = ["スライス"] + stages.STAGES + ["次"]
    table = [head]
    for r in rows:
        slc = r["slice"]
        cells = list(r["state"]["stages"])
        next_col = nxt[slc]
        if slc in halted_stage:
            cells[halted_stage[slc]] = "中断"
        flags = []
        if slc in running_drive:
            idx, wid = running_drive[slc]
            cells[idx] = "実行中"
            flags.append(f"drive w{wid}")
        if slc in running_mutate:
            cells[stages.MUTATE] = "実行中"
            flags.append(f"mutate w{running_mutate[slc]}")
        if flags:
            next_col = f"実行中({', '.join(flags)})"
        else:
            q_flags = []
            if slc in queued_drive and next_col == "z-drive":
                q_flags.append(f"drive w{queued_drive[slc]}")
            if slc in queued_mutate and next_col in ("z-golden-mutate", "z-drive"):
                q_flags.append("mutate")
            if q_flags:
                next_col = f"実行予定({', '.join(q_flags)})"
        table.append([slc] + cells + [next_col])
    if "--tsv" in args:
        for row in table:
            print("\t".join(row))
        return
    widths = [max(display_width(row[i]) for row in table) for i in range(len(head))]
    for row in table:
        print("  ".join(c + " " * (widths[i] - display_width(c)) for i, c in enumerate(row)).rstrip())


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    cmd, args = sys.argv[1], sys.argv[2:]
    if cmd == "status":
        status(args)
    elif cmd == "board":
        board(args)
    elif cmd == "decide":
        decide(args)
    elif cmd == "pending":
        pending(args)
    elif cmd == "replay":
        replay(args)
    elif cmd == "next":
        next_item(args)
    elif cmd == "finish":
        finish(args)
    elif cmd == "allow":
        allow(args)
    elif cmd == "flag":
        # z-drive が飛ばしたスライスの理由（board の「次」の列と同じ）
        print(next_steps().get(args[0], "") if args else "")
    elif cmd == "release":
        # 印を外す（z-drive が止めたセッションの後片付け。試行の数はそのまま）
        for key in args:
            release_claim(key, os.environ.get("EA_SLOT"))
    else:
        sys.exit(f"不明なコマンド: {cmd}")


if __name__ == "__main__":
    main()
