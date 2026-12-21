#!/usr/bin/env python3
"""3 変異の続き: 説明のない生き残りを殺す入力を、推論を使わずに探してシナリオに足す（z-golden-mutate が流す）。

  legacy_mutate.py が full か recheck のあとで呼ぶ（単独では legacy_mutate.py probe <slice>）。

やること:
1. 説明のない生き残りの差分（minus）から数の定数を取る（`$count >= 5` なら 5）。
2. そのスライスの strict のシナリオを元に、数、日付、日時の項目（body、クエリ、パスの数の部分）を1つずつ
   「元の値の前後、0、取った定数の前後」に置き換えた入力（候補）を作る。どの項目が比較に効くかは見ない（総当たり）。
3. 候補を元のシナリオの直後に挟んで（同じ DB の状態で）元のソースで2回流す（応答が揺れる候補は捨てる。
   元のソースでも golden と揺れるシナリオは元にしない）。
4. 生き残りの変異体を1つずつ当てて同じように流し、元と応答が違う候補を「当たり」とする。
5. 当たりを少ない数で多くの変異体を殺せる順に選び、シナリオとして slice.json の元のシナリオの直後に足す
   （名前は probe_）。採取（capture-golden.sh）して、既存のシナリオの golden が変わっていなければ
   slice.json と golden.json をコミットする（変わったら足さずに戻す）。そのあと legacy_mutate.py が
   生き残りだけを流し直す（recheck）。当たりの出なかった生き残りは、AI のシナリオ作り（<slice>/cover）に回る。

足したシナリオは現行の応答を golden にするので、target が合わなければ移植の取りこぼし（照合の失敗として次の仕事になる）。
時間の上限は EA_PROBE_SECONDS（既定 600 秒。まだ試していない生き残りから順に試す）、候補の数の上限は EA_PROBE_MAX_VARIANTS（既定 120）、
1回に足すシナリオの上限は EA_PROBE_MAX_ADD（既定 20）。EA_PROBE=0 なら流さない。
"""

import json
import os
import re
import subprocess
import sys
import time
import urllib.parse
from datetime import datetime, timedelta

import mutation_gate
from ea import ROOT, SLICES_DIR, load_slice, scenarios_hash

PROBE_SECONDS = float(os.environ.get("EA_PROBE_SECONDS", "600"))
MAX_VARIANTS = int(os.environ.get("EA_PROBE_MAX_VARIANTS", "120"))
MAX_ADD = int(os.environ.get("EA_PROBE_MAX_ADD", "20"))
MAX_CONSTS = 8
# 境界や数を変える変異（先に試す）。名前は Infection の mutator
BOUNDARY = re.compile(r"LessThan|GreaterThan|Equal|Identical|Increment|Decrement|Plus|Minus|Number|Round|Ceil|Floor|"
                      r"Modulus|Division|Multiplication|Spread|ArrayItem|Ternary|IfNegation|Coalesce", re.I)
NUM = re.compile(r"^-?\d+(\.\d+)?$")
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
DATETIME = re.compile(r"^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(:\d{2})?$")


def enabled() -> bool:
    return os.environ.get("EA_PROBE", "1") != "0"


def constants(survivors) -> list:
    """生き残りの差分に出てくる数（よく出る順、MAX_CONSTS まで）。"""
    seen = {}
    for s in survivors:
        for m in re.finditer(r"(?<![\w$.])-?\d+(?:\.\d+)?(?![\w.])", s.get("minus", "")):
            v = float(m.group(0)) if "." in m.group(0) else int(m.group(0))
            if abs(v) <= 10 ** 7:
                seen[v] = seen.get(v, 0) + 1
    return [v for v, _ in sorted(seen.items(), key=lambda kv: -kv[1])][:MAX_CONSTS]


def _num_candidates(v, consts):
    out = []
    for c in [v - 1, v + 1, 0, *[x for c in consts for x in (c - 1, c, c + 1)]]:
        c = round(c, 6) if isinstance(c, float) else c
        if c != v and c not in out:
            out.append(c)
    return out


def _value_candidates(v, consts):
    """1つの値の置き換え候補。型は元に合わせる（数の文字列は文字列のまま）。"""
    if isinstance(v, bool) or v is None:
        return []
    if isinstance(v, (int, float)):
        return _num_candidates(v, consts)
    if not isinstance(v, str):
        return []
    if NUM.match(v):
        n = float(v) if "." in v else int(v)
        return [str(c) for c in _num_candidates(n, consts)]
    if DATE.match(v):
        d = datetime.strptime(v, "%Y-%m-%d")
        return [(d + timedelta(days=k)).strftime("%Y-%m-%d") for k in (-1, 1)]
    if DATETIME.match(v):
        sep = "T" if "T" in v else " "
        fmt = f"%Y-%m-%d{sep}%H:%M" + (":%S" if v.count(":") == 2 else "")
        d = datetime.strptime(v, fmt)
        return [(d + delta).strftime(fmt) for delta in (timedelta(days=-1), timedelta(days=1),
                                                         timedelta(hours=-1), timedelta(hours=1))]
    return []


def _leaves(obj, path=()):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from _leaves(v, path + (k,))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _leaves(v, path + (i,))
    else:
        yield path, obj


def _set(obj, path, value):
    obj = json.loads(json.dumps(obj))
    cur = obj
    for p in path[:-1]:
        cur = cur[p]
    cur[path[-1]] = value
    return obj


def _slug(x) -> str:
    return re.sub(r"[^0-9A-Za-z]+", "_", str(x)).strip("_")[:24] or "v"


def variants(meta, golden, consts, skip=()) -> list:
    """候補のシナリオ。シナリオと項目ごとの候補を交互に並べ、MAX_VARIANTS で切る。
    skip（元のソースでも golden と揺れるシナリオ）は元にしない。"""
    snaps = golden.get("snapshots", {})
    groups = []
    for sc in meta["scenarios"]:
        if (sc.get("mode") != "strict" or sc["name"] not in snaps or sc["name"].startswith("probe_")
                or sc["name"] in skip):
            continue
        base = {k: sc.get(k) for k in ("method", "path", "auth", "body")}
        if sc.get("cache"):  # キャッシュの値で届く経路は、候補にも同じ値を入れる
            base["cache"] = sc["cache"]
        url = urllib.parse.urlsplit(sc["path"])
        # body の値
        if isinstance(sc.get("body"), (dict, list)):
            for path, v in _leaves(sc["body"]):
                groups.append([(sc["name"], ".".join(map(str, path)), c, dict(base, body=_set(sc["body"], path, c)))
                               for c in _value_candidates(v, consts)])
        # クエリの値
        q = urllib.parse.parse_qsl(url.query, keep_blank_values=True)
        for i, (k, v) in enumerate(q):
            cs = _value_candidates(v, consts)
            items = []
            for c in cs:
                nq = q[:i] + [(k, str(c))] + q[i + 1:]
                items.append((sc["name"], k, c, dict(base, path=urllib.parse.urlunsplit(url._replace(query=urllib.parse.urlencode(nq))))))
            groups.append(items)
        # パスの数の部分（/api/v1/customers/4 の 4）
        segs = url.path.split("/")
        for i, seg in enumerate(segs):
            if seg and NUM.match(seg):
                items = []
                for c in _value_candidates(seg, consts):
                    ns = segs[:i] + [str(c)] + segs[i + 1:]
                    items.append((sc["name"], f"path{i}", c, dict(base, path=urllib.parse.urlunsplit(url._replace(path="/".join(ns))))))
                groups.append(items)
    groups = [g for g in groups if g]
    out, seen = [], set()
    while groups and len(out) < MAX_VARIANTS:  # シナリオと項目を交互に（1つの項目に偏らない）
        nxt = []
        for g in groups:
            src, field, val, req = g.pop(0)
            sig = json.dumps(req, sort_keys=True, ensure_ascii=False)
            if sig not in seen and len(out) < MAX_VARIANTS:
                seen.add(sig)
                out.append({"from": src, "field": field, "value": val, **req})
            if g:
                nxt.append(g)
        groups = nxt
    return out


def pick(hits: dict) -> list:
    """当たり {候補の番号: {変異体の key}} から、少ない数で多くを殺す順に選ぶ（貪欲法）。"""
    left = set().union(*hits.values()) if hits else set()
    chosen = []
    while left and len(chosen) < MAX_ADD:
        best = max(hits, key=lambda i: (len(hits[i] & left), -i))
        if not hits[best] & left:
            break
        chosen.append(best)
        left -= hits[best]
    return chosen


def insert_scenarios(text: str, added: list) -> str:
    """slice.json の scenarios で、足すシナリオをそれぞれ元のシナリオ（"_after" の名前）の直後に入れる
    （採取でも元と同じ DB の状態で流れる）。ほかの部分の書式は変えない（差分を小さく保つ）。"""
    dec = json.JSONDecoder()
    m = re.search(r'"scenarios"\s*:\s*\[', text)
    if not m:
        raise ValueError("slice.json に scenarios がない")
    pos, ends = m.end(), {}
    indent, last = "    ", m.end()
    while True:
        while pos < len(text) and text[pos] in " \t\r\n,":
            pos += 1
        if text[pos] == "]":
            break
        line_start = text.rfind("\n", 0, pos) + 1
        indent = text[line_start:pos] if text[line_start:pos].strip() == "" else indent
        obj, pos = dec.raw_decode(text, pos)
        ends[obj.get("name")] = pos
        last = pos

    def block(sc):
        return "\n".join(indent + line for line in json.dumps(sc, indent=2, ensure_ascii=False).splitlines()).lstrip()

    by_pos = {}
    for sc in added:
        at = ends.get(sc.get("_after"), last)
        by_pos.setdefault(at, []).append({k: v for k, v in sc.items() if k != "_after"})
    out, prev = [], 0
    for at in sorted(by_pos):
        out.append(text[prev:at])
        for sc in by_pos[at]:
            out.append(",\n" + indent + block(sc))
        prev = at
    out.append(text[prev:])
    return "".join(out)


def run(slice_id, rec, lm) -> int:
    """探して足す。戻り値は足したシナリオの数（足したらコミット済み。呼び元が recheck する）。
    lm は legacy_mutate モジュール（変異用の legacy を起こしてから呼ぶ）。rec["probe"] に試した記録を書く
    （AI の cover の仕事と許可の理由が読む）。"""
    if not enabled():
        return 0
    before = set((rec.get("probe") or {}).get("tried") or [])
    rec["probe"] = {"at": time.time(), "candidates": 0, "tried": sorted(before), "found": 0}
    meta, golden, _ = load_slice(slice_id)
    g = mutation_gate.judge(slice_id, rec)
    surv = [s for s in g["unexplained_survivors"]]
    if not surv:
        return 0
    # まだ試していないもの、境界の変異（比較の演算子、数の増減）、行を通るものの順に試す
    surv.sort(key=lambda s: (s["key"] in before, 0 if BOUNDARY.search(s.get("mutator", "")) else 1,
                             0 if s["kind"] == "escaped" else 1))
    consts = constants(surv)
    cands = variants(meta, golden, consts, skip=set(rec.get("unstable") or []))
    if not cands:
        lm.note(f"PROBE: {slice_id} 数や日時の項目を持つシナリオがないので、候補を作れなかった（{len(surv)} 件は AI へ）")
        return 0
    t0 = time.time()
    extra = [{k: c[k] for k in ("method", "path", "auth", "body", "from", "cache") if k in c} for c in cands]
    base1 = lm.play_extra(meta, extra)
    base2 = lm.play_extra(meta, extra)
    stable = [i for i in range(len(cands)) if base1[i] == base2[i] and not str(base1[i]).startswith("ERR:")]
    if not stable:
        lm.note(f"PROBE: {slice_id} 候補 {len(cands)} 件がどれも元のソースで揺れた（{len(surv)} 件は AI へ）")
        return 0
    by_key = {m["key"]: m for m in lm.mutants(lm.targets(slice_id))}
    hits, tried = {}, 0
    rec["probe"]["candidates"] = len(stable)
    for s in surv:
        if time.time() - t0 > PROBE_SECONDS:
            break
        m = by_key.get(s["key"])
        if m is None:
            continue
        tried += 1
        if s["key"] not in before:
            rec["probe"]["tried"].append(s["key"])
        with lm.applied(m):
            try:
                got = lm.play_extra(meta, extra)
            except RuntimeError:
                continue
        for i in stable:
            if got[i] != base1[i]:
                hits.setdefault(i, set()).add(s["key"])
    chosen = pick(hits)
    killed = set().union(*(hits[i] for i in chosen)) if chosen else set()
    lm.note(f"PROBE: {slice_id} 生き残り {len(surv)} 件のうち {tried} 件に候補 {len(stable)} 件を試し、"
            f"{len(killed)} 件を殺す入力を {len(chosen)} 件見つけた（{int(time.time() - t0)}秒）")
    rec["probe"]["found"] = len(killed)
    if not chosen:
        return 0
    names = {sc["name"] for sc in meta["scenarios"]}
    added = []
    for i in chosen:
        c = cands[i]
        name = f"probe_{_slug(c['from'])}_{_slug(c['field'])}_{_slug(c['value'])}"
        k = 2
        while name in names:
            name, k = f"{name}_{k}", k + 1
        names.add(name)
        added.append({"_after": c["from"], "name": name, "method": c["method"], "path": c["path"], "auth": c["auth"], "body": c["body"],
                      **({"cache": c["cache"]} if c.get("cache") else {}), "mode": "strict",
                      "note": f"変異の生き残りを殺す境界の入力（scripts/boundary_probe.py が {c['from']} の {c['field']} を置き換えた）"})
    path = SLICES_DIR / slice_id / "slice.json"
    path.write_text(insert_scenarios(path.read_text(encoding="utf-8"), added), encoding="utf-8")
    # 採取は主ツリーの legacy（変異のレーンとは別）で行う。止まっていれば起こす（lib.sh が固定の時刻を渡す）
    env = dict(os.environ, EA_SLOT="0")
    env.pop("COMPOSE_PROJECT_NAME", None)
    subprocess.run(["bash", "-c", "source scripts/lib.sh && dc_legacy up -d legacy-app"], cwd=ROOT, env=env,
                   capture_output=True, text=True)
    r = subprocess.run([str(ROOT / "scripts" / "capture-golden.sh"), slice_id], cwd=ROOT, env=env,
                       capture_output=True, text=True)
    meta2, golden2, _ = load_slice(slice_id)
    # 足したシナリオが DB を変えて、あとのシナリオの golden まで変えたら足さない（今までの照合を崩さない）
    old, new = golden.get("snapshots", {}), golden2.get("snapshots", {})
    fields = set(meta.get("volatile_fields", []))
    moved = [n for n in old if n not in set(rec.get("unstable") or []) and n in new
             and (old[n]["status"], lm.normalize_volatile(old[n]["body"], fields))
             != (new[n]["status"], lm.normalize_volatile(new[n]["body"], fields))]
    if r.returncode == 0 and moved:
        r = subprocess.CompletedProcess(r.args, 1, f"足したシナリオで既存の golden が変わった（{', '.join(moved[:3])}）", "")
    if r.returncode != 0 or golden2.get("scenarios_hash") != scenarios_hash(meta2["scenarios"], meta2.get("seeds")):
        subprocess.run(["git", "checkout", "--", str(path.relative_to(ROOT)),
                        str((SLICES_DIR / slice_id / "golden.json").relative_to(ROOT))], cwd=ROOT)
        lm.note(f"PROBE: {slice_id} 採取が通らなかったので足すのをやめた（{(r.stdout + r.stderr).strip()[-200:]}）")
        return 0
    rel = str((SLICES_DIR / slice_id).relative_to(ROOT))
    subprocess.run([sys.executable, str(ROOT / "scripts" / "loop.py"), "commit",
                    f"ai-workflow: {slice_id} に境界の入力のシナリオを {len(added)} 件足す（変異の生き残り {len(killed)} 件向け）",
                    f"{rel}/slice.json", f"{rel}/golden.json"], cwd=ROOT, check=False)
    lm.note(f"PROBE: {slice_id} シナリオ {', '.join(a['name'] for a in added)} を足して採取した。生き残りを流し直す")
    return len(added)
