#!/usr/bin/env python3
"""Static dependency scanner for Easy!Appointments CodeIgniter 3 codebase."""

from collections import Counter, defaultdict
import json
import os
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / "legacy" / "application"
OUT = ROOT / "var" / "inventory" / "legacy-map.json"


def scan():
    controllers = []
    models_fan_in = Counter()
    libs_fan_in = Counter()
    helpers_fan_in = Counter()
    base_classes = Counter()
    model_tables = defaultdict(list)

    ctrl_dir = APP / "controllers"
    for path in sorted(ctrl_dir.rglob("*.php")):
        rel = str(path.relative_to(APP))
        text = path.read_text(encoding="utf-8", errors="ignore")
        class_match = re.search(r"class\s+(\w+)\s+extends\s+(\w+)", text)
        cls = class_match.group(1) if class_match else path.stem
        parent = class_match.group(2) if class_match else "unknown"
        base_classes[parent] += 1

        models = sorted(set(re.findall(r"\$this->load->model\(['\"]([^'\"]+)['\"]", text) +
                            re.findall(r"\$this->api->model\(['\"]([^'\"]+)['\"]", text)))
        libs = sorted(set(re.findall(r"\$this->load->library\(['\"]([^'\"]+)['\"]", text)))
        helpers = sorted(set(re.findall(r"\$this->load->helper\(['\"]([^'\"]+)['\"]", text)))

        for m in models:
            models_fan_in[m.split("/")[-1]] += 1
        for l in libs:
            libs_fan_in[l.split("/")[-1]] += 1
        for h in helpers:
            helpers_fan_in[h.split("/")[-1]] += 1

        controllers.append({
            "file": rel,
            "class": cls,
            "extends": parent,
            "is_api_v1": rel.startswith("controllers/api/v1/"),
            "models": models,
            "libraries": libs,
            "helpers": helpers,
        })

    model_dir = APP / "models"
    for path in sorted(model_dir.glob("*.php")):
        text = path.read_text(encoding="utf-8", errors="ignore")
        tables = sorted(set(re.findall(r"->(?:from|get_where|insert|update|delete)\(['\"]([a-z_]+)['\"]", text)))
        model_tables[path.stem.lower()] = tables

    all_models = sorted(p.stem.lower() for p in model_dir.glob("*.php"))
    all_libs = sorted(p.stem.lower() for p in (APP / "libraries").glob("*.php"))

    def tier(count: int) -> str:
        if count >= 5:
            return "Tier-1: Day-0 Shared Kernel"
        if count >= 2:
            return "Tier-2: Rule-of-2 Promote Later"
        return "Tier-3: Slice-Local"

    combined_deps = []
    for kind, counter in [("library", libs_fan_in), ("model", models_fan_in), ("helper", helpers_fan_in)]:
        for name, count in counter.items():
            combined_deps.append({
                "kind": kind,
                "name": name,
                "fan_in": count,
                "tier": tier(count),
            })
    combined_deps.sort(key=lambda x: (-x["fan_in"], x["kind"], x["name"]))

    payload = {
        "summary": {
            "controllers_total": len(controllers),
            "api_v1_controllers": sum(1 for c in controllers if c["is_api_v1"]),
            "models_total": len(all_models),
            "libraries_total": len(all_libs),
            "base_classes": dict(base_classes),
        },
        "dependencies_by_fan_in": combined_deps,
        "model_tables": dict(model_tables),
        "controllers": controllers,
    }

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    # Compact summary <= 25 lines for LLM context preservation
    s = payload["summary"]
    print(f"SCAN_OK: controllers={s['controllers_total']} (api_v1={s['api_v1_controllers']}) models={s['models_total']} libraries={s['libraries_total']}")
    print("TOP_SHARED_CANDIDATES (fan_in >= 5 => Day-0 Kernel, 2..4 => Rule-of-2):")
    for item in combined_deps[:16]:
        print(f"  [{item['fan_in']:2d}] {item['kind']:7s} {item['name']:28s} -> {item['tier']}")
    print(f"INVENTORY: {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    scan()
