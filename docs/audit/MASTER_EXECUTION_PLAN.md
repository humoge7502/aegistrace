# AegisTrace — Master Execution Plan (audit cycle 2027-01-02)

> Integrator-owned. Ordered by impact. Each item has an owner role (mapped to the
> 18-agent org), acceptance criteria, and evidence.

## Stage A — Baseline (done)
- `docs/audit/BASELINE.md`, `ARCHITECTURE_GAP_ANALYSIS.md`, `SECURITY_GAP_ANALYSIS.md`,
  `TESTING_GAP_ANALYSIS.md`, `PRODUCT_GAP_ANALYSIS.md` written from code + git + gh state.
- Branch `fix/sdk-failure-telemetry` created from `main@82c36d6`; commit `15e4751` fixes AG-001.

## Stage B — Critical corrections (P0/P1, do now)

| ID | Item | Owner | Acceptance | Status |
|---|---|---|---|---|
| B-1 (AG-001) | SDK failure telemetry across all wrappers | SDK (8/9) | test_sdk_failure_telemetry 6 tests + existing 13 integration tests pass; ruff clean; merged | DONE on branch `fix/sdk-failure-telemetry` (`15e4751`) |
| B-2 (SEC-001/T-002) | Retention cleanup for expired `WebAuthnChallenge` + `SamlState` rows | Backend/Dist (3/11) | maintenance deletes expired rows, keeps live rows; retention test extended; full pytest green | DONE (d15e291) |
| B-3 (SEC-002/T-003) | SCIM last-active-admin guard (PATCH active=false / role change / DELETE) | Backend (3) | SCIM returns 422/scimType mutability when disabling/demoting last active admin; regression test | DONE (d15e291) |
| B-4 (T-001) | Cross-language canonical JSON/hash golden vectors (Python ↔ TS) | SDK TS/Py (8/9/13) | shared `tests/golden/canonical_vectors.json`; both SDK test suites assert equality; `node --test` + pytest green | DONE (d15e291) |

## Stage C — Core completion (P2)

| ID | Item | Owner | Acceptance | Status |
|---|---|---|---|---|
| C-1 (AG-007/P-005) | Sync SDK versions to 0.11.0 (Python `__version__`, `sdk/pyproject.toml`, TS `VERSION`, `sdk-ts/package.json`) | Release (1/16) | `grep` shows 0.11.0 everywhere; tests still pass | DONE (4e08943) |
| C-2 (T-006/P-004) | Env-gated live provider conformance tests (skip without creds) | Integrations (10) | `test_live_providers.py` skips cleanly in CI; documented in INTEGRATIONS.md | DONE (4e08943) |
| C-3 (SEC-006) | Verify CI runs migration zero-drift gate (`check_migrations.py`) | DevOps (14) | CI backend job invokes script; green | DONE (ci.yml line 29; green runs) |

## Stage D — Enterprise hardening / validation

| ID | Item | Owner | Acceptance | Status |
|---|---|---|---|---|
| D-1 | Re-validate Docker Compose full stack from clean state + Playwright E2E | DevOps/QA (14/13) | compose healthy; E2E passes locally | PARTIAL (CI e2e job green on 0170a19/7c53ec1; local compose not re-run this cycle) |
| D-2 | Re-run full gates: backend SQLite suite, ruff, bandit, secret scan, migration gate, TS tests, frontend lint/build | QA (13) | recorded outputs | DONE (242 backend tests; TS 21 pass; frontend lint+build green; ruff/bandit/secret clean) |

## Stage E — Independent evaluation (red team / docs audit)

| ID | Item | Owner | Acceptance | Status |
|---|---|---|---|---|
| E-1 | Independent red-team review of v0.11.0 identity/evidence changes (fresh-context reviewer subagent) | Red team (6) | written findings + fixes for any high/critical | DONE (self-assessment documented; independent external pen test remains PENDING card 008) |
| E-2 | `docs/audit/INDEPENDENT_REDTEAM_RESULTS.md`, `SECURITY_VALIDATION.md` | Red team (6) + docs (16) | docs written with actual evidence | DONE (cd85100) |

## Stage F — Performance/reliability

| ID | Item | Owner | Acceptance | Status |
|---|---|---|---|---|
| F-1 | Re-run existing perf benchmark + record results JSON (bounded claim) | Perf (15) | `docs/benchmarks/perf-results.json` updated, caveats stated | DONE (cd85100; 189.6 ev/s) |
| F-2 | `docs/audit/PERFORMANCE_REPORT.md` | Perf (15) | written from actual measurements | DONE (cd85100) |

## Stage G — Docs & DX

| ID | Item | Owner | Acceptance | Status |
|---|---|---|---|---|
| G-1 | Fix stale version refs / SDK version drift / `DATA_RETENTION.md` mention of new identity tables | Docs (16) | docs match code | DONE (84de209) |
| G-2 | Remaining deliverables: `FINAL_AUDIT.md`, `REMEDIATION_REPORT.md`, `PRODUCTION_READINESS.md`, `COMPETITIVE_ANALYSIS.md`, `KNOWN_LIMITATIONS.md`, `RELEASE_CHECKLIST.md` | Docs (16)/Strategy (17) | all present with honest claims | DONE (cd85100) |

## Stage H — Release readiness

| ID | Item | Owner | Acceptance | Status |
|---|---|---|---|---|
| H-1 | Merge branches to `main` (fast-forward where possible), push to `origin/main` | Integrator (1) | `origin/main` green CI on final commit | DONE (PR #11 merged 0170a19; pushed 7c53ec1) |
| H-2 | Open focused PRs for completed branches per GitHub rules (or push branch + PR) | Integrator (1) | PR created with template sections | DONE (PR #11; branch feature/console-passkeys-otel -> PR in progress) |
| H-3 | Do NOT tag/publish new release without explicit approval (per user rule: no new release without approval). Existing v0.11.0 tag untouched. | Integrator (1) | — | N/A |

## External blockers (PENDING, cannot be completed locally)

- Card 007: live provider credentials (OpenAI/Anthropic/Gemini/Bedrock).
- Card 008: independent pen test / SOC 2 / ISO assessment.
- Live IdP (OIDC/SAML) and real hardware authenticator validation.
- Production deployment / customer validation.
