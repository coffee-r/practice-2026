#!/usr/bin/env python3
"""スライスの検証: ゴールデンとの一致と PHPUnit（数秒）。変異は legacy の側（scripts/legacy_mutate.py）。

使い方: verify-slice.sh <slice>|_shared [--http]
       verify-slice.sh --golden-all   全スライスのゴールデン照合だけ（約1秒。finish が使う）
  --http   一致確認を、PHPUnit の中（tests/Golden）でなく HTTP で target のサーバーに対して行う。
           スロットの DB を初期化する。PHPUnit の照合を疑うときだけ使う

_shared: 共通のコード（data/contracts/slices/_shared/slice.json の mutate）の持ち主。全テストと全スライスの照合を流す。

一致確認は既定で target/tests/Golden/GoldenScenarioTest.php（PHPUnit の中で再生）。HTTP の照合と
13スライスで同じ結果になることを確かめてから置き換えた（docs/design/REDESIGN.md の「工程」）。

詳細は var/reports/<slice>/ にあり、失敗したときだけ読む。summary.json には入力と実装のハッシュを書く
（scripts/stages.py が結果の新しさを見る）。
STATUS は PASS / FAIL / PENDING_CAPTURE（ゴールデン未採取のシナリオがあり、ほかは通った）。
strict のシナリオは 一致 / 不一致。現行と変えてよい違いは divergences.json に書く。
"""

import argparse
import json
import os
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

from ea import (ROOT, REPORTS_DIR, SHARED, TARGET_BASE, all_slices, http_call, input_hash,
                load_slice, normalize_volatile, scenarios_hash, sh, write_json)
from stages import impl_hash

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


def compact_failure(f, body_max=2000):
    """summary.json に書く失敗を短くする。Laravel の例外の trace（1件で数十フレーム）は読む人の役に立たず、
    ルートがないだけで数百 KB になるので落とす。長い本文（HTML）は先頭だけ残す。"""
    act = f.get("actual")
    if not isinstance(act, dict):
        return f
    body = act.get("body")
    if isinstance(body, dict) and isinstance(body.get("trace"), list):
        body = {k: v for k, v in body.items() if k != "trace"} | {"trace": f"（{len(body['trace'])} フレーム略）"}
    if isinstance(body, str) and len(body) > body_max:
        body = body[:body_max] + f"…（{len(body)} 文字のうち先頭 {body_max}）"
    return f | {"actual": act | {"body": body}}


def parity_http(slice_id, meta, golden, divergences):
    """HTTP で target のサーバーに対して照合する（--http）。スロットの DB を初期化する（slice.json の seeds も入れる）。"""
    sh(str(ROOT / "scripts" / "bootstrap.sh"), "target", check=True, stdout=subprocess.DEVNULL,
       env=dict(os.environ, EA_SEED_SLICE=slice_id))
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


def dc_exec(cmd: str, env=None, input_text=None):
    args = ["docker", "compose", "exec", "-T", "-e", "EA_TEST_DB_PREPARED=1"]
    for k, v in (env or {}).items():
        args += ["-e", f"{k}={v}"]
    args += ["target-app", "sh", "-c", cmd]
    return sh(*args, capture_output=True, text=True, input=input_text)


def test_names(paths):
    return [os.path.splitext(os.path.basename(t))[0] for t in paths]


def run_phpunit(slices, tests, report_dir, tag="phpunit", extra_env=None):
    """ゴールデン照合（slices に絞る）と tests を1回の PHPUnit で流す。tests が None なら全テスト。
    戻り値: (照合の結果 {slice: parity}, PHPUnit の結果 {ok, passed, failed, failed_tests})"""
    tmp = f"/tmp/ea-{tag}-{os.getpid()}"
    if tests is None:
        flt = ""
    else:
        names = (["GoldenScenarioTest"] if slices else []) + test_names(tests)
        flt = "--filter='" + "|".join(names) + "'"
    r = dc_exec(
        f"rm -f {tmp}.json {tmp}.xml; php vendor/bin/phpunit --no-progress --colors=never {flt} --log-junit {tmp}.xml; "
        f"rc=$?; echo '@@JUNIT@@'; cat {tmp}.xml 2>/dev/null; echo '@@GOLDEN@@'; cat {tmp}.json 2>/dev/null; rm -f {tmp}.json {tmp}.xml; exit $rc",
        env={"EA_GOLDEN_SLICES": ",".join(slices) or "-", "EA_GOLDEN_REPORT": f"{tmp}.json", **(extra_env or {})},
    )
    out, _, rest = r.stdout.partition("@@JUNIT@@")
    junit, _, gold = rest.partition("@@GOLDEN@@")
    (report_dir / f"{tag}.log").write_text(out + r.stderr, encoding="utf-8")
    passed, failed = 0, []
    try:
        for tc in ET.fromstring(junit.strip()).iter("testcase"):
            if "GoldenScenarioTest" in (tc.get("class") or tc.get("file") or ""):
                continue
            if tc.find("failure") is not None or tc.find("error") is not None:
                failed.append(f"{tc.get('class', '').rsplit(chr(92), 1)[-1]}::{tc.get('name')}")
            elif tc.find("skipped") is None:
                passed += 1
    except ET.ParseError:
        failed.append("PHPUnit が結果を出さなかった（phpunit.log）")
    try:
        golden = json.loads(gold.strip() or "{}")
    except json.JSONDecodeError:
        golden = {}
    ok = not failed and (passed > 0 or tests == [])
    return golden, {"ok": ok, "passed": passed, "failed": len(failed), "failed_tests": failed[:10]}


def golden_all():
    """全スライスのゴールデン照合だけを流し、落ちたシナリオを1行ずつ出す（finish が使う）。
    結果は var/reports/golden-all.json（{"failures": ["<slice>/<scenario>", ...], "pending": n}）。"""
    report_dir = REPORTS_DIR / "_golden-all"
    report_dir.mkdir(parents=True, exist_ok=True)
    gold, _ = run_phpunit(all_slices(), [], report_dir, tag="golden-all")
    fails = sorted(f"{s}/{f['scenario']}" for s, g in gold.items() for f in g["failures"])
    fails += [f"{s}/(照合が結果を出さなかった)" for s in all_slices() if s not in gold]
    pend = sum(g["pending"] for g in gold.values())
    write_json(REPORTS_DIR / "golden-all.json", {"failures": fails, "pending": pend})
    print(f"GOLDEN_ALL: {len(gold)} スライス、落ちたシナリオ {len(fails)} 件、未採取 {pend} 件")
    for f in fails:
        print(f"  FAIL: {f}")
    sys.exit(1 if fails else 0)


def main():
    if sys.argv[1:2] == ["--golden-all"]:
        return golden_all()
    ap = argparse.ArgumentParser(add_help=True)
    ap.add_argument("slice")
    ap.add_argument("--http", action="store_true")
    a = ap.parse_args()
    shared = a.slice == SHARED

    meta, golden, divergences = load_slice(a.slice)
    report_dir = REPORTS_DIR / a.slice
    report_dir.mkdir(parents=True, exist_ok=True)

    stale = golden.get("scenarios_hash") != scenarios_hash(meta["scenarios"], meta.get("seeds")) and not shared
    if shared:
        # 全テストと全スライスの照合。スライスの照合の失敗はそのスライスの仕事なので、_shared の失敗にはしない
        gold, pu = run_phpunit(all_slices(), None, report_dir)
        p = {"strict": [0, 0], "diverged": [0, 0], "pending": 0, "proposed": 0, "failures": []}
        for g in gold.values():
            for k in ("strict", "diverged"):
                p[k] = [p[k][0] + g[k][0], p[k][1] + g[k][1]]
            p["pending"] += g["pending"]
            p["proposed"] += g["proposed"]
    else:
        gold, pu = run_phpunit([] if a.http else [a.slice], meta["tests"], report_dir)
    if not shared and a.http:
        p = parity_http(a.slice, meta, golden, divergences)
    elif not shared:
        p = gold.get(a.slice) or {"strict": [0, 0], "diverged": [0, 0], "pending": 0, "proposed": 0,
                                  "failures": [{"scenario": "(GoldenScenarioTest)", "mode": "error", "reason": "照合のテストが結果を出さなかった（var/reports/<slice>/phpunit.log）"}]}
    parity_ok = not p["failures"]
    p["failures"] = [compact_failure(f) for f in p["failures"]]
    ok = parity_ok and pu["ok"]
    status = "FAIL" if not ok else ("PENDING_CAPTURE" if p["pending"] or stale else "PASS")
    write_json(report_dir / "summary.json", {"slice": a.slice, "status": status, "golden_stale": stale, "parity": p, "phpunit": pu,
                                             "input_hash": input_hash(a.slice, meta),
                                             "impl_hash": impl_hash(a.slice, meta), "at": time.time()})

    s, d = p["strict"], p["diverged"]
    print(f"SLICE: {a.slice}")
    print(f"PARITY{'(http)' if a.http else ''}: strict 一致 {s[0]}、不一致 {s[1] - s[0]} / {s[1]}, diverged {d[0]}/{d[1]}, pending_capture {p['pending']}{' (golden stale)' if stale else ''}, proposed {p['proposed']}")
    for f in p["failures"][:3]:
        print(f"  DIFF: {f['scenario']} ({f['mode']}) {f.get('reason', '')}".rstrip())
    print(f"PHPUNIT: {pu['passed']} passed {'PASS' if pu['ok'] else 'FAIL'}")
    for t in pu["failed_tests"][:3]:
        print(f"  FAILED: {t}")
    print(f"REPORT: var/reports/{a.slice}/summary.json")
    print(f"STATUS: {status}")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
