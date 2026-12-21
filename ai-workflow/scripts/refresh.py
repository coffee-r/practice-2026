#!/usr/bin/env python3
"""sh の工程を、結果が古いスライスだけ流す。推論は使わない。何度流しても壊れない
（refresh は同時に2つは動かない。mutate はスロット w1..w8 で同時に流せる）。

  refresh.py [--list]
      z-drive が仕事を取る前に毎回流す sh の工程: 2 採取（シナリオが変わった）→ 照合と PHPUnit（入力が変わった）
      → lint（実装が変わった）。数秒で終わるものだけ流す（3 変異の全体と生き残りの流し直しは mutate）。
      主ツリーで流す（スロット0。target の DB は初期化しない）。採取した golden.json は取り込みと同じロックの下でコミットする。
      --list は流さずに一覧だけ出す。

  refresh.py mutate [--recreate] [--slices=<a,b,...>] [--until HH:MM]
      3 変異（./z-golden-mutate の中身）: 2 採取が ✓ で、legacy の変異の結果がない、legacy の範囲か変異の作り方が
      変わったスライス（full）、およびシナリオが変わって生き残りの流し直しが要るスライス（recheck）を、1スライスずつ流す。
      z-drive と並行して流せる（変異用の legacy は採取用と別なので、採取も止めない）。実装はこれが終わるまで始まらない。
      z-drive と同じく、別のターミナルから何本でも流せる。空いているスロット w1..w8 を取り（変異用の legacy も
      そのスロットを使う）、ほかが流しているスライスと、流し始めたあとにほかが流し終えたスライスは飛ばす。
      --recreate: 結果があっても、採取が ✓ のスライスを全部流し直す。
      --slices: そのスライスだけ（legacy のコントローラー、スライスの名前、番号。scripts/ea.py の resolve_slices）。
      --until: その時刻を過ぎて終わりそうなら次のスライスに入らない（前回かかった時間で見積もる）。続きは次の回。
      生き残りを殺すシナリオを足すのは z-drive の AI（<slice>/cover）。
      EA_NOTIFY_CMD があれば、最後に結果の1行を標準入力で渡す。
"""

import fcntl
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta

import stages
from ea import ROOT, SHARED, all_slices, resolve_slices, shared_state_dir, write_json

LOG_DIR = ROOT / "var" / "reports" / "refresh"


def note(msg):
    print(f"{datetime.now():%H:%M:%S} {msg}", flush=True)


def run(cmd, env=None, log=None, stream=False, echo=True):
    """stream=True はログに1行ずつ書く（端末でなくても tail -f で途中経過が見える）。echo=False なら画面には出さない。"""
    if not stream:
        r = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True)
        if log:
            log.parent.mkdir(parents=True, exist_ok=True)
            log.write_text(r.stdout + r.stderr, encoding="utf-8")
        return r
    out = []
    if log:
        log.parent.mkdir(parents=True, exist_ok=True)
    with (open(log, "w", encoding="utf-8") if log else open(os.devnull, "w")) as fh:
        p = subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             text=True, errors="replace", bufsize=1)
        assert p.stdout
        for line in p.stdout:
            out.append(line)
            fh.write(line)
            fh.flush()
            if echo:
                sys.stdout.write(line)
                sys.stdout.flush()
        rc = p.wait()
    return subprocess.CompletedProcess(cmd, rc, "".join(out), "")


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
            failed.append("採取（var/reports/refresh/capture.log）")
        else:
            files = [f"data/contracts/slices/{s}/golden.json" for s in captured]
            run([sys.executable, str(ROOT / "scripts" / "loop.py"), "commit", f"ai-workflow: ゴールデンの採取（{', '.join(captured)}）", *files], env)
            done += len(captured)
        st = states()  # 採取で照合の入力が変わった
        jobs = quick_jobs(st)
    for step, s in jobs:
        if step == "verify":
            run([str(ROOT / "scripts" / "verify-slice.sh"), s], env, LOG_DIR / f"verify-{s}.log")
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


def mutate_jobs(st, only=None, force=False):
    """3 変異を流すスライス: (mode, state)。mode は "recheck"（生き残りの流し直し）または "full"（全体）。
    recheck を先にし、同じ中では結果の古い順。"""
    import legacy_mutate
    out = []
    for s, x in st.items():
        if s == SHARED or x["stages"][stages.CAPTURE] != stages.DONE or (only and s not in only):
            continue
        rec = x["mutation"]
        if force or rec is None or rec.get("legacy_hash") != legacy_mutate.legacy_hash(legacy_mutate.targets(s)):
            out.append(("full", x))
        elif "recheck" in x["sh"]:
            out.append(("recheck", x))
    return sorted(out, key=lambda pair: (0 if pair[0] == "recheck" else 1, (pair[1]["mutation"] or {}).get("at") or 0))


def _estimate_mutate_sec(mode: str, rec, avg_sec: float) -> float:
    if not rec or not rec.get("seconds"):
        return avg_sec
    sec = float(rec["seconds"])
    if mode == "recheck" and rec.get("total"):
        ratio = min(1.0, max(0.1, len(rec.get("survivors") or []) / rec["total"]))
        return max(30.0, sec * ratio)
    return sec


def _size_label(slice_id):
    """初回の変異で目安の代わりに出す数。変異体の数 × シナリオの数がおおよその手間。"""
    try:
        import legacy_mutate
        from ea import load_slice
        n_mut = len(legacy_mutate.mutants(legacy_mutate.targets(slice_id)))
        n_sc = len(load_slice(slice_id)[0]["scenarios"])
        return f"変異体 {n_mut} 件 × シナリオ {n_sc} 件"
    except Exception as e:  # 数えられなくても変異は流す
        return f"件数を数えられない（{type(e).__name__}）"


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
    # z-drive と同じく、空いているスロット（w1..w8）を取る。ほかの z-golden-mutate と同時に流してよい
    import legacy_mutate
    wk, lk = None, None
    for n in range(1, legacy_mutate.MAX_SLOTS + 1):
        lk = lock(f"mutate-w{n}")
        if lk is not None:
            wk = n
            break
    if wk is None:
        sys.exit(f"MUTATE: 空いているスロットがない（{legacy_mutate.MAX_SLOTS} 本動いている）")
    def say(msg):  # 同じログに複数の worker が書くので、番号を付ける
        note(f"[w{wk}] {msg}")
    started = time.time()
    today = datetime.now().strftime("%F")
    log_dir = LOG_DIR / today
    state_f = shared_state_dir() / f"mutate-w{wk}.json"
    done, left = [], []
    jobs = mutate_jobs(states(), only, force)
    known = [x["mutation"]["seconds"] for _, x in jobs if (x.get("mutation") or {}).get("seconds")]
    avg_sec = (sum(known) / len(known)) if known else 180
    if jobs and sys.stdout.isatty():
        total_est = sum(_estimate_mutate_sec(mode, x.get("mutation"), avg_sec) for mode, x in jobs)
        eta_all = datetime.fromtimestamp(time.time() + total_est).strftime("%H:%M")
        say(f"MUTATE: 対象 {len(jobs)} スライス（目安 約{max(1, int(round(total_est / 60)))}分・全体終了予測 {eta_all}）")
    for n, (mode, x) in enumerate(jobs):
        s = x["slice"]
        est = _estimate_mutate_sec(mode, x.get("mutation"), 0)
        if until and time.time() + est > until:
            left = [j[1]["slice"] for j in jobs[n:]]
            say(f"MUTATE: {s} は目安 {int(est) // 60} 分かかるので、終わりの時刻までに終わらない。ここで止める")
            break
        sl = lock(f"mutate-slice-{s}")
        if sl is None:
            say(f"MUTATE: {s} はほかの z-golden-mutate が流している。飛ばす")
            continue
        cur_rec = stages.legacy_mutation(s) or {}
        if max(cur_rec.get("at") or 0, cur_rec.get("rechecked_at") or 0) >= started:
            sl.close()
            say(f"MUTATE: {s} はほかの z-golden-mutate が流し終えた。飛ばす")
            continue
        est_s = est or avg_sec
        eta_ts = time.time() + est_s
        mode_label = "recheck" if mode == "recheck" else "full"
        if est:
            prev_label = f"目安 約{max(1, int(round(est_s / 60)))} 分・終了予測 {datetime.fromtimestamp(eta_ts):%H:%M}"
        else:  # 初回は前回の時間がない。ほかのスライスの平均は当てにならない（変異の数で数十倍違う）ので、数だけ出す
            prev_label = f"初回のため目安なし・{_size_label(s)}"
        say(f"MUTATE: [{n + 1}/{len(jobs)}] {s} [{mode_label}]（{prev_label}）途中経過: tail -f {log_dir / (s + '.log')}")
        write_json(state_f, {"slice": s, "mode": mode_label, "since": time.time(), "pid": os.getpid(), "eta": eta_ts, "worker": wk,
                             "pending_slices": [j[1]["slice"] for j in jobs[n + 1:]]})
        r = run([sys.executable, str(ROOT / "scripts" / "legacy_mutate.py"), mode, s],
                dict(os.environ, EA_MUTANT_LANE=str(wk)), log_dir / f"{s}.log", stream=True, echo=sys.stdout.isatty())
        sl.close()
        line = next((l for l in r.stdout.splitlines() if l.startswith("LEGACY_MUTATION:")), None)
        done.append(f"{s} {'✓' if line else '失敗'}")
        if line and not sys.stdout.isatty():
            say(f"  {line}")
        elif not line:
            last = next((l.strip() for l in reversed(r.stdout.splitlines()) if l.strip()), "出力なし")
            say(f"  結果なし: {last[:200]}（{log_dir / (s + '.log')}）")
    state_f.unlink(missing_ok=True)
    summary = f"変異 {today}: {len(done)} スライス（{', '.join(done) or 'なし'}）" + (f"、次の回へ: {', '.join(left)}" if left else "")
    say(summary)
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
