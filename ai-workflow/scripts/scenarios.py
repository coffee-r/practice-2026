#!/usr/bin/env python3
"""slice.json を短く見る（scripts/migrate.sh scenarios）。slice.json を丸ごと読まないため。推論は使わない。

  scenarios.py <slice>              シナリオ以外の欄と、シナリオ1件1行（番号、名前、メソッド、パス、auth、mode、差分の ID）
  scenarios.py <slice> <名前>...    そのシナリオの全体と、golden の応答の要約、差分の記録（divergences.json）
名前は前方一致でよい（save_ で save_ から始まる全部）。
"""

import json
import sys

from capture_golden import body_head
from ea import load_slice


def one_line(n, sc):
    extra = [f"{sc['mode']}"]
    if sc.get("divergence_id"):
        extra.append(sc["divergence_id"])
    if sc.get("cache"):
        extra.append("cache")
    auth = sc.get("auth")
    return f"{n:3} {sc['name']} {sc['method']} {sc['path']} auth={json.dumps(auth, ensure_ascii=False)} {' '.join(extra)}"


def main():
    args = sys.argv[1:]
    if not args:
        sys.exit(__doc__.strip())
    meta, golden, divs = load_slice(args[0])
    snaps = golden.get("snapshots", {})
    if len(args) == 1:
        for k, v in meta.items():
            if k != "scenarios":
                print(f"{k}: {json.dumps(v, ensure_ascii=False)}")
        print(f"scenarios: {len(meta['scenarios'])} 件")
        for n, sc in enumerate(meta["scenarios"], 1):
            print(one_line(n, sc))
        return
    hit = [(n, sc) for n, sc in enumerate(meta["scenarios"], 1) if any(sc["name"].startswith(p) for p in args[1:])]
    if not hit:
        sys.exit(f"SCENARIOS: 当たるシナリオがない: {', '.join(args[1:])}")
    for n, sc in hit:
        print(f"--- {n} {sc['name']}")
        print(json.dumps(sc, ensure_ascii=False))
        snap = snaps.get(sc["name"])
        if snap:
            print(f"golden: {snap.get('status')} {body_head(snap.get('body'), 300)}")
        if sc.get("divergence_id") in divs:
            print(f"divergence: {json.dumps(divs[sc['divergence_id']], ensure_ascii=False)}")


if __name__ == "__main__":
    main()
