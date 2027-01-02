# AegisTrace — Testing Gap Analysis

_Date: 2027-01-02_

## Existing coverage (verified)

| Area | Files | Count / status |
|---|---|---|
| Backend unit+integration (SQLite) | 31 test files incl. `test_sdk_failure_telemetry.py` | **219+ passed** (SQLite); PG job in CI green |
| Identity/MFA | `test_identity.py`, `test_mfa.py`, `test_oidc.py`, `test_webauthn.py`, `test_saml_scim.py` | 40+ tests |
| Evidence/crypto | `test_evidence.py`, `test_checkpoints.py`, `test_v09.py`, `test_release_manifest.py`, `test_signer.py` | covered |
| Detections/impact/trust | `test_detection.py`, `test_impact.py`, `test_thesis_chain.py` | covered |
| SDK | `test_sdk.py`, `test_sdk_v2.py`, `test_sdk_integrations.py`, `test_sdk_failure_telemetry.py` | 19 + others |
| Tools/benchmarks | `benchmarks/attackbench.py`, `detection_bench.py`, `perf_benchmark.py` | result JSONs committed |
| TS SDK | `sdk-ts/test/*` (`node --test`) | 0 fail, 1 skipped |
| Frontend E2E | `frontend/tests/e2e.mjs` (Playwright) | 34/34 in CI run `53203652943` |

## Gaps

### T-001 (medium) — No cross-language golden canonical-JSON/hash vector test

- **Issue**: Python `aegistrace.redaction.canonical_json`/`hash_content` and TS `sdk-ts/src/redaction.js` are tested independently; no shared fixture asserts byte-identical hashes across languages.
- **Risk**: a formatting divergence would silently break backend fingerprint/baseline matching between Python- and TS-instrumented agents.
- **Fix**: `tests/golden/canonical_vectors.json` consumed by `backend/tests/test_sdk.py` and `sdk-ts/test/canonical.test.js`.
- **Owner**: Agent 9/13. **Status**: OPEN — P1.

### T-002 (medium) — Retention cleanup tests don't cover WebAuthn/SAML expired rows

- **Issue**: SEC-001 above; extend `test_mfa.py` retention test.
- **Status**: OPEN — P1 (coupled with SEC-001).

### T-003 (medium) — SCIM last-admin guard has no test (and currently no guard — SEC-002)

- **Status**: OPEN — P1 (coupled with SEC-002).

### T-004 (low) — No mutation/fuzz tests on evidence bundle & SAML parser

- **Issue**: malformed XML / truncated bundles are partly covered (`test_evidence.py`, `test_saml_scim.py` rejection cases) but no property-based/fuzz test exists. Optional property test with `hypothesis` not in deps (would add a dev dep).
- **Update (2027-01-02 evening)**: added `backend/tests/test_verify_fuzz.py` (27 tests, no new dependency): malformed certificates, DSSE envelopes, bundles, 200 random mutations of a valid bundle. Fuzzing found and fixed two real crash bugs in `sdk/aegistrace/verify.py` (non-dict `attestation`/`events` and non-dict `execution`/`signer`/`tenant`/`certificate` raised `AttributeError`). Verifier now rejects all malformed shapes safely (`valid: false`).
- **Status**: CLOSED for verifier (SAML parser negative cases remain covered in `test_saml_scim.py`; no hypothesis dependency added).

### T-005 (low) — WebAuthn/SAML/SCIM and passkey UI untested in browser E2E

- **Issue**: Playwright suite covers main console flows; the new identity APIs have no browser flow (no UI exists yet — AG-009).
- **Status**: OPEN — deferred with AG-009.

### T-006 (low) — Live provider / live IdP integration tests are env-gated but no test file exists yet for live providers

- **Issue**: `INTEGRATIONS.md` documents stub-only; a standardised env-gated live conformance test (skip unless `AEGISTRACE_LIVE_*` set) does not exist. Add tiny env-gated smoke tests that skip cleanly (honest: skipped in CI).
- **Status**: OPEN — P2 (satisfies "environment-gated integration tests" requirement without credentials).

### T-007 (low) — `test_sdk_failure_telemetry.py` does not yet cover LangChain/LlamaIndex callbacks' error paths

- Note: LangChain/LlamaIndex error callbacks record error_type already (existing `test_sdk_integrations.py` covers LangChain error callbacks). Minor coverage addition optional.
- **Status**: closed as covered by existing tests (verify in Stage E).
