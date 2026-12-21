"""z-status の表（スライスごとの7工程と「次」）と、動いている z-drive・z-golden-mutate の一覧。推論は使わない。"""

from datetime import datetime
import json
import time

import mutation_gate
import rules
import stages
from ea import SHARED, all_slices, load_slice, pid_alive, shared_state_dir
from items import (RULES_MAX_DEFER_MIN, attempts, collect, halted_slices, halts, inbox_questions, rules_deferred, run_spec,
                   work_items)


def ago(ts: float) -> str:
    m = int((time.time() - ts) / 60)
    return f"{m}分前" if m < 60 else f"{m // 60}時間前" if m < 48 * 60 else f"{m // 1440}日前"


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
    head = ["スライス"] + stages.STAGES + ["殺した", "説明済み", "次"]
    table = [head]
    stale, any_rate = False, False
    for r in rows:
        slc = r["slice"]
        cells = list(r["state"]["stages"])
        kill, expl = mutation_cells(slc, r["state"])
        stale, any_rate = stale or kill.endswith("*"), any_rate or bool(kill)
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
        table.append([slc] + cells + [kill, expl, next_col])
    if "--tsv" in args:
        for row in table:
            print("\t".join(row))
        return
    widths = [max(display_width(row[i]) for row in table) for i in range(len(head))]
    for row in table:
        print("  ".join(c + " " * (widths[i] - display_width(c)) for i, c in enumerate(row)).rstrip())
    if any_rate:
        print("殺した = 3 変異で殺した ÷ 変異体、説明済み = （殺した＋許可）÷ 変異体。推移は ./z-status --history [<slice>]")
    if stale:
        print("* シナリオが変わったあとの値（recheck の前。流し直すと上がることがある）")


def mutation_cells(slice_id: str, st: dict):
    """z-status の「殺した」「説明済み」の列。記録がなければ空。シナリオが変わって recheck 前なら * を付ける。"""
    rec = st.get("mutation")
    if not rec or not rec.get("total"):
        return "", ""
    r = mutation_gate.rates(slice_id, rec, st.get("gate"))
    mark = "*" if st["stages"][stages.MUTATE] == stages.REDO else ""
    return mutation_gate.pct(r["killed_ratio"]) + mark, mutation_gate.pct(r["explained_ratio"]) + mark

