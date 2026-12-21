#!/usr/bin/env python3
"""legacy-app からゴールデン（現行の応答）を採取して data/contracts/slices/<slice>/golden.json に書く。

使い方: capture-golden.sh <slice>... | --changed | --all
  --changed  slice.json のシナリオが golden.json の採取時から変わったスライスだけ取り直す
  --check    取り直しが要るスライスを表示するだけ（終了コード 1 なら要る）
  --summary <slice>...  採取せず、golden.json をシナリオ1行ずつ（名前、ステータス、本文の頭）で出す
採取のあとも同じ要約を出す。HTML のエラーページは題名だけにするので、AI は golden.json を丸ごと読まなくてよい。
"""

import json
import os
import re
import shlex
import subprocess
import sys

from ea import (CLEAR_CACHE_SH, LEGACY_BASE, ROOT, SLICES_DIR, all_slices, http_call, load_slice, reset_legacy_cache,
                scenarios_hash, sh, write_json)


def stale(slice_id: str) -> bool:
    meta, golden, _ = load_slice(slice_id)
    return golden.get("scenarios_hash") != scenarios_hash(meta["scenarios"], meta.get("seeds"))


def reset_cache(sc):
    """legacy のキャッシュ（回数制限の記録など）を消し、シナリオの cache を入れる（ea.reset_legacy_cache）。
    ホストからできなければコンテナの中で行う。"""
    out = []

    def run_sh(cmd):
        r = sh("bash", "-c", f"source scripts/lib.sh && dc_legacy exec -T legacy-app sh -c {shlex.quote(cmd)}",
               capture_output=True, text=True)
        out.append((r.stdout + r.stderr)[-300:])
        if r.returncode != 0 and cmd.startswith(CLEAR_CACHE_SH):
            sys.exit(f"CAPTURE_FAIL: 回数制限の記録を消せなかった: {out[-1]}")
        return r.returncode

    err = reset_legacy_cache(ROOT / "legacy" / "storage" / "cache", sc, run_sh)
    if err:
        sys.exit(f"CAPTURE_FAIL: {err}: {out[-1] if out else ''}")


def body_head(body, width: int = 100) -> str:
    """本文の頭。HTML は <title> と <h1>/<p> の最初の文だけ、JSON は詰めて width 文字まで。"""
    if isinstance(body, str) and "<html" in body.lower():
        title = re.search(r"<title>(.*?)</title>", body, re.S | re.I)
        head = re.search(r"<h[12][^>]*>(.*?)</h[12]>", body, re.S | re.I)
        msg = re.search(r"<p[^>]*>(.*?)</p>", body, re.S | re.I)
        parts = [m.group(1).strip() for m in (title, head, msg) if m]
        return "HTML: " + " / ".join(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", p)) for p in parts)[:width]
    text = body if isinstance(body, str) else json.dumps(body, ensure_ascii=False, separators=(",", ":"))
    text = re.sub(r"\s+", " ", text).strip()
    return text[:width] + ("…" if len(text) > width else "")


def summary(slice_id: str):
    _, golden, _ = load_slice(slice_id)
    snaps = golden.get("snapshots") or {}
    print(f"SUMMARY: {slice_id}（{len(snaps)} 件。名前 ステータス 本文の頭。全文は golden.json の snapshots.<名前>）")
    for name, snap in snaps.items():
        snap = snap if isinstance(snap, dict) else {}
        print(f"  {name} {snap.get('status')} {body_head(snap.get('body'))}")


def capture(slice_id: str):
    meta, _, _ = load_slice(slice_id)
    # stderr は出す（legacy の時刻が固定されていないときの案内を見せる）
    # slice.json の seeds（仮想データ）も入れる（scripts/seeds.py。target の照合も同じデータで初期化する）
    if sh(str(ROOT / "scripts" / "bootstrap.sh"), "legacy", stdout=subprocess.DEVNULL,
          env=dict(os.environ, EA_SEED_SLICE=slice_id)).returncode != 0:
        sys.exit(f"CAPTURE_FAIL: {slice_id}: legacy の初期化に失敗した（上の出力）")
    snapshots = {}
    for sc in meta["scenarios"]:
        reset_cache(sc)
        snapshots[sc["name"]] = http_call(LEGACY_BASE, sc["method"], sc["path"], sc["auth"], sc.get("body"))
    write_json(SLICES_DIR / slice_id / "golden.json", {"scenarios_hash": scenarios_hash(meta["scenarios"], meta.get("seeds")), "snapshots": snapshots})
    print(f"CAPTURE_OK: {slice_id} scenarios={len(snapshots)}")
    summary(slice_id)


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
    if args[0] == "--summary":
        for s in args[1:] or sys.exit("使い方: capture-golden.sh --summary <slice>..."):
            summary(s)
        return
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
