#!/usr/bin/env python3
"""legacy-app からゴールデン（現行の応答）を採取して contracts/slices/<slice>/golden.json に書く。

使い方: capture-golden.sh <slice>... | --changed | --all
  --changed  slice.json のシナリオが golden.json の採取時から変わったスライスだけ取り直す
  --check    取り直しが要るスライスを表示するだけ（終了コード 1 なら要る）
"""

import sys

from ea import ROOT, LEGACY_BASE, all_slices, http_call, load_slice, scenarios_hash, sh, write_json, SLICES_DIR


def stale(slice_id: str) -> bool:
    meta, golden, _ = load_slice(slice_id)
    return golden.get("scenarios_hash") != scenarios_hash(meta["scenarios"])


def capture(slice_id: str):
    meta, _, _ = load_slice(slice_id)
    sh(str(ROOT / "scripts" / "bootstrap.sh"), "legacy", check=True, capture_output=True)
    snapshots = {}
    for sc in meta["scenarios"]:
        snapshots[sc["name"]] = http_call(LEGACY_BASE, sc["method"], sc["path"], sc["auth"], sc.get("body"))
    write_json(SLICES_DIR / slice_id / "golden.json", {"scenarios_hash": scenarios_hash(meta["scenarios"]), "snapshots": snapshots})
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
