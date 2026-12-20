#!/usr/bin/env python3
"""legacy-app からゴールデン（現行の応答）を採取して data/contracts/slices/<slice>/golden.json に書く。

使い方: capture-golden.sh <slice>... | --changed | --all
  --changed  slice.json のシナリオが golden.json の採取時から変わったスライスだけ取り直す
  --check    取り直しが要るスライスを表示するだけ（終了コード 1 なら要る）
"""

import os
import subprocess
import sys

from ea import (CLEAR_CACHE_SH, LEGACY_BASE, ROOT, SLICES_DIR, all_slices, clear_legacy_cache, http_call, load_slice,
                scenarios_hash, sh, write_json)


def stale(slice_id: str) -> bool:
    meta, golden, _ = load_slice(slice_id)
    return golden.get("scenarios_hash") != scenarios_hash(meta["scenarios"], meta.get("seeds"))


def clear_rate_limit():
    """legacy の回数制限の記録を消す（ea.clear_legacy_cache）。ホストから消せなければコンテナの中で消す。"""
    if clear_legacy_cache(ROOT / "legacy" / "storage" / "cache"):
        return
    r = sh("bash", "-c", f"source scripts/lib.sh && dc_legacy exec -T legacy-app sh -c '{CLEAR_CACHE_SH}'",
           capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit(f"CAPTURE_FAIL: 回数制限の記録を消せなかった: {(r.stdout + r.stderr)[-300:]}")


def capture(slice_id: str):
    meta, _, _ = load_slice(slice_id)
    # stderr は出す（legacy の時刻が固定されていないときの案内を見せる）
    # slice.json の seeds（仮想データ）も入れる（scripts/seeds.py。target の照合も同じデータで初期化する）
    if sh(str(ROOT / "scripts" / "bootstrap.sh"), "legacy", stdout=subprocess.DEVNULL,
          env=dict(os.environ, EA_SEED_SLICE=slice_id)).returncode != 0:
        sys.exit(f"CAPTURE_FAIL: {slice_id}: legacy の初期化に失敗した（上の出力）")
    snapshots = {}
    for sc in meta["scenarios"]:
        clear_rate_limit()
        snapshots[sc["name"]] = http_call(LEGACY_BASE, sc["method"], sc["path"], sc["auth"], sc.get("body"))
    write_json(SLICES_DIR / slice_id / "golden.json", {"scenarios_hash": scenarios_hash(meta["scenarios"], meta.get("seeds")), "snapshots": snapshots})
    print(f"CAPTURE_OK: {slice_id} scenarios={len(snapshots)}")


def main():
    args = sys.argv[1:]
    if not args:
        print(__doc__, file=sys.stderr)
        sys.exit(2)
    if args[0] == "--check":
        todo = [s for s in all_slices() if stale(s)]
        for s in todo:
            print(f"STALE: {s}")
        sys.exit(1 if todo else 0)
    if args[0] == "--all":
        targets = all_slices()
    elif args[0] == "--changed":
        targets = [s for s in all_slices() if stale(s)]
    else:
        targets = args
    if not targets:
        print("CAPTURE_OK: nothing to capture")
    for s in targets:
        capture(s)


if __name__ == "__main__":
    main()
