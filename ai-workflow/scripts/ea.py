"""capture_golden.py / verify_slice.py / verify_all.py の共通部品。"""

import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parent.parent
SLICES_DIR = ROOT / "contracts" / "slices"
REPORTS_DIR = ROOT / "var" / "reports"
AUTH_HDR = "Basic " + base64.b64encode(b"administrator:administrator").decode()
LEGACY_BASE = "http://localhost:18080/index.php"
TARGET_BASE = f"http://localhost:{os.environ.get('TARGET_PORT', '18081')}"


def all_slices():
    return sorted(p.name for p in SLICES_DIR.iterdir() if (p / "slice.json").exists())


def load_json(path: Path, default=None):
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def load_slice(slice_id: str):
    d = SLICES_DIR / slice_id
    meta = load_json(d / "slice.json")
    if meta is None:
        raise SystemExit(f"ERROR: unknown slice {slice_id} (contracts/slices/{slice_id}/slice.json)")
    golden = load_json(d / "golden.json", {"scenarios_hash": None, "snapshots": {}})
    divergences = load_json(d / "divergences.json", {})
    return meta, golden, divergences


def scenarios_hash(scenarios) -> str:
    """採取に効く項目だけのハッシュ。mode や divergence_id を変えても取り直しは要らない。"""
    keys = ("name", "method", "path", "auth", "body")
    canon = [{k: s.get(k) for k in keys} for s in scenarios]
    return hashlib.sha256(json.dumps(canon, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


def http_call(base: str, method: str, path: str, auth: bool, body):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Accept": "application/json"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    if auth:
        headers["Authorization"] = AUTH_HDR
    req = urllib.request.Request(base + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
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


def sh(*args, **kw):
    return subprocess.run(list(args), cwd=ROOT, **kw)
