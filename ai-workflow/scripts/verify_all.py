#!/usr/bin/env python3
"""全スライスを順に検証し、var/reports/status.tsv に1スライス1行で集計する。

使い方: scripts/migrate.sh verify-all [--mutation off|full] [--summary-only]
  既定は --mutation off（照合と PHPUnit だけ）。full は全スライスの変異（長い。ふだんは scripts/migrate/z-golden-mutate.sh が
  結果の古いスライスだけを流す）。--summary-only は検証せず、前回の summary.json を集計するだけ。
  共通のコードの持ち主 _shared も最後に流す。変異は入力のハッシュが前回と同じなら流さない（キャッシュ）。
"""

import argparse
import subprocess
import sys

from ea import ROOT, REPORTS_DIR, SHARED, all_slices, load_json


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mutation", choices=["off", "full"], default="off")
    ap.add_argument("--summary-only", action="store_true")
    a = ap.parse_args()

    rows = []
    for s in all_slices() + [SHARED]:
        if not a.summary_only:
            subprocess.run([str(ROOT / "scripts" / "verify-slice.sh"), s, "--mutation", a.mutation], cwd=ROOT, capture_output=True)
        d = load_json(REPORTS_DIR / s / "summary.json")
        if d is None or "parity" not in d:
            rows.append([s, "MISSING", "-", "-", "-", "-", "-"])
            continue
        p, mu = d["parity"], d["mutation"]
        msi = f"{mu['msi']}" if "msi" in mu else "-"
        rows.append([
            s, d["status"],
            f"{p['strict'][0]}/{p['strict'][1]}", f"{p['diverged'][0]}/{p['diverged'][1]}",
            str(p["pending"]), str(p["proposed"]), msi,
        ])

    head = ["slice", "status", "strict", "diverged", "pending_capture", "proposed", "msi"]
    out = REPORTS_DIR / "status.tsv"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join("\t".join(r) for r in [head] + rows) + "\n", encoding="utf-8")

    for r in [head] + rows:
        print(f"{r[0]:30s} {r[1]:16s} {r[2]:7s} {r[3]:8s} {r[4]:15s} {r[5]:8s} {r[6]}")
    failed = [r[0] for r in rows if r[1] in ("FAIL", "MISSING")]
    print(f"ALL: {'PASS' if not failed else 'FAIL ' + ','.join(failed)} ({len(rows) - len(failed)}/{len(rows)})")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
