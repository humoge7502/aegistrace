# AegisTrace — Release Checklist (audit cycle 2027-01-02)

**Release action: NO new release/tag is created in this cycle without explicit founder
approval.** Existing `v0.11.0` tag (`c0e38d7`) is untouched and not rewritten.

## Pre-merge gates (branch `fix/sdk-failure-telemetry`)

| Gate | Status | Evidence |
|---|---|---|
| Full backend suite (SQLite) | PASS | 227 passed, 3 skipped (live creds); `test_otel.py` 15 passed with default plugins |
| SDK failure telemetry + integrations | PASS | 19 passed |
| Stage B targeted tests | PASS | 8 passed |
| TS SDK tests | PASS | 21 pass, 0 fail, 1 skipped (live) |
| Ruff (CI selection) | PASS | All checks passed |
| Bandit `-ll` | PASS | clean |
| Secret scan | PASS | clean (430 files) |
| Perf benchmark | PASS | 189.6 ev/s local; invariants ok |
| Migration gate | PASS (CI runs `check_migrations.py`; no schema change this cycle) |
| CI on merged/PR head | PENDING (runs after push) |
| Docker Compose + Playwright E2E | CI e2e job (green on prior `c0e38d7`); not re-run locally this cycle |
| PostgreSQL 16 | CI postgres job (green on prior `c0e38d7`); not re-run locally this cycle |

## Merge plan

1. Merge `fix/sdk-failure-telemetry` (contains `15e4751`, `d15e291`, Stage C, Stage E/F/G docs) into `main`.
2. Push `main` to `origin/main`; open a focused PR from the branch (per GitHub rules: use branch + PR; do not commit directly to main — the branch commits exist; merge via PR or fast-forward with PR record).
3. Verify CI on final `main` head is green.
4. Do **not** tag or publish a release unless the user explicitly approves.

## External blockers (not releasable locally)

- Card 007: live provider credentials.
- Card 008: independent pen test / SOC 2 / ISO.
- Live IdP + hardware authenticator validation.
- Production deployment + customer validation.
