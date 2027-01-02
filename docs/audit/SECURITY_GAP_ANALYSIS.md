# AegisTrace — Security Gap Analysis

_Date: 2027-01-02 · Basis: source review of auth/RBAC/tenancy/crypto/evidence layers + existing tests + prior audit docs (`docs/security/V0.9-SECURITY-REVIEW.md`, `V0.10-AUDIT.md`, `AGENT-ARCHITECTURE-AUDIT.md`). Not an independent penetration test._

## Verified controls (with evidence)

| Control | Evidence | Status |
|---|---|---|
| Tenant isolation on reads/writes | `tenant_uuid(auth)` + `where(tenant_id==...)` in every router; `test_security_review.py` (cross-tenant session revoke, MFA reset, approval decide blocked); `test_saml_scim.py` cross-tenant SCIM test | Verified by tests |
| RBAC | `require_role(minimum=...)` / explicit role sets (`READ_ROLES`, `MUTATE_ROLES`, `INGEST_ROLES`); viewer denied on keys/approvals/MFA reset (tests) | Verified by tests |
| Password hashing + lockout + rate limit | scrypt `core/passwords.py`; `login_max_failures` lockout (`test_mfa.py`); per-IP `login_rate_ok`; DB-backed limiter option | Verified by tests |
| TOTP secret at rest | AES-256-GCM `enc:v1:` (`core/security.py`), tamper fail-closed, legacy plaintext migration (`test_mfa.py`) | Verified by tests |
| Evidence signature verification | Ed25519 canonical JSON + DSSE PAE; key registry rotation/retirement/revocation; `certs/service.py`, `evidence/chain.py` | Verified by tests |
| Hash-chain tamper detection | `verify_event_chain` / `verify_audit_chain`; erasure-log floor exemptions (`test_evidence.py`, `test_security_review.py`) | Verified by tests |
| Approvals (two-person) | `governance/approvals.py`; self-approval denied; single-use consumption (`test_governance.py`) | Verified by tests |
| WebAuthn ceremony | `api/webauthn.py`: single-use challenge, RP ID/origin/UP verification via `webauthn`, sign-counter guard, session issuance (`test_webauthn.py`) | Verified with software authenticator |
| SAML signature validation | `core/saml.py`: `signxml` X.509 verification, Issuer/Audience/Destination/Recipient/time conditions, assertion-ID replay block (`test_saml_scim.py`) | Verified with self-signed stub IdP |
| AI summary prompt injection | investigator notes + description withheld; hashes only; framing; output contract; rate limit (`test_ai_summary.py`, 7 tests) | Verified by tests |
| Secret scanning / container scanning | CI `backend` secret_scan, `container-scan` trivy job green on `c0e38d7` | Verified in CI |

## Open risks / gaps

### SEC-001 (medium) — Passkey counters and WebAuthn challenge rows not pruned by retention

- **Location**: `backend/app/api/webauthn.py` (`WebAuthnChallenge` rows with 5-min TTL), `backend/app/maintenance/`
- **Evidence**: `webauthn_challenges` and `saml_states` rows are deleted on consume but expired rows from abandoned ceremonies accumulate. No cleanup in retention job.
- **Root cause**: retention run covers `UserSession` + `OidcState` only (`test_mfa.py::test_retention_cleans_expired_identity_artifacts`).
- **Fix**: extend maintenance cleanup to delete expired `WebAuthnChallenge` and `SamlState` (including `assertion:*` rows older than 24h) rows.
- **Regression test**: assert expired challenge/saml rows removed, live rows kept.
- **Owner**: Agent 3/11. **Severity**: medium (storage growth, DoS surface). **Status**: OPEN — P1 candidate.

### SEC-002 (medium) — SCIM PATCH `active=false` on the last active admin could lock out admin access

- **Location**: `backend/app/api/scim.py::patch_user` / `delete_user`
- **Evidence**: `api/users.py::update_user` blocks disabling/demoting the last active admin (`active_admin_users == 0` → 422). SCIM path does not perform that check.
- **Root cause**: SCIM lifecycle was written separately without reusing the last-admin invariant.
- **Fix**: apply the same last-admin guard in SCIM PATCH/DELETE (`status=DISABLED` or role change on last active admin → 422/scimType `mutability`), plus test.
- **Severity**: medium. **Owner**: Agent 3. **Status**: OPEN — P1 candidate.

### SEC-003 (low) — WebAuthn login options with no email returns empty `allowCredentials`

- **Location**: `backend/app/api/webauthn.py::login_options`
- **Note**: `allow_credentials=None` is valid for discoverable credentials, but `user_id` is not recorded when email is omitted, so the challenge is not bound to a user; verification still requires a stored passkey matching `id`, which is acceptable. Risk: username enumeration timing? `login_options` does not reveal whether the email exists (no error), good. **Not a vulnerability**; documented behaviour.
- **Status**: informational.

### SEC-004 (low) — `ExternalKeySigner` trust assumptions depend on operator adapter

- **Location**: `backend/app/evidence/signer.py`
- **Mitigation**: registry checks injected key matches registered public PEM; adapter signature length validated (64 bytes). No hardware attestation claimed.
- **Status**: documented (`OPERATIONS.md`).

### SEC-005 (low) — Live identity-provider / live provider validation pending

- OIDC (`test_oidc.py`), SAML (`test_saml_scim.py`), WebAuthn (`test_webauthn.py`) are all tested against local stubs/software authenticators only. Live IdP/authenticator/providers remain **unverified** (external blocker).
- **Status**: PENDING external credentials/environment.

### SEC-006 (low) — `check_migrations.py` not in CI

- **Evidence**: `.github/workflows/ci.yml` runs `scripts/check_migrations.py` only in the local gate record; CI postgres job runs `alembic upgrade head` but does not check zero-drift against models. Confirm in Stage A follow-up: add `check_migrations.py` to CI backend job (low risk, prevents schema drift).
- **Status**: OPEN — P2 candidate (verify workflow first).

### SEC-007 (low) — `docs/audit` references / retention doc freshness

- After adding WebAuthn/SAML/SCIM tables, `DATA_RETENTION.md` should mention the new identity tables. Documentation sync in Stage G.
