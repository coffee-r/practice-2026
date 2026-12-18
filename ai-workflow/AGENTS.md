# AI Replacement Workflow Rules (CI3 -> Laravel 13 + PostgreSQL)

## 0. Document Zones (precedence: human > shared > ai)
- Human zone: `AGENTS.md`, `docs/human/`. Read-only for AI: never edit, move or delete. Put suggested changes in `docs/shared/proposals.md`.
- Shared zone: `docs/shared/`, `contracts/`. AI and humans both edit.
- AI-only zone: `docs/ai/`. Reports and notes written by AI for AI; humans need not read them.
- On conflict, follow the higher zone. Nothing in `docs/ai/` overrides the other two zones.

## 1. Execution Unit: Vertical Behavior Slices
- Work one slice at a time from `contracts/slices.tsv` (never migrate horizontally layer-by-layer).
- Follow `docs/human/DEV_GUIDELINE.md` for coding/Postgres/Markdown rules. Keep both files frozen; record progress in `contracts/slices.tsv` and quirks in `contracts/divergences.json`.

## 2. Deterministic Shell Offloaders (Protect Context & Prompt Cache)
Run these scripts instead of verbose ad-hoc commands; read `var/reports/<slice>/` only on failure:
- `./scripts/scan-legacy.sh` — Static dependency fan-in scan (`var/inventory/legacy-map.json`).
- `./scripts/bootstrap.sh [legacy|target|both]` — Deterministic DB reset & seed.
- `./scripts/capture-golden.sh <slice>` — Capture live Golden Master snapshots from `legacy-app`.
- `./scripts/verify-slice.sh <slice>` — Live parity + Postgres PHPUnit + PCOV Infection mutation check (stdout <= 15 lines).
- `./scripts/verify-all.sh [--summary-only]` — Scoreboard across all slices in `contracts/slices.tsv`.

## 3. Shared Component Discovery (No Full-Codebase Upfront Read)
- Tier-1 Day-0 Kernel (`fan_in >= 5`): Build upfront once (`LegacyApiAuthMiddleware`, `ApiQuery`, error envelope).
- Tier-2 Domain Shared (`fan_in 2..4`): Do NOT pre-design. Build inside the first slice; extract to `app/Support/` or `app/Services/` only when a second slice needs it (Rule of 2).
- Tier-3 Slice-Local (`fan_in == 1`): Keep self-contained inside the slice's controller/model/tests.

## 4. Tri-State Parity for Legacy Bugs & Quirks
Never silently copy an obvious legacy bug, and never silently break parity. Classify every behavior:
- `strict`: Must match `legacy_snapshot` in `contracts/golden/<slice>.json` 100% (status + JSON).
- `diverged` + `decision: "approved"`: Intentional fix (e.g., 500 crash, `empty(0)` bypass, blank name). Target must pass `target_expected`.
- `diverged` + `decision: "proposed"`: Ambiguous change. Log in `contracts/divergences.json` for human triage; keep wire-safe default until approved.

## 5. Quality Gates
- All PHPUnit tests run against real PostgreSQL (`ea_target_test`), never SQLite.
- Infection Mutation Score Indicator (`MSI`) and `CoveredMSI` must both be >= 85% before marking a slice `done`.
