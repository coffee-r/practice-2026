#!/usr/bin/env python3
"""scripts/migrate.sh の Python の部品。推論は使わない。

  migrate.py status [--all]                 いまの状態を短く出す。--all はスライスごとの表も
  migrate.py decide <ID> <a|b> [補足...] [--no-commit]
                                            差分の判断を記録する。a=差分を採用、b=却下（現行のまま）
  migrate.py decide --policy <文> [--no-commit]
                                            方針を contracts/policies.json に記録する
  migrate.py decide PROP-<sha> <a|b> [補足...]
                                            保護ファイルの提案を決める。a=主ツリーに取り込んでコミット、b=捨てる

  migrate.py pending                        判断待ちの詳細（/decide が読む）と、最近反映した判断
  migrate.py replay <slice> <scenario>      legacy と target を初期化し、シナリオを先頭から再生して応答を並べる
  migrate.py next [--peek]                  次の1件を選んで印を付け、指示を出す。--peek は印を付けない
  migrate.py finish <item> [--peek]         検証して通ればコミットし、印を外す。--peek は検証だけ
                                            （そのスライスに rules_version がなければ、いまの規則の版を付ける）

仕事の状態は契約と git から導く（保存しない）:
  判断待ち   divergences.json の decision が proposed、答えのない docs/handoff の申し送り、
             保護ファイルの提案（refs/heads/proposal/*。scripts/proposals.py）
  未反映     decision が rejected（記録を消してシナリオを strict に戻す仕事が残っている）
             decided_at があり reflected_at がない（判断のあと、まだ worker が反映していない）
             decision が approved なのに、その ID を diverged で使うシナリオがない
  失敗       var/reports/<slice>/summary.json の status が FAIL
  変異の不足 合格の決め方（scripts/mutation_gate.py、contracts/policies.json の mutation_gate）による
             msi: 最後の変異の MSI が 85% 未満。allowlist: 説明のない生き残りがある（殺すか許可リストに理由を書く）
  規則の変更 スライスの rules_version がいまの規則の版と違う（scripts/rules.py）

  migrate.py allow <slice> <key> <equivalent|unobservable> <理由...>
                                            生き残りを許可リスト（contracts/slices/<slice>/allowed-mutants.json）に載せる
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
import proposals
import rules
from ea import HANDOFF_REL, LEGACY_BASE, ROOT, REPORTS_DIR, SHARED, SLICES_DIR, TARGET_BASE, all_slices, handoff_files, http_call, load_json, load_slice, scenarios_hash, write_json

POLICIES = ROOT / "contracts" / "policies.json"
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
    pending, unreflected, rows = [], [], []
    shared = [SHARED] if (REPORTS_DIR / SHARED / "summary.json").exists() else []
    for s in all_slices() + shared:
        meta, golden, divs = load_slice(s)
        used = {sc.get("divergence_id") for sc in meta["scenarios"] if sc["mode"] == "diverged"}
        for did, d in divs.items():
            if d.get("decision") == "proposed":
                pending.append((did, d.get("target_behavior", "")))
            elif (d.get("decision") == "rejected"
                  or (d.get("decided_at") and not d.get("reflected_at"))
                  or (d.get("decision") == "approved" and did not in used)):
                unreflected.append((did, d.get("decision")))
        stale = s != SHARED and golden.get("scenarios_hash") != scenarios_hash(meta["scenarios"])
        sp = REPORTS_DIR / s / "summary.json"
        summ = load_json(sp)
        if summ is None:
            rows.append({"slice": s, "status": "未検証", "msi": None, "stale": stale, "mtime": None, "mu": {}})
            continue
        mu = summ.get("mutation", {})
        msi = mu.get("msi")  # diff を流さなかった（キャッシュ）ときも、前回の full と流し直しの値が入る
        if msi is None:
            # 最後の検証が変異なし（--fast）なら、最後に変異を流したときの値を使う
            msi = (load_json(REPORTS_DIR / s / "infection-summary.json", {}) or {}).get("stats", {}).get("msi")
        rows.append({
            "slice": s,
            "status": summ.get("status", "?"),
            "msi": msi,
            "stale": stale,
            "mtime": sp.stat().st_mtime,
            "mu": mu,
            "only_mutation_failed": not (summ.get("parity") or {}).get("failures") and (summ.get("phpunit") or {}).get("ok")
                                    and not mu.get("ok", True),
        })
    questions = sorted(q["name"] for q in inbox_questions() if not q["answer"])
    return pending, unreflected, rows, questions


def inbox_questions():
    """docs/handoff/ の申し送り（AI が書き、人間が decide.sh か /decide で答える）。答えのついた問いは AI の仕事になる。"""
    out = []
    for p in handoff_files():
        text = p.read_text(encoding="utf-8")
        m = re.search(r"^## 判断（人間）[^\n]*\n(.*?)(?=^## |^---$|\Z)", text, re.M | re.S)
        answer = re.sub(r"<!--.*?-->", "", m.group(1), flags=re.S).strip() if m else ""
        km = re.search(r"^- 仕事:\s*(\S+)", text, re.M)
        scope = re.search(r"^- 影響範囲:\s*(.*)$", text, re.M)
        sid = re.findall(r"S\d\d", scope.group(1)) if scope else []
        slc = next((x for x in all_slices() if sid and x.startswith(sid[0])), SHARED)
        title = re.search(r"^# (.+)$", text, re.M)
        out.append({"name": p.name, "answer": answer, "item": km.group(1) if km and not km.group(1).startswith("なし") else None, "slice": slc,
                    "kind": handoff.field(text, "種類"),
                    "title": title.group(1).strip() if title else p.stem,
                    "reason": handoff.reason_of(text), "plan": handoff.field(text, "ガイドラインに足す案")})
    return out


def status(args):
    pending, unreflected, rows, questions = collect()
    state = shared_state_dir()
    pid_file = state / "loop.pid"
    pid = pid_file.read_text().strip() if pid_file.exists() else ""
    if pid and pid_alive(pid):
        ws = []
        for f in sorted((state / "loop").glob("w*.json")):
            try:
                w = json.loads(f.read_text())
            except (OSError, ValueError):
                continue
            ws.append(f"{f.stem} {w.get('item') + ' ' + ago(w['at']) + 'から' if w.get('state') == 'working' else '待機'}")
        print(f"ループ: 動作中（pid {pid}）" + (f": {'、'.join(ws)}" if ws else ""))
    else:
        print("ループ: 停止中" + ("（前のループが落ちた。scripts/migrate.sh stop で後片付けしてから start）" if pid else ""))
    try:
        pause = json.loads((state / "loop" / "pause.json").read_text())
        if pause.get("until", 0) > time.time():
            print(f"一時停止: usage limit。{datetime.fromtimestamp(pause['until']):%m-%d %H:%M} まで待つ")
    except (OSError, ValueError):
        pass

    props = proposals.listing()
    n = len(pending) + len(questions) + len(props)
    print(f"判断待ち: {n}件" + (f"（差分 {len(pending)}、問い {len(questions)}、保護ファイルの提案 {len(props)}）→ /decide で答える" if n else ""))
    for did, what in pending[:5]:
        print(f"  {did}: {what[:60]}")
    reasons = {q["name"]: q["reason"] for q in inbox_questions()}
    for q in questions[:5]:
        print(f"  {HANDOFF_REL}/{q}" + (f"（{reasons[q]}）" if reasons.get(q) else ""))
    gaps = [q for q in questions if reasons.get(q) in handoff.RULE_GAPS]
    if gaps:
        print(f"  うち {len(gaps)}件は規則が足りないための問い。答えに「ガイドラインに足す」を添えると次から聞かれない")
    for pr in props[:5]:
        print(f"  {pr['id']}: {', '.join(pr['files'])[:40]}（{pr['subject'][:40]}）")
    if unreflected:
        print(f"未反映の判断: {len(unreflected)}件（AI の仕事）")
    rcur, runchecked, rimpacted = rules.stale()
    if runchecked or rimpacted:
        print(f"規則の変更（版 {rcur[:8]}）: 洗い出しがまだ {len(runchecked)}件、影響ありで直す {len(rimpacted)}件（AI の仕事。scripts/migrate.sh rules stale）")
    stuck = [i["key"] for i in work_items() if run_spec(i, attempts(i["key"]) + 1) is None]
    if stuck:
        print(f"AI が上の段まで試して通せなかった: {', '.join(stuck)}（人間の番。やり直すなら $(git rev-parse --git-common-dir)/ai-workflow/attempts/ の該当を消す）")

    ok = [r for r in rows if r["status"] in ("PASS", "PENDING_CAPTURE")]
    times = [r["mtime"] for r in rows if r["mtime"]]
    when = f"、最古の結果は{ago(min(times))}" if times else ""
    msis = [r for r in rows if r["msi"] is not None]
    low = min(msis, key=lambda r: r["msi"]) if msis else None
    print(f"検証: {len(ok)}/{len(rows)} 通過{when}" + (f"、MSI の最低 {low['msi']}%（{low['slice']}）" if low else ""))
    gate = mutation_gate.gate_config()
    if gate["mode"] == "allowlist":
        allowed = sum((r["mu"] or {}).get("allowed", 0) for r in rows)
        unexp = sum((r["mu"] or {}).get("unexplained", 0) for r in rows)
        many = [r["slice"] for r in rows if (r["mu"] or {}).get("allowed_too_many")]
        print(f"変異の合格: 殺すか理由を書く（{gate['source']}）。許可 {allowed} 件、説明のない生き残り {unexp} 件"
              + (f"。許可が多い（{gate['max_allowed_ratio']:.0%} 超、人間が見る）: {', '.join(many)}" if many else ""))
    for r in rows:
        if r not in ok:
            print(f"  {r['slice']}: {r['status']}")
    stale = [r["slice"] for r in rows if r["stale"]]
    if stale:
        print(f"ゴールデンの採取待ち: {', '.join(stale)}")

    claims = sorted(p.name for p in (state / "claims").glob("*")) if (state / "claims").exists() else []
    if claims:
        print(f"着手中: {', '.join(claims)}")
    prot = list(proposals.protected())
    if prot and git("status", "--porcelain", "--", *prot).stdout.strip():
        print("注意: 保護ファイル（docs/DEV_GUIDELINE.md など）に未コミットの変更がある（AI のセッションには見えない）")

    if "--all" in args:
        print()
        print(f"{'slice':30s} {'status':16s} {'msi':>7s} {'許可':>4s} {'説明なし':>4s} golden")
        for r in rows:
            msi = "-" if r["msi"] is None else f"{r['msi']}"
            mu = r["mu"] or {}
            al, un = mu.get("allowed", "-"), mu.get("unexplained", "-")
            print(f"{r['slice']:30s} {r['status']:16s} {msi:>7s} {al!s:>4s} {un!s:>4s} {'採取待ち' if r['stale'] else 'ok'}")


def commit(path, message, enabled):
    if not enabled:
        return
    rel = str(path.relative_to(ROOT))
    git("add", "--", rel, check=True)
    git("commit", "-q", "-m", message, "--", rel, check=True)


def find_divergence(did: str):
    # DIV-S06-03 → contracts/slices/S06-*/divergences.json。見つからなければ全スライスを探す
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
        data = load_json(POLICIES, {})
        nums = [int(k[4:]) for k in data if re.fullmatch(r"POL-\d+", k)]  # "protected" などの POL- でないキーは数えない
        pid = f"POL-{max(nums, default=0) + 1:03d}"
        data[pid] = {"text": text, "decided_at": today}
        write_json(POLICIES, data)
        commit(POLICIES, f"ai-workflow: 方針 {pid}", do_commit)
        print(f"POLICY: {pid} {text}")
        return

    if len(args) < 2:
        sys.exit(__doc__.split("\n\n")[1])
    did, answer, note = args[0], args[1].lower(), " ".join(args[2:]).strip()
    decision = ANSWERS.get(answer)
    if decision is None:
        sys.exit(f"答えは a（差分を採用）か b（却下、現行のまま）: {args[1]}")
    if did.startswith("PROP-"):
        proposals.decide(did, decision, note)  # 取り込みは必ずコミットする（--no-commit は効かない）
        return
    path, data = find_divergence(did)
    if path is None:
        sys.exit(f"見つからない: {did}（contracts/slices/*/divergences.json）")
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


MIN_MSI = float(os.environ.get("EA_MIN_MSI", "85"))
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


def work_items():
    """AI の仕事を優先度の順に導く: 判断の反映 → 検証の失敗 → MSI 不足。"""
    pending, unreflected, rows, _ = collect()
    items = []
    for did, decision in unreflected:
        s, d = slice_of(did)
        label = "採用" if decision == "approved" else "却下"
        note = f"（補足: {d['decision_note']}）" if d.get("decision_note") else ""
        if decision == "approved":
            todo = ("target を target_behavior のとおりにし、target_expected をその応答に合わせて締める。"
                    "記録の scenario と、その違いに当たるシナリオを mode: diverged にして divergence_id を付ける"
                    "（すでにそうなっていればそのまま）。終えたら divergences.json の記録に reflected_at（日付）を足す。")
        else:
            todo = ("divergences.json から記録を消し、シナリオを strict に戻し、target を現行（legacy）と同じ出力にする。"
                    "シナリオを変えたら scripts/migrate.sh golden <slice> で採取する。")
        items.append({"key": f"{s}/decide-{did}", "slice": s, "kind": f"decide-{decision}",
                      "title": f"判断 {did}（{label}）を反映する",
                      "why": f"人間が {did} を「{label}」と決めた{note}。{d.get('legacy_behavior', '')[:100]}",
                      "todo": todo})
    # シナリオがまだないスライス（人間が endpoints と legacy_files だけを書いて置いたもの）は「シナリオを書く」仕事
    for s in all_slices():
        meta = load_slice(s)[0]
        if not meta["scenarios"]:
            items.append({"key": f"{s}/scenario", "slice": s, "kind": "scenario",
                          "title": f"{s} のシナリオを書いて採取する",
                          "why": f"slice.json にシナリオがない（現行: {', '.join(meta.get('legacy_files', []))}）",
                          "todo": "現行のコードを読み（「現行」の行の範囲。入口がずれていれば slice.json に legacy_entries を書く）、"
                                  "slice.json の scenarios を書く（正常、境界値、エラー、権限）。"
                                  "scripts/migrate.sh golden <slice> で採取してから finish する。実装はしない"
                                  "（採取のあと照合の失敗として次の仕事に導かれる。finish はこの仕事では自分のスライスの"
                                  "照合の失敗を数えず、PHPUnit とほかのスライスを壊していないことだけを見る）。"})
    gate = mutation_gate.gate_config()
    for r in rows:
        # 照合と PHPUnit が通り変異だけが足りないものは、下で「変異の不足」として渡す
        r["as_mutation_item"] = bool(r.get("only_mutation_failed")) and (
            gate["mode"] == "allowlist" or (r["msi"] is not None and r["msi"] < MIN_MSI))
    for r in rows:
        if r["status"] == "FAIL" and not r["as_mutation_item"]:
            summ = load_json(REPORTS_DIR / r["slice"] / "summary.json", {}) or {}
            fails = [f["scenario"] for f in summ.get("parity", {}).get("failures", [])][:5]
            why = f"検証が FAIL。照合の失敗: {', '.join(fails)}" if fails else "検証が FAIL（PHPUnit か変異）"
            items.append({"key": f"{r['slice']}/fail", "slice": r["slice"], "kind": "global" if r["slice"] == SHARED else "fail", "title": f"{r['slice']} の検証の失敗を直す",
                          "why": why,
                          "todo": "照合の失敗は target を golden に合わせる。golden が誤っていそうなら直さずに docs/handoff に問いを書く。"
                                  "詳細は var/reports/<slice>/summary.json の failures。"})
    for r in rows:
        # 照合と PHPUnit が通り、変異だけが足りないもの（FAIL でも、変異の不足として渡す）
        if r["status"] == "FAIL" and not r["as_mutation_item"]:
            continue
        kind = "global" if r["slice"] == SHARED else "msi"
        if gate["mode"] == "allowlist":
            n = (r["mu"] or {}).get("unexplained")
            if n is None and r.get("only_mutation_failed"):
                n = "?"
            if n:
                items.append({"key": f"{r['slice']}/msi", "slice": r["slice"], "kind": kind,
                              "title": f"{r['slice']} の生き残った変異体を殺すか、理由を書く",
                              "why": f"説明のない生き残りが {n} 件（合格は0件。MSI は参考で {r['msi']}%）",
                              "todo": "scripts/migrate.sh check <slice> が説明のない生き残りを1件1行で出す（infection.log は読まない）。"
                                      "1件ずつ、テストを足して殺す。殺せないものだけ、等価（どの入力でも振る舞いが同じ）か"
                                      "外から見えない（HTTP の応答、DB、外部への呼び出しに出ない）ことを確かめ、"
                                      "scripts/migrate.sh allow <slice> <key> <equivalent|unobservable> <理由> で許可リストに載せる。"
                                      "出力が変わるのにテストで捕まえられないなら、それはシナリオかテストの穴なので許可しない。"})
        elif r["msi"] is not None and r["msi"] < MIN_MSI:
            items.append({"key": f"{r['slice']}/msi", "slice": r["slice"], "kind": kind, "title": f"{r['slice']} の生き残った変異体を殺す",
                          "why": f"MSI {r['msi']}% が {MIN_MSI:g}% 未満",
                          "todo": "scripts/migrate.sh check <slice> が生き残りを1件1行で出す。テストを足して殺す（infection.log は読まない）。"})
    for q in inbox_questions():
        if q["answer"]:
            items.append({"key": f"{q['slice']}/answer-{Path(q['name']).stem}", "slice": q["slice"], "kind": "answer",
                          "title": f"問いの答えを反映する: {q['title']}",
                          "why": f"人間が {HANDOFF_REL}/{q['name']} に答えた: {q['answer'][:80]}",
                          "todo": f"{HANDOFF_REL}/{q['name']} の問いと答え（判断の欄）に従って作業する。"
                                  f"答えが規則にすることを認めていれば（「ガイドラインに足す」「規則にする」など）、問いの「ガイドラインに足す案」を"
                                  f"答えに合わせて直し、入れる先（docs/DEV_GUIDELINE.md か contracts/policies.json）の変更だけを"
                                  f"`git commit -m \"提案: ...\" -- <ファイル>` でコミットする（保護ファイルなので提案になり、人間が /decide で通す）。"
                                  f"終えたら `git rm {HANDOFF_REL}/{q['name']}` で問いを消す（finish がいっしょにコミットする）。"})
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
                        "todo": f"git cherry-pick --no-commit {sha} で変更を作業ツリーに載せ、衝突したところを両方の変更が"
                                f"生きるように解く（git diff で確かめ、衝突の印を残さない）。check で通るのを確かめて finish する。"
                                f"作り直さない。"})
    if rescues:
        origs = {r["orig"] for r in rescues}
        items = rescues + [i for i in items if i["key"] not in origs]
    # 規則（DEV_GUIDELINE、policies.json の方針）が変わったら、既存のスライスに当てる（scripts/rules.py）。
    # まず1セッションで全スライスの影響を洗い出し、影響のあるスライスだけを直す。全部を作り直さない。
    cur, unchecked, impacted = rules.stale()
    if unchecked:
        groups = {}
        for s in unchecked:  # 確かめた版ごとに、読む差分の起点が違う
            groups.setdefault(rules.slice_meta(s).get("rules_version"), []).append(s)
        parts = []
        for v, ss in groups.items():
            b = rules.base(v)
            left = [s for s in ss if rules.slice_meta(s).get("rules_impact")]
            parts.append(f"{', '.join(x.split('-')[0] for x in ss)} は " +
                         (f"`scripts/migrate.sh rules diff {v}`（{b[:7]} から）" if b else "全文（変わる前が見つからない）") +
                         (f"。{', '.join(x.split('-')[0] for x in left)} には前の版の rules_impact が残っているので合わせて書き直す" if left else ""))
        diff = "（" + "／".join(parts) + "）"
        items.insert(0, {"key": f"{SHARED}/rules-{cur[:8]}", "slice": SHARED, "kind": "rules",
                         "title": f"規則の変更の影響を洗い出す（版 {cur[:8]}）",
                         "why": f"人間が規則を変えた。まだ確かめていないスライス: {', '.join(unchecked)}",
                         "todo": f"規則の差分{diff}を読み、確かめていないスライスごとに target のコード（slice.json の mutate）"
                                 "と契約（scenarios、divergences.json）が変わった規則に沿っているかを見る。"
                                 "検査にできる規則（禁止の関数やクラスなど）は grep で全スライスを一度に見る。"
                                 f"影響なし: slice.json の rules_version を {cur} にする。"
                                 f"影響あり: slice.json に rules_impact を書く（{{\"version\": \"{cur}\", \"rule\": 変わった規則の文, "
                                 "\"todo\": 直すこと1〜3行, \"where\": ファイル:行}）。rules_version は変えない。"
                                 "コードは直さない（直すのはスライスごとの次の仕事）。規則があいまいで影響を決められなければ、"
                                 "docs/handoff に問いを書く（理由は「規則があいまい」）。どう調べたか（grep の式）はコミットの本文に書く。"})
    conform = []
    for s in impacted:
        imp = rules.slice_meta(s).get("rules_impact") or {}
        conform.append({"key": f"{s}/rules-{cur[:8]}", "slice": s, "kind": "rules-conform",
                        "title": f"{s} を変わった規則に合わせる",
                        "why": f"規則の変更: {imp.get('rule', '')[:80]}",
                        "todo": f"{imp.get('todo', '')}（{imp.get('where', '')}）。外から見える出力が変わるなら、"
                                "divergences.json に proposed で記録し、rule に規則の文を書く（/decide で規則ごとにまとめて聞く）。"
                                f"終えたら slice.json の rules_version を {cur} にし、rules_impact を消す。"})
    if conform:
        at = max((n for n, i in enumerate(items) if i["kind"].startswith("decide-") or i["kind"] == "rules"), default=-1)
        items[at + 1:at + 1] = conform
    # まだ実装のないスライス（照合で現行にある URL が target では 404）は、判断の反映より先に実装（fail）をする。
    # 判断の反映は小さな変更の段から始まるが、実装がなければ finish が通らず、試行と段を使い切るだけなので。
    unbuilt = {r["slice"] for r in rows if r["status"] == "FAIL" and route_missing(r["slice"])}
    decides = [i for i in items if i["kind"].startswith("decide-") and i["slice"] in unbuilt]
    items = [i for i in items if i not in decides]
    fail_at = max((n for n, i in enumerate(items) if i["kind"] == "fail"), default=len(items) - 1)
    items[fail_at + 1:fail_at + 1] = decides
    # 答え待ちの問いが出ている仕事は取らない（同じところで止まるだけなので）
    asked = {q["item"] for q in inbox_questions() if not q["answer"] and q["item"]}
    # 答え待ちのバグの問いがあるスライスは、ほかの仕事も取らない（DEV_GUIDELINE「既存バグの扱い」: 次の工程に進めずに中断する）
    halted = halted_slices()
    return [i for i in items if i["key"] not in asked and i["slice"] not in halted]


def halted_slices() -> dict:
    """答え待ちの「種類: バグ」の問いがあるスライス → 問いのファイル名。"""
    return {q["slice"]: q["name"] for q in inbox_questions() if not q["answer"] and q["kind"].startswith("バグ")}


# claude -p に渡すモデルとエフォートの段。試行が通らないたびに1段上げ、段が尽きたら人間の番にする。
LADDER = [("sonnet", "medium"), ("opus", "high"), ("fable", "xhigh")]
# 仕事の種類ごとの最初の段。手順が決まっていて機械的なものは下から、legacy を読んで考えるものは中から。
START_RUNG = {
    "decide-approved": 0,  # target_expected を締める、小さな変更
    "msi": 0,              # 生き残りの一覧に対してテストを足す
    "decide-rejected": 1,  # legacy の挙動を読んで実装し直す
    "answer": 1,           # 問いへの人間の答えに従う
    "fail": 1,             # golden との違いの原因を legacy から探す
    "scenario": 1,         # シナリオを書いて採取する。後の全部の質を決める
    "global": 2,           # （まだない）共通コードの作業。影響が広い
    "rescue": 0,           # 捨てられたコミットを付け直して衝突を解く
    "rules": 1,            # 規則の変更の影響を全スライスで洗い出す。読むだけで直さない
    "rules-conform": 1,    # 変わった規則にスライスを合わせる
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
    """印が生きているか。期限（2時間）を過ぎたか、持ち主のプロセス（ループの pid。EA_CLAIM_PID で渡す）が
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
    """印を外す。slot を渡したときは、その slot が取った印だけを外す（同じループのほかの worker が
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
    # 同じスライスの仕事は同時に配らない（slice.json、divergences.json、同じコントローラを触るので、取り込みで衝突する）
    busy = {p.name.split("__")[0] for p in (shared_state_dir() / "claims").glob("*")
            if claim_alive(p.name.replace("__", "/", 1))} if (shared_state_dir() / "claims").exists() else set()
    items = [i for i in work_items() if not claim_alive(i["key"]) and i["slice"] not in busy
             and run_spec(i, attempts(i["key"]) + 1)]
    halted = halted_slices()
    if not items:
        print("NEXT: なし（AI が進められる仕事はない。判断待ちや、AI が通せなかった仕事は status に出る）")
    for slc, name in sorted(halted.items()):
        print(f"中断: {slc}（バグの問い {HANDOFF_REL}/{name} の答え待ち）")
    if not items:
        return
    item = items[0]
    if not peek and not take_claim(item["key"]):
        sys.exit("NEXT: ほかのセッションが同時に取った。もう一度流す")
    n = attempts(item["key"]) + 1
    if not peek:
        attempts_file(item["key"]).parent.mkdir(parents=True, exist_ok=True)
        attempts_file(item["key"]).write_text(str(n))
    spec = run_spec(item, n)
    meta = load_slice(item["slice"])[0]
    print(f"ITEM: {item['key']}{'（--peek: 印は付けていない）' if peek else ''}")
    print(f"題名: {item['title']}")
    print(f"理由: {item['why']}")
    print(f"やること: {item['todo']}")
    if item["kind"] == "rules":
        print("ファイル: 各スライスの contracts/slices/<slice>/slice.json（mutate に target のファイル）、docs/DEV_GUIDELINE.md、contracts/policies.json")
    else:
        print(f"ファイル: contracts/slices/{item['slice']}/、" + "、".join(f"target/{f}" for f in meta["mutate"] + meta["tests"]))
    legacy = legacy_brief(item["slice"], meta) if item["kind"] != "rules" else []
    if legacy:
        print("\n".join(legacy))
    elif meta.get("legacy_files"):
        print(f"現行: legacy/application/ の " + "、".join(meta["legacy_files"]))
    print(f"確かめる: scripts/migrate.sh check {item['slice']} --fast（作業中）")
    print(f"終える: scripts/migrate.sh finish {item['key']}")
    fb = f" --fallback-model {spec['fallback']}" if spec["fallback"] else ""
    print(f"実行: claude -p --model {spec['model']} --effort {spec['effort']}{fb} "
          f"--max-budget-usd {spec['budget']}（試行 {n}/{len(LADDER) - START_RUNG.get(item.get('kind'), 1)}。ループが使う）")
    if len(items) > 1:
        print(f"残り: {len(items) - 1}件")


def allow(args):
    """生き残りを許可リストに載せる。key は check の出力の key=。生き残りの一覧は var/reports/<slice>/mutants.json。"""
    if len(args) < 4:
        sys.exit("使い方: migrate.sh allow <slice> <key> <equivalent|unobservable> <理由...>\n"
                 + "\n".join(f"  {k}: {v}" for k, v in mutation_gate.REASONS.items()))
    slc, key, reason, why = args[0], args[1], args[2], " ".join(args[3:])
    load_slice(slc)
    state = load_json(REPORTS_DIR / slc / "mutants.json", {}) or {}
    surv = [x for x in state.get("survivors", []) if x.get("key") == key]
    if not surv:
        sys.exit(f"ALLOW: {slc} の生き残りに key={key} がない（scripts/migrate.sh check {slc} の出力の key= を使う）")
    path = mutation_gate.add_allowed(slc, surv[0], reason, why, datetime.now().strftime("%Y-%m-%d"))
    x = surv[0]
    print(f"ALLOWED: {key} {x['file']}:{x['line']} {x['mutator']}（{reason}）→ {path.relative_to(ROOT)}")


def verify(*args):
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
        git("stash", "push", "-u", "-q", "-m", "migrate.sh finish: HEAD の照合を数える", "--", "contracts", "target")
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
    """検証して通ればコミットし、印を外す。検証は 1) 自分のスライス（既定の diff） 2) 共通のコードを変えていれば
    _shared（diff） 3) 全スライスのゴールデン照合（HEAD のときから落ちていたものは数えない）。
    シナリオを書く仕事（<slice>/scenario）は実装を禁じているので、採取すると自分のスライスの照合は必ず落ちる。
    そのため自分のスライスの照合の失敗（と全スライスの照合の自分のスライスの分）は数えず、PHPUnit と
    ほかのスライスを壊していないことだけを見る（問い 2026-12-19-シナリオの仕事のfinishが通らない の答え A）。"""
    peek = "--peek" in args
    args = [a for a in args if a != "--peek"]
    if not args:
        sys.exit("使い方: migrate.sh finish <item> [--peek]（next が出した ITEM。--peek は検証だけでコミットも印の解除もしない）")
    key = args[0]
    slc = key.split("/")[0]
    # シナリオを書いたあとは work_items から消えるので、種類は key から見る
    scenario_item = slc != SHARED and key == f"{slc}/scenario"
    item = next((i for i in work_items() if i["key"] == key), None)
    title = item["title"] if item else key
    r, status = verify(slc)
    print(r.stdout.strip())
    if status not in ("PASS", "PENDING_CAPTURE"):
        summ = load_json(REPORTS_DIR / slc / "summary.json", {}) or {}
        if not (scenario_item and (summ.get("phpunit") or {}).get("ok")):
            sys.exit(f"FINISH: 検証が通らないのでコミットしない（{status}）。印は残す")
        print("FINISH: シナリオの仕事なので、自分のスライスの照合の失敗は数えない（PHPUnit は通った）")
    if slc != SHARED and shared_changed():
        r, st2 = verify(SHARED)
        print("\n".join(l for l in r.stdout.splitlines() if l.startswith(("MUTATION", "  ESCAPED", "  UNCOVERED", "STATUS", "  照合"))).replace("STATUS:", "STATUS(_shared):"))
        if st2 not in ("PASS", "PENDING_CAPTURE"):
            sys.exit(f"FINISH: 共通のコード（_shared）の検証が通らないのでコミットしない（{st2}）。印は残す")
    now_all = golden_all()
    # コミットのあとの基準（HEAD で落ちている照合）には自分のスライスの分も含めるので、now_all は残す
    now = {f for f in now_all if not f.startswith(f"{slc}/")} if scenario_item else now_all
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
    paths = [f"contracts/slices/{slc}", "target", HANDOFF_REL]
    if slc == SHARED:
        paths = ["contracts/slices", "target", HANDOFF_REL]
    if slc != SHARED and not rules.slice_meta(slc).get("rules_version"):
        rules.stamp([slc])  # 初めての finish: いまの規則で作ったスライスとして印を付ける
    git("add", "-A", "--", *paths, check=True)
    if git("diff", "--cached", "--quiet").returncode == 0:
        print("FINISH: 変更なし（コミットしない）")
    else:
        git("commit", "-q", "-m", f"ai-workflow: {title}\n\nItem: {key}", check=True)
        sha = git("rev-parse", "HEAD").stdout.strip()
        write_json(baseline_path(sha), {"failures": sorted(now_all), "at": time.time()})
        print(f"FINISH: コミットした {sha[:7]}")
    m = re.search(r"/rescue-([0-9a-f]{7,})$", key)
    if m:  # 付け直しで直ると rescue の仕事は work_items から消えるので、item ではなく key から記録する
        sha = git("rev-parse", "--verify", "-q", m.group(1) + "^{commit}").stdout.strip()
        rf = shared_state_dir() / "loop" / "rescued.json"
        write_json(rf, sorted(set(load_json(rf, []) or []) | {sha or m.group(1)}))
    if not os.environ.get("EA_CLAIM_PID"):  # ループの中では、ループが取り込みのあとで外す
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
    props = proposals.listing()
    print(f"判断待ち: {len(pend) + len(questions) + len(props)}件")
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
        print(f"\n[問い] {HANDOFF_REL}/{q}")
        if info[q]["reason"]:
            print(f"  AI が決められなかった理由: {info[q]['reason']}")
        if info[q]["plan"] and not info[q]["plan"].startswith("なし"):
            print(f"  ガイドラインに足す案: {info[q]['plan']}")
    prot = proposals.protected()
    for pr in props:
        why = "、".join(sorted({prot[k] for k in prot for f in pr["files"] if proposals.is_protected(f, {k: 1})}))
        print(f"\n[{pr['id']}] 保護ファイルの提案（{ago(pr['at'])}）: {pr['subject']}")
        print(f"  ファイル: {', '.join(pr['files'])}")
        if pr["why"]:
            print("  AI の理由: " + "\n    ".join(pr["why"].splitlines()[:5]))
        if why:
            print(f"  保護の理由: {why}")
        print(f"  答え: a で主ツリーに取り込む、b で捨てる（scripts/migrate.sh decide {pr['id']} a|b）")
        print("  差分:")
        print("\n".join("    " + l for l in proposals.show(pr).splitlines()))


def replay(args):
    if len(args) < 2:
        sys.exit("使い方: migrate.sh replay <slice> <scenario>")
    slc, name = args[0], args[1]
    meta, golden, divs = load_slice(slc)
    names = [x["name"] for x in meta["scenarios"]]
    if name not in names:
        sys.exit(f"シナリオがない: {name}（{', '.join(names)}）")
    for mode in ("legacy", "target"):
        subprocess.run([str(ROOT / "scripts" / "bootstrap.sh"), mode], cwd=ROOT, check=True, capture_output=True)
    out = {}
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


BOARD_KIND = {"scenario": "シナリオを書く", "fail": "実装", "decide-approved": "判断の反映", "decide-rejected": "判断の反映",
              "answer": "答えの反映", "msi": "変異を殺す", "rules": "規則の洗い出し", "rules-conform": "規則に合わせる",
              "rescue": "付け直し"}


def board(args):
    """スライスごとに、進め方の工程のどれが済んだかを TSV で出す（Excel にそのまま貼れる）。"""
    pending_, unreflected, rows, _ = collect()
    rows = {r["slice"]: r for r in rows}
    items = work_items()
    halted = halted_slices()
    rcur, runchecked, rimpacted = rules.stale()
    head = ["スライス", "1 シナリオ", "2 採取", "3 実装", "4 人間の判断", "5 反映", "6 変異", "7 規則の版", "完了",
            "照合", "MSI", "次の AI の仕事", "止まっている理由"]
    print("\t".join(head))
    for s in all_slices():
        meta, golden, divs = load_slice(s)
        r = rows.get(s, {})
        mine = [i for i in items if i["slice"] == s]
        kinds = {i["kind"] for i in mine}
        proposed = sum(1 for d in divs.values() if d.get("decision") == "proposed")
        unref = [did for did, _ in unreflected if did.startswith(f"DIV-{s[:3]}-")]
        msi = r.get("msi")
        if r.get("status") == "未検証":
            impl = mut = "未検証"
        else:
            impl = "済" if r.get("status") == "PASS" else "未"
            mut = "未検証" if msi is None else ("未" if "msi" in kinds else "済")
        rv = meta.get("rules_version")
        rule = "-" if not rv else "済" if rv == rcur else "未（直す）" if s in rimpacted else "未（洗い出し）"
        cols = ["済" if meta["scenarios"] and "scenario" not in kinds else "未",
                "未" if r.get("stale") or not golden else "済",
                impl,
                f"待ち {proposed}件" if proposed else "済",
                "未" if unref or kinds & {"decide-approved", "decide-rejected", "answer"} else "済",
                mut, rule]
        done = all(c in ("済", "-") for c in cols)
        why = []
        if s in halted:
            why.append(f"中断: バグの問い {halted[s]} の答え待ち")
        if proposed:
            why.append("人間の判断待ち（/decide）")
        if "未検証" in cols and not mine:
            why.append("検証の結果がない（check か夜間の検証が要る）")
        if rule.startswith("未（洗い出し"):
            why.append("全体の仕事「規則の洗い出し」待ち")
        elif not done and not mine and not proposed and s not in halted and "未検証" not in cols:
            why.append("仕事が出ていない")
        print("\t".join([s] + cols + ["済" if done else "未", f"{r.get('status', '未検証')}",
                                       "-" if msi is None else f"{msi:g}",
                                       "、".join(BOARD_KIND.get(i["kind"], i["kind"]) for i in mine) or "-",
                                       "。".join(why) or "-"]))
    shared = [i for i in items if i["slice"] == SHARED]
    if shared:
        print("\t".join(["全体"] + ["-"] * 10 + ["、".join(BOARD_KIND.get(i["kind"], i["kind"]) for i in shared), "-"]))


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
    elif cmd == "release":
        # 印を外す（ループが止めたセッションの後片付け。試行の数はそのまま）
        for key in args:
            release_claim(key, os.environ.get("EA_SLOT"))
    else:
        sys.exit(f"不明なコマンド: {cmd}")


if __name__ == "__main__":
    main()
