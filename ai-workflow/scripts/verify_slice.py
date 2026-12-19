#!/usr/bin/env python3
"""スライスの検証: ゴールデンとの一致、PHPUnit、ミューテーションテスト。

使い方: verify-slice.sh <slice>|_shared [--mutation off|full|recheck] [--http] [--no-cache]
       verify-slice.sh --golden-all   全スライスのゴールデン照合だけ（約1秒。finish が使う）
  --mutation off（既定）   一致確認と PHPUnit だけ（数秒）。AI のセッションと finish はこれだけを使う
  --mutation full          mutate の全ファイルを変異させる（4 の工程。sh が夜間に流す: scripts/migrate.sh mutate --stale）。
                           結果は工程の記録（scripts/stages.py の mutation.json）になり、実装のハッシュに結び付く
  --mutation recheck       最後の full の生き残りだけを Infection の --id で流し直す（5 finalize。生き残りの数だけ時間がかかる）。
                           実装が full のときから変わっていれば失敗にする（full からやり直す）
  --http                   一致確認を、PHPUnit の中（tests/Golden）でなく HTTP で target のサーバーに対して行う。
                           スロットの DB を初期化する。PHPUnit の照合を疑うときだけ使う
  --no-cache               入力のハッシュが前回と同じでも full を流す

キャッシュ: full の結果は入力（mutate のファイル、テスト、slice.json、golden.json、divergences.json。ea.input_hash）の
ハッシュに結び付け、$GIT_COMMON_DIR/ai-workflow/cache/mutation/ に置いて作業ツリーをまたいで使い回す。

_shared: 共通のコード（contracts/slices/_shared/slice.json の mutate）の持ち主。スライスの変異には入れない。
全テストと全スライスのゴールデン照合で殺す。照合が落ちているスライスは、初回のテスト実行が止まるので殺すのに使わない
（表示して、_shared の失敗にはしない。そのスライスの仕事として next に出る）。

一致確認は既定で target/tests/Golden/GoldenScenarioTest.php（PHPUnit の中で再生）。HTTP の照合と
13スライスで同じ結果になることを確かめてから置き換えた（docs/design/REDESIGN.md の進み具合）。

標準出力は10〜20行。生き残った変異体は1件1行で出す（infection.log は読まなくてよい）。
詳細は var/reports/<slice>/ にあり、失敗したときだけ読む。summary.json には入力と実装のハッシュを書く
（scripts/stages.py が結果の新しさを見る）。
STATUS は PASS / FAIL / PENDING_CAPTURE（ゴールデン未採取のシナリオがあり、ほかは通った）。
"""

import argparse
import json
import os
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

from ea import (ROOT, REPORTS_DIR, SHARED, TARGET_BASE, all_slices, http_call, input_hash, load_json, load_slice,
                scenarios_hash, sh, shared_state_dir, write_json)
from mutation_gate import enclosing_method, gate_config, judge, mutant_key
from stages import impl_hash, mutation_record, write_mutation_record

MIN_MSI = float(os.environ.get("EA_MIN_MSI", "85"))
THREADS = os.environ.get("EA_TEST_THREADS", "8")
MAX_SURVIVOR_LINES = 15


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


def parity_http(meta, golden, divergences):
    """HTTP で target のサーバーに対して照合する（--http）。スロットの DB を初期化する。"""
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


def infection(files, report_dir, tag, golden_slices, extra=""):
    """Infection を流し、JSON の結果を返す。ログは report_dir/infection-<tag>.{json,log}。
    golden_slices: 初回のテスト実行と変異体を殺すのに使うゴールデン照合のスライス。ほかのスライスの照合が
    落ちていても（判断待ちや、直している最中）、このスライスの変異を止めないように絞る。"""
    tmp = f"/tmp/ea-inf-{tag}-{os.getpid()}"
    cmd = (
        f"php -d pcov.enabled=1 ./vendor/bin/infection {' '.join(files)} "
        f"--threads={THREADS} --only-covering-test-cases --no-progress --show-mutations "
        f"--logger-json={tmp}.json --logger-text={tmp}.log --min-msi=0 --min-covered-msi=0 {extra}; "
        f"rc=$?; echo '@@JSON@@'; cat {tmp}.json 2>/dev/null; rm -rf {tmp}.json {tmp}.log; exit $rc"
    )
    r = dc_exec(cmd, env={"EA_GOLDEN_SLICES": ",".join(golden_slices)})
    out, _, js = r.stdout.partition("@@JSON@@")
    (report_dir / f"infection-{tag}.log").write_text(out + r.stderr, encoding="utf-8")
    try:
        data = json.loads(js.strip())
    except json.JSONDecodeError:
        data = None
    if data is not None:
        write_json(report_dir / f"infection-{tag}.json", data)
    initial_failed = "Project tests must be in a passing state" in out + r.stderr
    return data, initial_failed


def survivor(m, kind):
    """変異体を1行で表せる形にする。key は許可リスト（mutation_gate）と突き合わせる、行番号によらない名前。"""
    mut = m["mutator"]
    path = mut["originalFilePath"].replace("/var/www/html/", "")
    minus = next((l[1:].strip() for l in m.get("diff", "").splitlines() if l.startswith("-") and not l.startswith("---")), "")
    plus = next((l[1:].strip() for l in m.get("diff", "").splitlines() if l.startswith("+") and not l.startswith("+++")), "")
    line = mut["originalStartLine"]
    method = enclosing_method(ROOT / "target" / path, line)
    return {"id": m["id"], "kind": kind, "file": path, "line": line, "mutator": mut["mutatorName"], "method": method,
            "key": mutant_key(path, method, mut["mutatorName"], minus, plus), "minus": minus[:300], "plus": plus[:300]}


def survivors_of(data):
    out = [survivor(m, "escaped") for m in data.get("escaped", [])]
    out += [survivor(m, "uncovered") for m in data.get("uncovered", [])]
    return out


DETECTED = ("killed", "timeouted", "errored", "killedByStaticAnalysis", "syntaxErrors")


def msi_of(total, survivors, uncovered):
    if not total:
        return 0.0, 0.0
    covered = total - uncovered
    msi = round(100 * (total - survivors) / total, 2)
    cov = round(100 * (covered - (survivors - uncovered)) / covered, 2) if covered else 0.0
    return msi, cov


def cache_path(slice_id, h):
    return shared_state_dir() / "cache" / "mutation" / slice_id / f"{h}.json"


def full_result(state, mutate, cached=False):
    surv = state["survivors"]
    msi, cov = msi_of(state["total"], len(surv), state["uncovered"])
    return {"ok": msi >= MIN_MSI and cov >= MIN_MSI and state["total"] > 0, "mode": "full", "files": mutate,
            "msi": msi, "covered_msi": cov, "killed": state["total"] - len(surv),
            "escaped": sum(1 for s in surv if s["kind"] == "escaped"), "not_covered": state["uncovered"],
            "total": state["total"], "survivors": surv, "cached": cached}


def mutation(meta, mode, report_dir, golden_slices, slice_id, use_cache=True):
    # テストは絞らない。テストのパスを Infection に渡すと、そのテストが通らない行の変異体が黙って除かれる。
    # 速さは --only-covering-test-cases（変異した行を通るテストだけを流す）で確保する。
    if mode == "off":
        return {"ok": True, "mode": "off", "skipped": "off"}
    mutate = list(meta["mutate"])
    if not mutate:
        return {"ok": True, "mode": mode, "skipped": "mutate が空", "survivors": []}
    h, imp = input_hash(slice_id, meta), impl_hash(slice_id, meta)

    if mode == "full":
        cp = cache_path(slice_id, h)
        cached = load_json(cp) if use_cache else None
        if cached:
            state = {**cached, "impl_hash": imp}
            write_mutation_record(slice_id, state)
            write_json(report_dir / "mutants.json", state)
            return full_result(state, mutate, cached=True)
        t0 = time.time()
        data, initial_failed = infection(mutate, report_dir, "full", golden_slices)
        if data is None:
            return {"ok": False, "mode": "full", "initial_tests_failed": initial_failed, "survivors": [], "notes": ["Infection が結果を出さなかった"]}
        st = data["stats"]
        state = {"at": time.time(), "seconds": round(time.time() - t0), "files": mutate, "total": st["totalMutantsCount"],
                 "uncovered": st["notCoveredCount"], "survivors": survivors_of(data), "input_hash": h, "impl_hash": imp}
        if impl_hash(slice_id, meta) != imp or input_hash(slice_id, meta) != h:
            # 流しているあいだに実装かテストが変わった（取り込みが入った）。この結果はどの版のものとも言えない
            return {"ok": False, "mode": "full", "survivors": [], "notes": ["流しているあいだに入力が変わったので結果を捨てた"]}
        write_json(cp, state)
        write_mutation_record(slice_id, state)
        write_json(report_dir / "mutants.json", state)
        write_json(report_dir / "infection-summary.json", data)
        return full_result(state, mutate)

    # recheck: 最後の全体の結果の生き残りだけを --id で流し直す（5 finalize で足したテストが殺したかを見る）。
    # 実装が同じなら Infection の ID も同じ。実装が変わっていれば全体からやり直す（4 の工程、夜間）
    rec = mutation_record(slice_id)
    if not rec or rec.get("impl_hash") != imp:
        return {"ok": False, "mode": "recheck", "survivors": [],
                "notes": ["変異の全体の結果がいまの実装のものでない（4 の工程。scripts/migrate.sh mutate --stale か check --full）"]}
    old = [s for s in rec.get("survivors", []) if s["file"] in mutate]
    killed = 0
    if old:
        ids = " ".join(f"--id={s['id']}" for s in old)
        data, initial_failed = infection(sorted({s["file"] for s in old}), report_dir, "recheck", golden_slices, extra=ids)
        if data is None:
            return {"ok": False, "mode": "recheck", "initial_tests_failed": initial_failed, "survivors": old, "notes": ["Infection が結果を出さなかった"]}
        detected = {m["id"] for k in DETECTED for m in data.get(k, [])}
        keep = [s for s in old if s["id"] not in detected]
        killed = len(old) - len(keep)
        rec["survivors"] = keep
        rec["uncovered"] = sum(1 for s in keep if s["kind"] == "uncovered")
        rec["rechecked_at"] = time.time()
        write_mutation_record(slice_id, rec)
        write_json(report_dir / "mutants.json", rec)
    res = full_result(rec, mutate)
    res.update({"mode": "recheck", "rechecked": len(old), "newly_killed": killed})
    return res


def survivor_line(s):
    tag = {"escaped": "ESCAPED", "uncovered": "UNCOVERED"}[s["kind"]] + ("?" if s.get("stale") else "")
    key = f" key={s['key']}" if s.get("key") else ""
    return f"  {tag}: {s['file']}:{s['line']} {s['mutator']}  - {s['minus'][:100]}  + {s['plus'][:100]}  [--id={s['id']}{key}]"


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
    ap.add_argument("--mutation", choices=["off", "full", "recheck"], default="off")
    ap.add_argument("--http", action="store_true")
    ap.add_argument("--no-cache", action="store_true")
    a = ap.parse_args()
    shared = a.slice == SHARED

    meta, golden, divergences = load_slice(a.slice)
    report_dir = REPORTS_DIR / a.slice
    report_dir.mkdir(parents=True, exist_ok=True)

    stale = golden.get("scenarios_hash") != scenarios_hash(meta["scenarios"]) and not shared
    excluded = []
    if shared:
        # 全テストと全スライスの照合。落ちている照合のスライスは変異を殺すのに使わない
        gold, pu = run_phpunit(all_slices(), None, report_dir)
        golden_slices = [s for s in all_slices() if s in gold and not gold[s]["failures"]]
        excluded = [s for s in all_slices() if s not in golden_slices]
        p = {"strict": [0, 0], "diverged": [0, 0], "pending": 0, "proposed": 0, "failures": [], "excluded": excluded}
        for g in gold.values():
            for k in ("strict", "diverged"):
                p[k] = [p[k][0] + g[k][0], p[k][1] + g[k][1]]
            p["pending"] += g["pending"]
            p["proposed"] += g["proposed"]
    else:
        golden_slices = [a.slice]
        gold, pu = run_phpunit([] if a.http else [a.slice], meta["tests"], report_dir)
    if not shared and a.http:
        p = parity_http(meta, golden, divergences)
    elif not shared:
        p = gold.get(a.slice) or {"strict": [0, 0], "diverged": [0, 0], "pending": 0, "proposed": 0,
                                  "failures": [{"scenario": "(GoldenScenarioTest)", "mode": "error", "reason": "照合のテストが結果を出さなかった（var/reports/<slice>/phpunit.log）"}]}
    mu = mutation(meta, a.mutation, report_dir, golden_slices, a.slice, use_cache=not a.no_cache)
    cfg = gate_config()
    mu = judge(a.slice, mu, cfg)

    parity_ok = not p["failures"]
    ok = parity_ok and pu["ok"] and mu["ok"]
    status = "FAIL" if not ok else ("PENDING_CAPTURE" if p["pending"] or stale else "PASS")
    write_json(report_dir / "summary.json", {"slice": a.slice, "status": status, "golden_stale": stale, "parity": p, "phpunit": pu,
                                             "mutation": mu, "input_hash": input_hash(a.slice, meta),
                                             "impl_hash": impl_hash(a.slice, meta), "at": time.time()})

    s, d = p["strict"], p["diverged"]
    print(f"SLICE: {a.slice}")
    print(f"PARITY{'(http)' if a.http else ''}: strict {s[0]}/{s[1]}, diverged {d[0]}/{d[1]}, pending_capture {p['pending']}{' (golden stale)' if stale else ''}, proposed {p['proposed']}")
    for f in p["failures"][:3]:
        print(f"  DIFF: {f['scenario']} ({f['mode']}) {f.get('reason', '')}".rstrip())
    if excluded:
        print(f"  照合が落ちているので変異を殺すのに使わない: {', '.join(excluded)}")
    print(f"PHPUNIT: {pu['passed']} passed {'PASS' if pu['ok'] else 'FAIL'}")
    for t in pu["failed_tests"][:3]:
        print(f"  FAILED: {t}")
    if "skipped" in mu:
        if mu["skipped"] != "off":
            print(f"MUTATION: SKIP ({mu['skipped']})")
    else:
        if mu.get("initial_tests_failed"):
            print("  MUTATION_ERROR: Infection の初回のテスト実行が失敗した（どこかのテストが落ちている）。var/reports/<slice>/infection-*.log")
        if "msi" not in mu:
            print(f"MUTATION({mu['mode']}): {'、'.join(mu.get('notes', []))} FAIL")
        else:
            cached = "、キャッシュ（入力が同じ）" if mu.get("cached") else ""
            again = (f"生き残り {mu['rechecked']} 件を流し直して {mu['newly_killed']} 件を殺した。"
                     if mu["mode"] == "recheck" else "")
            print(f"MUTATION({mu['mode']}): {again}MSI {mu['msi']}% covered {mu['covered_msi']}% (survivors={len(mu['survivors'])}, total={mu['total']}, {'割合は参考' if mu.get('gate') == 'allowlist' else f'min={MIN_MSI:g}%'}{cached}) {'PASS' if mu['ok'] else 'FAIL'}")
    surv = mu.get("survivors", [])
    if "unexplained" in mu:
        # 殺すか理由を書く（allowlist）: 説明のない生き残りだけを出す
        print(f"GATE(allowlist、{cfg['source']}): 生き残り {len(surv)} 件のうち 許可 {mu['allowed']} 件、説明なし {mu['unexplained']} 件"
              + f" {'PASS' if mu['ok'] else 'FAIL'}")
        if mu["allowed_too_many"]:
            print(f"  注意: 許可が変異体の {mu['allowed_ratio']:.0%}（上限の目安 {cfg['max_allowed_ratio']:.0%}）。人間が見る（status に出る）")
        if mu["allow_stale"]:
            print(f"  古い許可 {len(mu['allow_stale'])} 件（もう生き残っていない。allowed-mutants.json から消す）: {', '.join(mu['allow_stale'][:5])}")
        if mu["allow_invalid"]:
            print(f"  形の合わない許可 {len(mu['allow_invalid'])} 件（reason か why がない。数えていない）: {', '.join(mu['allow_invalid'][:5])}")
        if mu["unexplained"]:
            print("  殺すテストを足すか、等価・外から見えないなら scripts/migrate.sh allow <slice> <key> <reason> <理由> で許可する")
        surv = mu["unexplained_survivors"]
    for x in surv[:MAX_SURVIVOR_LINES]:
        print(survivor_line(x))
    if len(surv) > MAX_SURVIVOR_LINES:
        print(f"  …ほか {len(surv) - MAX_SURVIVOR_LINES} 件（var/reports/{a.slice}/mutants.json）")
    print(f"REPORT: var/reports/{a.slice}/summary.json")
    print(f"STATUS: {status}")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
