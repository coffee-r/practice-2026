#!/usr/bin/env python3
"""scripts/migrate.sh の Python の入口。推論は使わない。中身は役割ごとに分けてある:
  items.py（仕事の導出、モデルの段、着手の印）、finish.py（検証とコミット）、board.py（z-status の表）。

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
  migrate.py finish <item> [--peek] [--note <本文>]
                                            検証して通ればコミットし、印を外す。--peek は検証だけ。
                                            --note はコミットの本文に足す（調べ方や取りこぼしの記録）
  migrate.py allow <slice> <key>|<file>::<method> <equivalent|unobservable|time> --tried=<試したこと> <理由...>
                                            legacy の変異の生き残りを許可リスト（allowed-mutants.json）に載せる。
                                            <file>::<method> はそのメソッドの生き残り全部
  migrate.py release <item>...              印を外す（z-drive の後片付け）
"""

from datetime import datetime
import json
import os
import subprocess
import sys
import time

import mutation_gate
import rules
import stages
from board import board, next_steps, status
from ea import (HANDOFF_REL, LEGACY_BASE, ROOT, SLICES_DIR, TARGET_BASE, all_slices, git, http_call, integrate_lock, legacy_lock,
                load_json, load_slice, shared_state_dir, write_json)
from finish import finish
from items import (LADDER, START_RUNG, attempts, attempts_file, claim_alive, collect, find_divergence, halted_slices, inbox_questions,
                   release_claim, run_spec, slice_of, take_claim, task_prompt_path, work_items)
import handoff


ANSWERS = {
    "a": "approved", "approve": "approved", "approved": "approved", "採用": "approved",
    "b": "rejected", "reject": "rejected", "rejected": "rejected", "却下": "rejected",
}


def commit(path, message, enabled):
    """判断の記録をコミットする。呼び手が integrate_lock() を持っていること
    （z-drive の取り込みと同時に主ツリーの index を触ると、どちらかが index.lock で落ちる）。"""
    if not enabled:
        return
    rel = str(path.relative_to(ROOT))
    git("add", "--", rel, check=True)
    git("commit", "-q", "-m", message, "--", rel, check=True)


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
        print("現行: legacy/application/ の " + "、".join(meta["legacy_files"]))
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
