#!/usr/bin/env python3
"""スライスの検証: ゴールデンとの一致、PHPUnit、ミューテーションテスト。

使い方: verify-slice.sh <slice> [--mutation off|diff|full] [--base <ref>]
  --mutation diff（既定）  base からの変更ファイルのうち、slice.json の mutate に入るものだけを変異させる。
                           slice.json の tests が変わっていれば、mutate の全ファイルを変異させる。
  --mutation full          mutate の全ファイル（夜間の verify-all が使う）
  --mutation off           一致確認と PHPUnit だけ
  --base                   diff の基準。既定は環境変数 EA_DIFF_BASE、なければ HEAD（未コミットの変更が対象）

標準出力は10行程度。詳細は var/reports/<slice>/ にあり、失敗したときだけ読む。
STATUS は PASS / FAIL / PENDING_CAPTURE（ゴールデン未採取のシナリオがあり、ほかは通った）。
"""

import argparse
import os
import re
import subprocess
import sys

from ea import ROOT, REPORTS_DIR, TARGET_BASE, http_call, load_slice, scenarios_hash, sh, write_json, load_json

MIN_MSI = float(os.environ.get("EA_MIN_MSI", "85"))
THREADS = os.environ.get("EA_TEST_THREADS", "4")


def normalize_volatile(obj, fields):
    if not fields:
        return obj
    if isinstance(obj, list):
        return [normalize_volatile(x, fields) for x in obj]
    if isinstance(obj, dict):
        return {
            k: ("<VOLATILE>" if isinstance(v, str) and v != "" else v) if k in fields else normalize_volatile(v, fields)
            for k, v in obj.items()
        }
    return obj


def check_diverged(actual, expected):
    if actual["status"] != expected["status"]:
        return False, f"status expected={expected['status']} actual={actual['status']}"
    body = actual["body"]
    for key in ("body_contains", "body_subset"):
        for k, v in expected.get(key, {}).items():
            if not isinstance(body, dict) or body.get(k) != v:
                return False, f"{key} mismatch on {k}"
    if "body_first_subset" in expected:
        if not isinstance(body, list) or not body or not isinstance(body[0], dict):
            return False, "body_first_subset expected non-empty JSON list"
        for k, v in expected["body_first_subset"].items():
            if body[0].get(k) != v:
                return False, f"body_first_subset mismatch on {k}"
    return True, "ok"


def parity(meta, golden, divergences):
    sh(str(ROOT / "scripts" / "bootstrap.sh"), "target", check=True, stdout=subprocess.DEVNULL)
    res = {"strict": [0, 0], "diverged": [0, 0], "pending": 0, "proposed": 0, "failures": []}
    fields = set(meta.get("volatile_fields", []))
    snaps = golden.get("snapshots", {})
    for sc in meta["scenarios"]:
        if sc["mode"] == "strict" and sc["name"] not in snaps:
            res["pending"] += 1
            continue
        actual = http_call(TARGET_BASE, sc["method"], sc["path"], sc["auth"], sc.get("body"))
        if sc["mode"] == "strict":
            res["strict"][1] += 1
            exp = snaps[sc["name"]]
            if actual["status"] == exp["status"] and normalize_volatile(actual["body"], fields) == normalize_volatile(exp["body"], fields):
                res["strict"][0] += 1
            else:
                res["failures"].append({"scenario": sc["name"], "mode": "strict", "expected": exp, "actual": actual})
        else:
            res["diverged"][1] += 1
            div = divergences.get(sc.get("divergence_id"))
            if div is None:
                res["failures"].append({"scenario": sc["name"], "mode": "diverged", "reason": f"unknown divergence_id {sc.get('divergence_id')}"})
                continue
            if div["decision"] == "proposed":
                res["proposed"] += 1
            ok, reason = check_diverged(actual, div["target_expected"])
            if ok:
                res["diverged"][0] += 1
            else:
                res["failures"].append({"scenario": sc["name"], "mode": "diverged", "divergence_id": sc["divergence_id"], "reason": reason, "actual": actual})
    return res


def changed_files(base: str):
    """base からの変更（未コミットと未追跡を含む）。target/ からの相対パス。"""
    out = set()
    for cmd in (["git", "diff", "--name-only", "--relative", base, "--", "."], ["git", "ls-files", "--others", "--exclude-standard", "."]):
        r = subprocess.run(cmd, cwd=ROOT / "target", capture_output=True, text=True, check=True)
        out.update(line.strip() for line in r.stdout.splitlines() if line.strip())
    return out


def phpunit(meta, report_dir):
    flt = "|".join(os.path.splitext(os.path.basename(t))[0] for t in meta["tests"])
    r = sh("docker", "compose", "exec", "-T", "-e", "EA_TEST_DB_PREPARED=1", "target-app",
           "php", "artisan", "test", f"--filter={flt}", capture_output=True, text=True)
    (report_dir / "phpunit.log").write_text(r.stdout + r.stderr, encoding="utf-8")
    m = re.search(r"Tests:\s+(?:\d+ failed, )?(\d+)\s+passed", re.sub(r"\x1b\[[0-9;]*m", "", r.stdout))
    passed = int(m.group(1)) if m else 0
    return {"ok": r.returncode == 0 and passed > 0, "passed": passed}


def mutation(meta, mode, base, report_dir):
    # テストは絞らない。テストのパスを Infection に渡すと、そのテストが通らない行の変異体が黙って除かれる。
    # 速さは --only-covering-test-cases（変異した行を通るテストだけを流す）で確保する。
    if mode == "off":
        return {"ok": True, "mode": "off", "skipped": "off"}
    files = list(meta["mutate"])
    if mode == "diff":
        changed = changed_files(base)
        if not changed.intersection(meta["tests"]):
            files = [f for f in files if f in changed]
        if not files:
            return {"ok": True, "mode": "diff", "skipped": f"no changed mutate files since {base}"}
    cmd = (
        "rm -f /tmp/infection-summary.json /tmp/infection.log && "
        f"php -d pcov.enabled=1 ./vendor/bin/infection {' '.join(files)} "
        f"--threads={THREADS} --min-msi={MIN_MSI} --min-covered-msi={MIN_MSI} --only-covering-test-cases --no-progress --show-mutations"
    )
    for name in ("infection-summary.json", "infection.log"):
        (report_dir / name).unlink(missing_ok=True)  # 失敗したときに前回の結果を読まないように
    r = sh("docker", "compose", "exec", "-T", "-e", "EA_TEST_DB_PREPARED=1", "target-app", "sh", "-c", cmd, capture_output=True, text=True)
    (report_dir / "infection-stdout.log").write_text(r.stdout + r.stderr, encoding="utf-8")
    for name in ("infection-summary.json", "infection.log"):
        sh("docker", "compose", "cp", f"target-app:/tmp/{name}", str(report_dir / name), capture_output=True)
    stats = (load_json(report_dir / "infection-summary.json", {}) or {}).get("stats", {})
    total = stats.get("totalMutantsCount", 0)
    initial_failed = "Project tests must be in a passing state" in r.stdout + r.stderr or (r.returncode != 0 and total == 0)
    return {
        "initial_tests_failed": initial_failed,
        "ok": r.returncode == 0 and total > 0,
        "mode": mode,
        "files": files,
        "msi": stats.get("msi", 0),
        "covered_msi": stats.get("coveredCodeMsi", 0),
        "killed": stats.get("killedCount", 0),
        "escaped": stats.get("escapedCount", 0),
        "not_covered": stats.get("notCoveredCount", 0),
        "total": total,
    }


def main():
    ap = argparse.ArgumentParser(add_help=True)
    ap.add_argument("slice")
    ap.add_argument("--mutation", choices=["off", "diff", "full"], default="diff")
    ap.add_argument("--base", default=os.environ.get("EA_DIFF_BASE", "HEAD"))
    a = ap.parse_args()

    meta, golden, divergences = load_slice(a.slice)
    report_dir = REPORTS_DIR / a.slice
    report_dir.mkdir(parents=True, exist_ok=True)

    stale = golden.get("scenarios_hash") != scenarios_hash(meta["scenarios"])
    p = parity(meta, golden, divergences)
    pu = phpunit(meta, report_dir)
    mu = mutation(meta, a.mutation, a.base, report_dir)

    parity_ok = not p["failures"]
    ok = parity_ok and pu["ok"] and mu["ok"]
    status = "FAIL" if not ok else ("PENDING_CAPTURE" if p["pending"] or stale else "PASS")
    write_json(report_dir / "summary.json", {"slice": a.slice, "status": status, "golden_stale": stale, "parity": p, "phpunit": pu, "mutation": mu})

    s, d = p["strict"], p["diverged"]
    print(f"SLICE: {a.slice}")
    print(f"PARITY: strict {s[0]}/{s[1]}, diverged {d[0]}/{d[1]}, pending_capture {p['pending']}{' (golden stale)' if stale else ''}, proposed {p['proposed']}")
    for f in p["failures"][:3]:
        print(f"  DIFF: {f['scenario']} ({f['mode']}) {f.get('reason', '')}".rstrip())
    print(f"PHPUNIT: {pu['passed']} passed {'PASS' if pu['ok'] else 'FAIL'}")
    if "skipped" in mu:
        print(f"MUTATION: SKIP ({mu['skipped']})")
    else:
        if mu.get("initial_tests_failed"):
            print("  MUTATION_ERROR: Infection の初回のテスト実行が失敗した（どこかのテストが落ちている）。var/reports/<slice>/infection-stdout.log")
        print(f"MUTATION({mu['mode']}): MSI {mu['msi']}% covered {mu['covered_msi']}% (killed={mu['killed']}, escaped={mu['escaped']}, uncovered={mu['not_covered']}, total={mu['total']}, min={MIN_MSI:g}%) {'PASS' if mu['ok'] else 'FAIL'}")
    print(f"REPORT: var/reports/{a.slice}/summary.json")
    print(f"STATUS: {status}")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
