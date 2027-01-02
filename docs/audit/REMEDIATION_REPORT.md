# AegisTrace — Remediation Report (audit cycle 2027-01-02)

## Commits produced in this cycle

| Commit | Branch | Change |
|---|---|---|
| `15e4751` | `fix/sdk-failure-telemetry` | SDK failure telemetry across all provider/tool wrappers + `_failures.py` + 6 regression tests (`test_sdk_failure_telemetry.py`) |
| `d15e291` | `fix/sdk-failure-telemetry` | Retention prunes expired WebAuthn/SAML rows; SCIM last-active-admin guard; cross-language golden vectors (`tests/golden/canonical_vectors.json`, `test_golden_vectors.py`, `sdk-ts/test/canonical.test.mjs`); Stage A audit docs |
| (Stage C, this commit) | `fix/sdk-failure-telemetry` | SDK version sync to 0.11.0 (Python `__version__`, TS `VERSION`); env-gated live provider conformance tests (`test_live_providers.py`); Stage E/F docs |

(Commits prior to this cycle on `main` ahead of `origin/main`: `1eb3baa`, `82c36d6` — AI-summary
hardening, LangChain handler stacks, stale indicator.)

## Defects fixed in this cycle

1. **AG-001 (high)** — SDK wrappers recorded no step when a model/tool call raised. Fixed with
   `record_failure()` (records `error_type`, `error_hash`, `failed: true`, re-raises unchanged;
   message never stored). Baseline eval confirmed 0 steps recorded before fix; after fix all
   wrappers record 1 errored step. Tests: `test_sdk_failure_telemetry.py` (6) + existing 13 integration tests.
2. **SEC-001 (medium)** — retention job now deletes expired `WebAuthnChallenge` and `SamlState`
   rows (incl. 24h-expired assertion replay markers) and reports counts; live rows preserved.
   Test: extended `test_mfa.py::test_retention_cleans_expired_identity_artifacts`.
3. **SEC-002 (medium)** — SCIM PATCH/DELETE now enforce the last-active-admin invariant
   (SCIM 422 `scimType: mutability`), matching `users.py`.
   Test: `test_saml_scim.py::test_scim_cannot_disable_or_demote_last_active_admin`.
4. **T-001 (medium)** — shared cross-language canonical JSON/hash golden vectors consumed by both
   Python (`test_golden_vectors.py`) and TypeScript (`sdk-ts/test/canonical.test.mjs`).
5. **AG-007/P-005 (low)** — SDK version strings synced to `0.11.0`.
6. **T-006/P-004 (low)** — env-gated live provider conformance tests added (3 tests skip cleanly
   without credentials — honest, not fake-passing).

## Verification evidence (this cycle)

| Gate | Command | Result |
|---|---|---|
| SDK failure telemetry + integrations | `pytest backend/tests/test_sdk_failure_telemetry.py backend/tests/test_sdk_integrations.py` | **19 passed** |
| Stage B targeted | `pytest test_golden_vectors.py test_mfa.py::test_retention... test_saml_scim.py` | **8 passed** |
| Live tests skip behavior | `pytest backend/tests/test_live_providers.py -q -rs` | **3 skipped** (no creds) |
| TS SDK | `node --test` (sdk-ts) | **21 pass, 0 fail, 1 skipped** |
| Full backend suite | `pytest backend/tests` | **227 passed, 3 skipped** (+ 1 setup artifact from `-p no:logging` disabling `caplog`; `test_otel.py` alone = **15 passed**) |
| Ruff (CI selection) | `ruff check backend sdk --select E9,F63,F7,F82,F401,F811,F841 --ignore E402` | all checks passed |
| Bandit | `bandit -q -r backend/app sdk/aegistrace -ll` | clean |
| Secret scan | `scripts/secret_scan.py` | clean (430 tracked files) |
| Perf benchmark | `benchmarks/perf_benchmark.py` | 189.6 ev/s, 200 executions propagated, invariants ok |

## Not run in this local session (honest)

- Docker Compose stack re-validation and Playwright E2E (CI `e2e` job was green on `c0e38d7`;
  no frontend/compose changes in this cycle beyond none).
- PostgreSQL 16 local run (CI `postgres` job green on `c0e38d7`; Stage B/C SQL is portable).
- Migration gate re-run after no model changes (no migration added this cycle; verified CI runs it).

## Remaining open items

- See `MASTER_EXECUTION_PLAN.md` Stages C-remaining / D / E-2 / F-2 / G-2 / H.
- External blockers: card 007 (live provider keys), card 008 (external pen test/certification),
  live IdP/hardware authenticator validation, production deployment/customer validation.
