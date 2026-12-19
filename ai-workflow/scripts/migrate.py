#!/usr/bin/env python3
"""scripts/migrate.sh の Python の部品。推論は使わない。

  migrate.py status [--all]                 いまの状態を短く出す。--all はスライスごとの表も
  migrate.py decide <ID> <a|b> [補足...] [--no-commit]
                                            差分の判断を記録する。a=差分を採用、b=却下（現行のまま）
  migrate.py decide --policy <文> [--no-commit]
                                            方針を contracts/policies.json に記録する

仕事の状態は契約と git から導く（保存しない）:
  判断待ち   divergences.json の decision が proposed
  未反映     decision が rejected（記録を消してシナリオを strict に戻す仕事が残っている）
             decision が approved なのに、その ID を diverged で使うシナリオがない
"""

from datetime import datetime
import subprocess
import sys
import time

from ea import ROOT, REPORTS_DIR, SLICES_DIR, all_slices, load_json, load_slice, scenarios_hash, write_json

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
    for s in all_slices():
        meta, golden, divs = load_slice(s)
        used = {sc.get("divergence_id") for sc in meta["scenarios"] if sc["mode"] == "diverged"}
        for did, d in divs.items():
            if d.get("decision") == "proposed":
                pending.append((did, d.get("target_behavior", "")))
            elif d.get("decision") == "rejected" or (d.get("decision") == "approved" and did not in used):
                unreflected.append((did, d.get("decision")))
        stale = golden.get("scenarios_hash") != scenarios_hash(meta["scenarios"])
        sp = REPORTS_DIR / s / "summary.json"
        summ = load_json(sp)
        if summ is None:
            rows.append({"slice": s, "status": "未検証", "msi": None, "stale": stale, "mtime": None})
            continue
        mu = summ.get("mutation", {})
        msi = None if "skipped" in mu else mu.get("msi")
        if msi is None:
            # 最後の検証が変異なし（--fast）なら、最後に変異を流したときの値を使う
            msi = (load_json(REPORTS_DIR / s / "infection-summary.json", {}) or {}).get("stats", {}).get("msi")
        rows.append({
            "slice": s,
            "status": summ.get("status", "?"),
            "msi": msi,
            "stale": stale,
            "mtime": sp.stat().st_mtime,
        })
    questions = sorted(p.name for p in (ROOT / "tasks" / "inbox").glob("*.md") if "日報" not in p.name)
    return pending, unreflected, rows, questions


def status(args):
    pending, unreflected, rows, questions = collect()
    state = shared_state_dir()
    pid_file = state / "loop.pid"
    if pid_file.exists():
        print(f"ループ: 動作中（pid {pid_file.read_text().strip()}）")
    else:
        print("ループ: 停止中")

    n = len(pending) + len(questions)
    print(f"判断待ち: {n}件" + (f"（差分 {len(pending)}、問い {len(questions)}）→ /decide で答える" if n else ""))
    for did, what in pending[:5]:
        print(f"  {did}: {what[:60]}")
    for q in questions[:5]:
        print(f"  tasks/inbox/{q}")
    if unreflected:
        print(f"未反映の判断: {len(unreflected)}件（AI の仕事）")

    ok = [r for r in rows if r["status"] in ("PASS", "PENDING_CAPTURE")]
    times = [r["mtime"] for r in rows if r["mtime"]]
    when = f"、最古の結果は{ago(min(times))}" if times else ""
    msis = [r for r in rows if r["msi"] is not None]
    low = min(msis, key=lambda r: r["msi"]) if msis else None
    print(f"検証: {len(ok)}/{len(rows)} 通過{when}" + (f"、MSI の最低 {low['msi']}%（{low['slice']}）" if low else ""))
    for r in rows:
        if r not in ok:
            print(f"  {r['slice']}: {r['status']}")
    stale = [r["slice"] for r in rows if r["stale"]]
    if stale:
        print(f"ゴールデンの採取待ち: {', '.join(stale)}")

    claims = sorted(p.name for p in (state / "claims").glob("*")) if (state / "claims").exists() else []
    if claims:
        print(f"着手中: {', '.join(claims)}")
    if git("status", "--porcelain", "--", "docs/human").stdout.strip():
        print("注意: docs/human に未コミットの変更がある（AI のセッションには見えない）")

    if "--all" in args:
        print()
        print(f"{'slice':30s} {'status':16s} {'msi':>7s} golden")
        for r in rows:
            msi = "-" if r["msi"] is None else f"{r['msi']}"
            print(f"{r['slice']:30s} {r['status']:16s} {msi:>7s} {'採取待ち' if r['stale'] else 'ok'}")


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
        pid = f"POL-{len(data) + 1:03d}"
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
    path, data = find_divergence(did)
    if path is None:
        sys.exit(f"見つからない: {did}（contracts/slices/*/divergences.json）")
    before = data[did].get("decision")
    data[did]["decision"] = decision
    data[did]["decided_at"] = today
    if note:
        data[did]["decision_note"] = note
    else:
        data[did].pop("decision_note", None)
    write_json(path, data)
    label = "採用" if decision == "approved" else "却下"
    commit(path, f"ai-workflow: 判断 {did} {label}", do_commit)
    print(f"DECIDED: {did} {before} -> {decision}" + (f"（{note}）" if note else ""))


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    cmd, args = sys.argv[1], sys.argv[2:]
    if cmd == "status":
        status(args)
    elif cmd == "decide":
        decide(args)
    else:
        sys.exit(f"不明なコマンド: {cmd}")


if __name__ == "__main__":
    main()
