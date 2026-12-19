#!/usr/bin/env python3
"""sh の工程を、結果が古いスライスだけ流す。推論は使わない。何度流しても壊れない（同時に2つは動かない）。

  refresh.py [--list]
      数秒で終わる sh の工程: 2 採取（シナリオが変わった）→ 照合と PHPUnit（結果がない、入力が変わった）
      → lint（機械のレビュー。実装が変わった）。主ツリーで流す（スロット0。DB は初期化しない）。
      採取した golden.json は、z-drive の取り込みと同じロックの下でコミットする。
      z-drive は仕事を取る前に毎回これを流す。--list は流さずに一覧だけ出す。

  refresh.py mutate [--recreate] [--slices=<a,b,...>] [--until HH:MM]
      4 変異（scripts/migrate/z-golden-mutate.sh の中身）: 3 実装が ✓ で、6 レビューが済んで直す指摘がなく、
      変異の結果がない、または実装が変わったスライスを、1スライスずつ full で流す。
      レビューの前のスライスは流さない（レビューで実装を直すと変異をやり直すことになるので）。
      長い（1スライスで1時間かかることもある）ので夜に流す。
      --recreate: 結果を作り直す。結果が新しくても、3 実装が ✓ のスライスを全部流し直す（キャッシュを使わない。レビューの済み具合も見ない）。
      --slices: そのスライスだけ（legacy のコントローラー、スライスの名前、番号。scripts/ea.py の resolve_slices）。
      --until: その時刻を過ぎて終わりそうなら次のスライスに入らない（前回かかった時間で見積もる）。続きは次の回。
      生き残りは流さない。殺すか理由を書くのは z-drive の 5 finalize（生き残りだけの流し直しは数秒）。
      順番: 結果の古い順。AI が作業中のスライスは後回し。
      主ツリーで、スロット EA_MUTATE_SLOT（既定 9）を使う。流しているあいだに実装が変わったら結果を捨てる。
      EA_NOTIFY_CMD があれば、最後に結果の1行を標準入力で渡す。
"""

import fcntl
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta

import stages
from ea import ROOT, SHARED, all_slices, load_slice, resolve_slices, shared_state_dir, write_json

LOG_DIR = ROOT / "var" / "reports" / "refresh"


def note(msg):
    print(f"{datetime.now():%H:%M:%S} {msg}", flush=True)


def run(cmd, env=None, log=None):
    r = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True)
    if log:
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text(r.stdout + r.stderr, encoding="utf-8")
    return r


def lock(name):
    f = open(shared_state_dir() / f"{name}.lock", "w")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return None
    return f


def states():
    return {s: stages.slice_state(s) for s in all_slices() + [SHARED]}


def quick_jobs(st):
    order = {"golden": 0, "verify": 1, "lint": 2}
    jobs = [(step, s) for s, x in st.items() for step in x["sh"] if step in order]
    return sorted(jobs, key=lambda j: (order[j[0]], j[1]))


def quick(args):
    st = states()
    jobs = quick_jobs(st)
    if "--list" in args:
        for step, s in jobs:
            print(f"{step}\t{s}")
        return
    lk = lock("refresh")
    if lk is None:
        note("REFRESH: ほかの refresh が動いている")
        return
    env = dict(os.environ, EA_SLOT="0")  # 主ツリーのコンテナ（z-drive の worker のスロットは worker の作業ツリーを見ている）
    env.pop("COMPOSE_PROJECT_NAME", None)
    done, failed = 0, []
    captured = [s for step, s in jobs if step == "golden"]
    if captured:
        r = run([str(ROOT / "scripts" / "capture-golden.sh"), *captured], env, LOG_DIR / "capture.log")
        if r.returncode != 0:
            failed.append(f"採取（var/reports/refresh/capture.log）")
        else:
            files = [f"contracts/slices/{s}/golden.json" for s in captured]
            run([sys.executable, str(ROOT / "scripts" / "loop.py"), "commit", f"ai-workflow: ゴールデンの採取（{', '.join(captured)}）", *files], env)
            done += len(captured)
        st = states()  # 採取で照合の入力が変わった
        jobs = quick_jobs(st)
    for step, s in jobs:
        if step == "verify":
            run([str(ROOT / "scripts" / "verify-slice.sh"), s, "--mutation", "off"], env, LOG_DIR / f"verify-{s}.log")
            if "verify" in stages.slice_state(s)["sh"]:  # 結果が新しくならなかった（コンテナが落ちているなど）
                failed.append(f"照合 {s}（var/reports/refresh/verify-{s}.log）")
                continue
        elif step == "lint":
            r = run([str(ROOT / "scripts" / "migrate.sh"), "lint", s], env, LOG_DIR / f"lint-{s}.log")
            if r.returncode != 0:
                failed.append(f"lint {s}")
                continue
        else:
            continue
        done += 1
    if done or failed:
        note(f"REFRESH: {done} 件" + (f"、失敗: {', '.join(failed)}" if failed else ""))


def parse_until(v: str) -> float:
    h, m = (int(x) for x in v.split(":"))
    now = datetime.now()
    t = now.replace(hour=h, minute=m, second=0, microsecond=0)
    if t <= now:
        t += timedelta(days=1)
    return t.timestamp()


def claimed_slices():
    d = shared_state_dir() / "claims"
    return {p.name.split("__")[0] for p in d.glob("*")} if d.exists() else set()


def mutate_jobs(st, only=None, force=False):
    busy = claimed_slices()
    if force:
        cands = [x for s, x in st.items() if x["stages"][2] == stages.DONE and load_slice(s)[0].get("mutate")]
    else:
        cands = [x for x in st.values() if "mutate" in x["sh"] and x["stages"][5] == stages.DONE and not x["fixes"]]
    cands = [x for x in cands if not only or x["slice"] in only]

    def key(x):
        rec = x["mutation"] or {}
        return (x["slice"] in busy, rec.get("at") or 0)
    return sorted(cands, key=key)


def mutate(args):
    until, force, only = None, "--recreate" in args, []
    for n, a in enumerate(args):
        if a == "--until" and n + 1 < len(args):
            until = parse_until(args[n + 1])
        elif a.startswith("--until="):
            until = parse_until(a.split("=", 1)[1])
        elif a.startswith("--slices"):
            v = a.split("=", 1)[1] if "=" in a else (args[n + 1] if n + 1 < len(args) else "")
            found, unknown = resolve_slices(v.split(","))
            if unknown or any(not isinstance(x, str) for x in found):
                sys.exit(f"MUTATE: スライスに当たらない: {', '.join(unknown + [str(x.name) for x in found if not isinstance(x, str)])}")
            only += found
    lk = lock("mutate")
    if lk is None:
        sys.exit("MUTATE: ほかの z-golden-mutate が動いている")
    env = dict(os.environ, EA_SLOT=os.environ.get("EA_MUTATE_SLOT", "9"))
    env.pop("COMPOSE_PROJECT_NAME", None)
    today = datetime.now().strftime("%F")
    log_dir = LOG_DIR / today
    r = run([str(ROOT / "scripts" / "slot.sh"), "up"], env, log_dir / "slot.log")
    if r.returncode != 0:
        sys.exit(f"MUTATE: スロットを起こせない（{log_dir / 'slot.log'}）")
    state_f = shared_state_dir() / "mutate.json"
    done, left, tried = [], [], set()
    while True:
        jobs = [x for x in mutate_jobs(states(), only, force) if x["slice"] not in tried]
        if not jobs:
            break
        x = jobs[0]
        s = x["slice"]
        est = (x["mutation"] or {}).get("seconds") or 0
        if until and time.time() + est > until:
            left = [j["slice"] for j in jobs]
            note(f"MUTATE: {s} は前回 {est // 60} 分かかったので、終わりの時刻までに終わらない。ここで止める")
            break
        tried.add(s)
        note(f"MUTATE: {s}（前回 {est // 60} 分）")
        write_json(state_f, {"slice": s, "since": time.time(), "pid": os.getpid()})
        r = run([str(ROOT / "scripts" / "verify-slice.sh"), s, "--mutation", "full", *(["--no-cache"] if force else [])],
                env, log_dir / f"{s}.log")
        after = stages.slice_state(s)
        ok = after["stages"][3] == stages.DONE
        done.append(f"{s} {'✓' if ok else '失敗'}")
        note(f"  {'済' if ok else '結果なし（' + str(log_dir / (s + '.log')) + '）'}")
    state_f.unlink(missing_ok=True)
    summary = f"変異 {today}: {len(done)} スライス（{', '.join(done) or 'なし'}）" + (f"、次の回へ: {', '.join(left)}" if left else "")
    note(summary)
    if os.environ.get("EA_NOTIFY_CMD"):
        subprocess.run(["sh", "-c", os.environ["EA_NOTIFY_CMD"]], input=summary, text=True)


def main():
    args = sys.argv[1:]
    if args[:1] == ["mutate"]:
        mutate(args[1:])
    elif not args or args[0] == "--list":
        quick(args)
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
