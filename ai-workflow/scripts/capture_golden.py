#!/usr/bin/env python3
"""Captures live Golden Master responses from legacy-app for a given slice."""

import base64
import json
from pathlib import Path
import subprocess
import sys
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parent.parent
LEGACY_BASE = "http://localhost:18080/index.php"
AUTH_HDR = "Basic " + base64.b64encode(b"administrator:administrator").decode()


def http_call(method: str, path: str, auth: bool, body):
    url = LEGACY_BASE + path
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Accept": "application/json"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    if auth:
        headers["Authorization"] = AUTH_HDR
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            status = resp.status
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        status = exc.code

    try:
        parsed = json.loads(raw) if raw != "" else None
    except json.JSONDecodeError:
        parsed = raw
    return {"status": status, "body": parsed}


def main():
    if len(sys.argv) != 2:
        print("Usage: capture-golden.sh <slice_id>", file=sys.stderr)
        sys.exit(2)

    slice_id = sys.argv[1]
    golden_file = ROOT / "contracts" / "golden" / f"{slice_id}.json"
    if not golden_file.exists():
        print(f"ERROR: Golden spec not found: {golden_file}", file=sys.stderr)
        sys.exit(1)

    subprocess.run([str(ROOT / "scripts" / "bootstrap.sh"), "legacy"], check=True)

    spec = json.loads(golden_file.read_text(encoding="utf-8"))
    for sc in spec["scenarios"]:
        sc["legacy_snapshot"] = http_call(sc["method"], sc["path"], sc["auth"], sc.get("body"))

    golden_file.write_text(json.dumps(spec, indent=2) + "\n", encoding="utf-8")
    strict_n = sum(1 for s in spec["scenarios"] if s["mode"] == "strict")
    div_n = sum(1 for s in spec["scenarios"] if s["mode"] == "diverged")
    print(f"CAPTURE_OK: slice={slice_id} scenarios={len(spec['scenarios'])} (strict={strict_n}, diverged={div_n})")


if __name__ == "__main__":
    main()
