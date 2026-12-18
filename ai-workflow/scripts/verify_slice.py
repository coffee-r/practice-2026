#!/usr/bin/env python3
"""Deterministic offloaded verifier: Golden Master parity + PHPUnit + Infection mutation testing."""

import base64
import json
from pathlib import Path
import re
import subprocess
import sys
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parent.parent
TARGET_BASE = "http://localhost:18081"
AUTH_HDR = "Basic " + base64.b64encode(b"administrator:administrator").decode()

SLICE_CONFIG = {
    "S01-service-categories": {
        "phpunit_filter": "ServiceCategoriesApiTest|ApiQueryTest",
        "infection_paths": "app/Http/Controllers/Api/V1/ServiceCategoryController.php app/Models/ServiceCategory.php app/Support/ApiQuery.php app/Http/Middleware/LegacyApiAuthMiddleware.php",
    },
    "S02-services": {
        "phpunit_filter": "ServicesApiTest",
        "infection_paths": "app/Http/Controllers/Api/V1/ServiceController.php app/Models/Service.php",
    },
    "S03-settings": {
        "phpunit_filter": "SettingsApiTest",
        "infection_paths": "app/Http/Controllers/Api/V1/SettingController.php app/Models/Setting.php",
    },
    "S04-blocked-periods": {
        "phpunit_filter": "BlockedPeriodsApiTest",
        "infection_paths": "app/Http/Controllers/Api/V1/BlockedPeriodController.php app/Models/BlockedPeriod.php",
    },
    "S05-webhooks": {
        "phpunit_filter": "WebhooksApiTest",
        "infection_paths": "app/Http/Controllers/Api/V1/WebhookController.php app/Models/Webhook.php",
    },
    "S06-customers": {
        "phpunit_filter": "CustomersApiTest",
        "infection_paths": "app/Http/Controllers/Api/V1/CustomerController.php app/Services/UserAccountService.php",
    },
    "S07-admins": {
        "phpunit_filter": "AdminsApiTest",
        "infection_paths": "app/Http/Controllers/Api/V1/AdminController.php",
    },
    "S08-secretaries": {
        "phpunit_filter": "SecretariesApiTest",
        "infection_paths": "app/Http/Controllers/Api/V1/SecretaryController.php",
    },
    "S09-providers": {
        "phpunit_filter": "ProvidersApiTest",
        "infection_paths": "app/Http/Controllers/Api/V1/ProviderController.php",
    },
    "S10-unavailabilities": {
        "phpunit_filter": "UnavailabilitiesApiTest",
        "infection_paths": "app/Http/Controllers/Api/V1/UnavailabilityController.php app/Models/Appointment.php",
    },
    "S11-working-plan-exceptions": {
        "phpunit_filter": "WorkingPlanExceptionsApiTest",
        "infection_paths": "app/Http/Controllers/Api/V1/WorkingPlanExceptionController.php app/Models/WorkingPlanException.php",
    },
    "S12-appointments": {
        "phpunit_filter": "AppointmentsApiTest",
        "infection_paths": "app/Http/Controllers/Api/V1/AppointmentController.php",
    },
    "S13-availabilities": {
        "phpunit_filter": "AvailabilitiesApiTest",
        "infection_paths": "app/Http/Controllers/Api/V1/AvailabilityController.php app/Services/AvailabilityService.php",
    },
}


def http_call(method: str, path: str, auth: bool, body):
    url = TARGET_BASE + path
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


def normalize_volatile(obj, volatile_fields):
    if not volatile_fields:
        return obj
    if isinstance(obj, list):
        return [normalize_volatile(x, volatile_fields) for x in obj]
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if k in volatile_fields:
                out[k] = "<VOLATILE_STRING>" if isinstance(v, str) and v != "" else v
            else:
                out[k] = normalize_volatile(v, volatile_fields)
        return out
    return obj


def check_diverged(actual, expected):
    if actual["status"] != expected["status"]:
        return False, f"status expected={expected['status']} actual={actual['status']}"
    body = actual["body"]
    for key, val in expected.get("body_contains", {}).items():
        if not isinstance(body, dict) or body.get(key) != val:
            return False, f"body_contains mismatch on {key}"
    for key, val in expected.get("body_subset", {}).items():
        if not isinstance(body, dict) or body.get(key) != val:
            return False, f"body_subset mismatch on {key}: expected={val} actual={body.get(key) if isinstance(body, dict) else body}"
    if "body_first_subset" in expected:
        if not isinstance(body, list) or not body or not isinstance(body[0], dict):
            return False, "body_first_subset expected non-empty JSON list"
        for key, val in expected["body_first_subset"].items():
            if body[0].get(key) != val:
                return False, f"body_first_subset mismatch on {key}: expected={val} actual={body[0].get(key)}"
    return True, "ok"


def main():
    if len(sys.argv) != 2 or sys.argv[1] not in SLICE_CONFIG:
        print(f"Usage: verify-slice.sh <{'|'.join(SLICE_CONFIG.keys())}>", file=sys.stderr)
        sys.exit(2)

    slice_id = sys.argv[1]
    cfg = SLICE_CONFIG[slice_id]
    golden = json.loads((ROOT / "contracts" / "golden" / f"{slice_id}.json").read_text(encoding="utf-8"))
    divergences = json.loads((ROOT / "contracts" / "divergences.json").read_text(encoding="utf-8"))

    report_dir = ROOT / "var" / "reports" / slice_id
    report_dir.mkdir(parents=True, exist_ok=True)

    # 1. Reset Target Postgres DB deterministically
    subprocess.run([str(ROOT / "scripts" / "bootstrap.sh"), "target"], check=True, stdout=subprocess.DEVNULL)

    # 2. Replay Golden Master & Tri-State Divergence checks against live target-app
    strict_total = strict_pass = 0
    div_total = div_pass = approved_n = proposed_n = 0
    parity_failures = []

    volatile_fields = set(golden.get("volatile_fields", []))
    for sc in golden["scenarios"]:
        actual = http_call(sc["method"], sc["path"], sc["auth"], sc.get("body"))
        if sc["mode"] == "strict":
            strict_total += 1
            expected = sc["legacy_snapshot"]
            norm_actual = normalize_volatile(actual["body"], volatile_fields)
            norm_expected = normalize_volatile(expected["body"], volatile_fields)
            if actual["status"] == expected["status"] and norm_actual == norm_expected:
                strict_pass += 1
            else:
                parity_failures.append({"scenario": sc["name"], "mode": "strict", "expected": expected, "actual": actual})
        else:
            div_total += 1
            div_id = sc["divergence_id"]
            div_entry = divergences[div_id]
            if div_entry["decision"] == "approved":
                approved_n += 1
            elif div_entry["decision"] == "proposed":
                proposed_n += 1
            ok, reason = check_diverged(actual, div_entry["target_expected"])
            if ok:
                div_pass += 1
            else:
                parity_failures.append({"scenario": sc["name"], "mode": "diverged", "divergence_id": div_id, "reason": reason, "actual": actual})

    # 3. Run PHPUnit against Postgres ea_target_test
    pu_res = subprocess.run(
        [
            "docker", "compose", "exec", "-T", "target-app",
            "php", "artisan", "test", f"--filter={cfg['phpunit_filter']}",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    (report_dir / "phpunit.log").write_text(pu_res.stdout + pu_res.stderr, encoding="utf-8")
    clean_pu = re.sub(r"\x1b\[[0-9;]*m", "", pu_res.stdout)
    pu_match = re.search(r"Tests:\s+(\d+)\s+passed", clean_pu)
    pu_passed = int(pu_match.group(1)) if pu_match else 0
    pu_ok = pu_res.returncode == 0 and pu_passed > 0

    # 4. Run Infection PHP Mutation Testing scoped to slice files
    inf_res = subprocess.run(
        [
            "docker", "compose", "exec", "-T", "target-app",
            "sh", "-c",
            f"rm -f /tmp/infection-summary.json /tmp/infection.log && php -d pcov.enabled=1 ./vendor/bin/infection {cfg['infection_paths']} --threads=4 --min-msi=85 --min-covered-msi=85 --no-progress --show-mutations",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    (report_dir / "infection-stdout.log").write_text(inf_res.stdout + inf_res.stderr, encoding="utf-8")

    # Copy detailed logs out of container /tmp
    subprocess.run(
        ["docker", "compose", "cp", "target-app:/tmp/infection-summary.json", str(report_dir / "infection-summary.json")],
        cwd=ROOT,
        capture_output=True,
    )
    subprocess.run(
        ["docker", "compose", "cp", "target-app:/tmp/infection.log", str(report_dir / "infection.log")],
        cwd=ROOT,
        capture_output=True,
    )

    stats = {}
    summary_file = report_dir / "infection-summary.json"
    if summary_file.exists():
        stats = json.loads(summary_file.read_text(encoding="utf-8")).get("stats", {})

    msi = stats.get("msi", 0)
    killed = stats.get("killedCount", 0)
    escaped = stats.get("escapedCount", 0)
    not_covered = stats.get("notCoveredCount", 0)
    total_mutants = stats.get("totalMutantsCount", 0)
    inf_ok = inf_res.returncode == 0 and total_mutants > 0

    summary = {
        "slice": slice_id,
        "parity_strict": {"passed": strict_pass, "total": strict_total},
        "parity_diverged": {"passed": div_pass, "total": div_total, "approved": approved_n, "proposed": proposed_n},
        "parity_failures": parity_failures,
        "phpunit": {"ok": pu_ok, "passed": pu_passed},
        "mutation": {
            "ok": inf_ok,
            "msi": msi,
            "killed": killed,
            "escaped": escaped,
            "not_covered": not_covered,
            "total": total_mutants,
        },
    }
    (report_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")

    overall_ok = (strict_pass == strict_total) and (div_pass == div_total) and pu_ok and inf_ok

    print(f"SLICE: {slice_id}")
    print(f"PARITY_STRICT: {strict_pass}/{strict_total} {'PASS' if strict_pass == strict_total else 'FAIL'}")
    print(f"PARITY_DIVERGED: {div_pass}/{div_total} {'PASS' if div_pass == div_total else 'FAIL'} ({approved_n} approved, {proposed_n} proposed -> review contracts/divergences.json)")
    if parity_failures:
        for f in parity_failures[:3]:
            print(f"  PARITY_DIFF: {f['scenario']} ({f['mode']})")
    print(f"PHPUNIT: {pu_passed} passed ({'PASS' if pu_ok else 'FAIL'})")
    print(f"MUTATION_MSI: {msi}% (killed={killed}, escaped={escaped}, uncovered={not_covered}, total={total_mutants}, min=85%) -> {'PASS' if inf_ok else 'FAIL'}")
    print(f"REPORT: var/reports/{slice_id}/summary.json")
    print(f"STATUS: {'PASS' if overall_ok else 'FAIL'}")

    sys.exit(0 if overall_ok else 1)


if __name__ == "__main__":
    main()
