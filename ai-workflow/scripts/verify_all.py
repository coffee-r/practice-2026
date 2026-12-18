#!/usr/bin/env python3
"""Master verification runner & scoreboard across all 13 vertical slices."""

import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
SLICES = [
    "S01-service-categories",
    "S02-services",
    "S03-settings",
    "S04-blocked-periods",
    "S05-webhooks",
    "S06-customers",
    "S07-admins",
    "S08-secretaries",
    "S09-providers",
    "S10-unavailabilities",
    "S11-working-plan-exceptions",
    "S12-appointments",
    "S13-availabilities",
]


def main():
    summary_only = "--summary-only" in sys.argv
    all_ok = True
    rows = []

    for s in SLICES:
        if not summary_only:
            res = subprocess.run([str(ROOT / "scripts" / "verify-slice.sh"), s], cwd=ROOT, capture_output=True, text=True)
            if res.returncode != 0:
                all_ok = False
        report = ROOT / "var" / "reports" / s / "summary.json"
        if not report.exists():
            rows.append({"slice": s, "strict": "-", "diverged": "-", "phpunit": "-", "msi": "-", "status": "MISSING"})
            all_ok = False
            continue
        data = json.loads(report.read_text(encoding="utf-8"))
        ps = data["parity_strict"]
        pd = data["parity_diverged"]
        pu = data["phpunit"]
        mut = data["mutation"]
        ok = (ps["passed"] == ps["total"]) and (pd["passed"] == pd["total"]) and pu["ok"] and mut["ok"]
        if not ok:
            all_ok = False
        rows.append({
            "slice": s,
            "strict": f"{ps['passed']}/{ps['total']}",
            "diverged": f"{pd['passed']}/{pd['total']}",
            "phpunit": "PASS" if pu["ok"] else "FAIL",
            "msi": f"{mut['msi']}%",
            "status": "PASS" if ok else "FAIL",
        })

    out_path = ROOT / "var" / "reports" / "all-slices-summary.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps({"all_ok": all_ok, "slices": rows}, indent=2) + "\n", encoding="utf-8")

    print(f"{'SLICE':30s} {'STRICT':8s} {'DIV':6s} {'UNIT':6s} {'MSI':8s} {'STATUS'}")
    for r in rows:
        print(f"{r['slice']:30s} {r['strict']:8s} {r['diverged']:6s} {r['phpunit']:6s} {r['msi']:8s} {r['status']}")
    print(f"ALL_SLICES_STATUS: {'PASS (13/13)' if all_ok else 'FAIL'}")
    sys.exit(0 if all_ok else 1)


if __name__ == "__main__":
    main()
