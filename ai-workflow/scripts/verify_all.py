#!/usr/bin/env python3
"""全スライスを順に検証し、var/reports/status.tsv に1スライス1行で集計する。

使い方: scripts/migrate.sh verify-all [--summary-only]
  照合と PHPUnit を全スライスと _shared に流す。--summary-only は検証せず、前回の summary.json を集計するだけ。
"""

import argparse
import subprocess
import sys

from ea import ROOT, REPORTS_DIR, SHARED, all_slices, load_json


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--summary-only", action="store_true")
    a = ap.parse_args()

    rows = []
    for s in all_slices() + [SHARED]:
        if not a.summary_only:
            subprocess.run([str(ROOT / "scripts" / "verify-slice.sh"), s], cwd=ROOT, capture_output=True)
        d = load_json(REPORTS_DIR / s / "summary.json")
        if d is None or "parity" not in d:
            rows.append([s, "MISSING", "-", "-", "-", "-"])
            continue
        p = d["parity"]
        rows.append([
            s, d["status"],
            f"{p['strict'][0]}/{p['strict'][1]}", f"{p['diverged'][0]}/{p['diverged'][1]}",
            str(p["pending"]), str(p["proposed"]),
        ])

    head = ["slice", "status", "strict", "diverged", "pending_capture", "proposed"]
    out = REPORTS_DIR / "status.tsv"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join("\t".join(r) for r in [head] + rows) + "\n", encoding="utf-8")

    for r in [head] + rows:
        print(f"{r[0]:30s} {r[1]:16s} {r[2]:7s} {r[3]:8s} {r[4]:15s} {r[5]}")
    failed = [r[0] for r in rows if r[1] in ("FAIL", "MISSING")]
    print(f"ALL: {'PASS' if not failed else 'FAIL ' + ','.join(failed)} ({len(rows) - len(failed)}/{len(rows)})")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
