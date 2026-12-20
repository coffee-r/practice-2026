"""AI の仕事を契約と git の状態から導く（保存しない）。migrate.sh next、finish、z-status、z-drive が使う。推論は使わない。

仕事の状態の決め方:
  判断待ち   divergences.json の decision が proposed、答えのない docs/handoff の申し送り
  未反映     decision が rejected（記録を消してシナリオを strict に戻す仕事が残っている）
             decided_at があり reflected_at がない（判断のあと、まだ worker が反映していない）
             decision が approved なのに、その ID を diverged で使うシナリオがない
  工程       スライスの7工程の状態（stages.py）から、AI の仕事を導く:
             1 シナリオ、4 網羅（3 変異で説明のない生き残りが出た。合格の決め方は mutation_gate.py）、
             5 実装の失敗（照合か PHPUnit）、6 レビュー（5 が ✓ になったら）とその直す指摘、
             7 最適化（6 が ✓ になったら。トークン効率を振り返って docs/handoff/ に提案を出す）
  規則の変更 スライスの rules_version がいまの規則の版と違う（rules.py）

ほかに、モデルの段（LADDER、START_RUNG）、試行の数（attempts/）、着手の印（claims/）を扱う。
仕事ごとの指示文は .claude/skills/migrate-item/tasks/<kind>.md（{{名前}} を埋め、{{> 部品}} で _parts/<部品>.md を差し込む）。
"""

import json
import os
from pathlib import Path
import re
import socket
import time

import handoff
import rules
import stages
from ea import (HANDOFF_REL, REPORTS_DIR, ROOT, SHARED, SLICES_DIR, all_slices, git, handoff_files, load_json, load_slice,
                pid_alive, shared_state_dir)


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
    """仕事ごとのプロンプトを .claude/skills/migrate-item/tasks/<kind>.md から読んで変数を埋める。
    {{> 名前}} の行は tasks/_parts/<名前>.md に置き換える（いくつかの仕事で同じ説明を1か所で持つため）。"""
    text = task_prompt_path(kind).read_text(encoding="utf-8").strip()
    text = re.sub(r"\{\{> *([\w-]+) *\}\}",
                  lambda m: (TASK_PROMPTS_DIR / "_parts" / f"{m.group(1)}.md").read_text(encoding="utf-8").strip(), text)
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


LEASE_SECONDS = 2 * 3600  # 印の期限。落ちたセッションの印はこれを過ぎると取り直せる


def claim_dir(key: str):
    return shared_state_dir() / "claims" / key.replace("/", "__")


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

