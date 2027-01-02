# AegisTrace — Forensic Security Validation & Red-Team Results (v0.11.0 + audit cycle, 2027-01-02)

> This is an **internal self-assessment by the build/QA team**, not an independent
> penetration test or certification. Card 008 (external pen test / SOC 2 / ISO) remains
> **PENDING** — no external auditor has been engaged and no certification exists.

## Scope validated

| Surface | Method | Result |
|---|---|---|
| Auth (password, lockout, TOTP replay, recovery codes, session revoke) | Automated regression tests (`test_identity.py`, `test_mfa.py`, `test_security_review.py`) | PASS |
| OIDC SSO (PKCE, nonce, signature, issuer/audience, state replay) | Local stub IdP (`test_oidc.py`) | PASS (stub) |
| WebAuthn/passkeys (registration, login, replay, origin, counter, unknown cred) | Software ES256 authenticator (`test_webauthn.py`) | PASS (software authenticator) |
| SAML 2.0 (signature, issuer, audience, destination, validity window, replay) | Self-signed RSA stub IdP via `signxml` (`test_saml_scim.py`) | PASS (stub; 8+ negative cases) |
| SCIM 2.0 (tenant scoping, lifecycle, last-admin guard) | `test_saml_scim.py` (incl. new `test_scim_cannot_disable_or_demote_last_active_admin`) | PASS |
| RBAC + tenant isolation | `test_security_review.py`, `test_enterprise.py`, `test_saml_scim.py` | PASS |
| Evidence tampering (certificates, bundles, chain, checkpoints) | `test_evidence.py`, `test_v09.py`, `test_checkpoints.py`, `test_signer.py` | PASS |
| Key lifecycle (rotate/retire/revoke, injected PEM, external signer boundary) | `test_evidence.py`, `test_signer.py` | PASS |
| AI summary prompt injection + staleness + output contract + rate limit | `test_ai_summary.py` (7 tests) | PASS |
| SDK failure telemetry | `test_sdk_failure_telemetry.py` (6 tests) + `test_sdk_integrations.py` | PASS |
| Cross-language canonical vectors (Python↔TS) | `test_golden_vectors.py` + `sdk-ts/test/canonical.test.mjs` | PASS |
| Secret scanning | `scripts/secret_scan.py` | clean (430 tracked files) |
| Static analysis | ruff CI selection / bandit `-ll` | clean |
| Migration safety | `scripts/check_migrations.py` (in CI) | zero drift |

## Findings raised and disposition in this audit cycle

| ID | Severity | Finding | Disposition |
|---|---|---|---|
| AG-001 | high | Failed model/tool calls produced zero recorded steps (invisible in observed path) | **Fixed** (`15e4751`, 6 tests) |
| SEC-001 | medium | Expired WebAuthn challenge + SAML state rows never pruned | **Fixed** (`d15e291`, extended retention test) |
| SEC-002 | medium | SCIM could disable/demote last active admin (lockout) | **Fixed** (`d15e291`, regression test) |
| T-001 | medium | No cross-language golden canonical vector test | **Fixed** (`d15e291`, both SDK suites green) |
| AG-002/003/004 | medium | AI-summary prompt injection via notes; stale summary shown live; shared LangChain handler state | Previously fixed (`1eb3baa`, `82c36d6`) |
| AG-005/P-002 | medium | No OTel GenAI span ingestion | Open (roadmap; documented) |
| P-001/AG-009 | medium | Passkey/SAML/SCIM have no console UI | Open (documented limitation) |
| AG-007/P-005 | low | SDK version strings `0.10.1` vs backend `0.11.0` | **Fixed** (Stage C) |
| AG-006 | low | Duplicate AI-summary disclaimer | Open (cosmetic) |

## Honest limitations (not validated)

- **Live providers** (OpenAI, Anthropic, Gemini, Bedrock, Azure, HF, LiteLLM): only stub/fake tests; env-gated `test_live_providers.py` skips without credentials (3 skipped).
- **Live identity providers / hardware authenticators**: OIDC/SAML/WebAuthn tested against local stubs/software authenticator only.
- **Independent penetration test**: not performed (external).
- **Container/Trivy**: CI job green on `c0e38d7`; no new container scan run in this local session (no Dockerfile/image changes since).
- **PostgreSQL**: CI job green on `c0e38d7`; no new PG run in this local session after Stage B/C (new code is SQLite+PG portable SQL; CI will validate on merge).

## Red-team scenario inventory (implemented tests, synthetic fixtures)

| Scenario class | Covered by | Result |
|---|---|---|
| Cross-tenant IDOR on sessions/MFA/approvals/SCIM | `test_security_review.py`, `test_saml_scim.py` | blocked (404/403) |
| Evidence tampering (cert statement, bundle, chain rows, checkpoint) | `test_evidence.py`, `test_checkpoints.py`, `test_v09.py` | detected / verification false |
| Replay: OIDC state, TOTP code, WebAuthn challenge/counter, SAML assertion | `test_oidc.py`, `test_mfa.py`, `test_webauthn.py`, `test_saml_scim.py` | rejected (400/401) |
| Prompt injection in investigator notes/description | `test_ai_summary.py` | withheld from model |
| Auth bypass (alg none/HS256 JWT, wrong-key signature, unsigned SAML) | `test_oidc.py`, `test_saml_scim.py` | rejected (401) |
| Approval bypass (self-approve, reuse) | `test_governance.py` | rejected |
| Rate limit / queue saturation / concurrency | `test_mfa.py`, `test_concurrency.py`, `test_enterprise.py` | enforced |
| Malicious provider response (500/empty/malformed) | `test_ai_summary.py` | 502, no partial state |
| SCIM privilege lockout (last admin) | `test_saml_scim.py` (new) | rejected (422) |
