# Security Policy — AegisTrace

## Supported versions

| Version | Supported |
|---|---|
| 0.9.x | ✅ current |
| 0.2.x – 0.8.x | ⚠️ upgrade recommended |

## Reporting a vulnerability

Do **not** open a public issue for security problems. Report privately to the repository
owner (GitHub: `humoge7502`) via a private security advisory on the repository
("Security → Advisories → Report a vulnerability") or direct message. Include:

- affected version / commit, component (backend, SDK, console),
- reproduction steps or a proof-of-concept against a local instance,
- impact assessment, and whether you intend to publish.

We aim to acknowledge within 3 business days and to provide a remediation plan or a
mitigation within 14 days for critical/high findings. No bug bounty is offered; credit is
given in the advisory unless you prefer otherwise.

## Scope

In scope: the FastAPI backend (`backend/`), Python SDK (`sdk/`), Next.js console
(`frontend/`), deployment files (`deploy/`), and CI configuration. Out of scope: findings
that require a fully compromised client host or database admin (documented trust
assumptions, see below), missing hardening headers on third-party mock services, and
denial-of-service by sheer bandwidth.

## Security model in one page

- **AuthN**: per-tenant API keys (`at_...`, SHA-256 hashed at rest, prefix stored for
  identification). Keys can have an expiry, be rotated (old revoked, link recorded) and be
  revoked. Last active admin key of a tenant cannot be revoked. The bootstrap key is printed
  once on first startup unless `AEGISTRACE_BOOTSTRAP_KEY` is set. Humans can instead use
  console users: scrypt-hashed passwords (stdlib `hashlib.scrypt`, per-user salt, constant-
  time compare, min 12 chars) and server-side session tokens (`ats_…`, SHA-256 at rest,
  default 12h TTL, revoked on logout / password reset / disable, login rate-limited per
  client IP). Optional OIDC SSO (Enterprise `sso` feature) uses authorization-code + PKCE,
  single-use state/nonce and ID-token verification limited to RS256/ES256 with
  iss/aud/exp/nbf/nonce checks; `/auth/oidc/config` exposes public metadata only.
  **MFA**: users can enable TOTP (RFC 6238, 6 digits, 30 s, ±1 step) with single-use
  recovery codes stored as SHA-256 hashes; password logins then require a TOTP or recovery
  code (each TOTP code is single-use — replays of the same time step are rejected).
  **Lockout**: `AEGISTRACE_LOGIN_MAX_FAILURES` (default 8) failed attempts lock the
  account for `AEGISTRACE_LOGIN_LOCKOUT_MINUTES` (default 15); locked accounts get 423 only
  after a correct password (no account-state oracle). **Admin reset-MFA**
  (`POST /api/v1/users/{id}/mfa-reset`) clears MFA, lockout and sessions; audited and
  approval-guarded (`user.mfa_reset`) when two-person approval is enabled.
- **AuthZ**: role sets enforced server-side (`admin/operator/agent/viewer`) plus tenant
  scoping on every query. Cross-tenant identifiers return 404.
- **Isolation**: tenant-scoped uniqueness for external ids; every table carries `tenant_id`;
  isolation is covered by tests including the new endpoints (detections, evidence bundles,
  investigations, impact, key lifecycle).
- **Cryptography**: Ed25519 (via `cryptography`) over canonical JSON (sorted keys, compact
  separators, UTF-8). Certificates are in-toto Statement v1 documents and also carry a DSSE
  (PAE) signature for DSSE-envelope verification (`aegistrace-verify dsse`). Private keys
  live on disk (0600 best-effort on Windows) outside VCS and are never stored in the DB or
  returned by the API. Key IDs are recorded on certificates; verification resolves the
  public key from the registry (`signing_keys`). Rotation retires keys (old signatures
  verify); revocation invalidates them.
- **Governance**: high-risk admin actions (erasure, key revoke/rotate, signing-key
  rotate/revoke, policy updates, retention enforcement) can require **two-person approval**
  (`require_approvals`): a guarded call returns 202 with an approval id, a different admin
  key decides, and execution requires the approved id bound to the exact payload hash
  (single-use, audited).
- **Hash chains**: raw provenance events and audit rows are hash-chained per tenant with a
  tenant-row head. Verification (`/api/v1/evidence/chain/verify`, `/api/v1/audit/verify`)
  recomputes the chain. Authorised deletions are explicit: retention advances a floor
  anchor; erasure records erased sequence numbers in `erasure_log`.
- **Privacy**: content hashed by default (SDK + server-side re-sanitisation); secret
  patterns redacted on metadata; raw content only with explicit operator opt-in
  (`AEGISTRACE_ALLOW_CONTENT=true` or per-tenant `allow_content`). See `PRIVACY.md`.
- **Abuse controls**: per-key token bucket with bounded LRU-ish eviction (in-process) or
  shared fixed-window counters (`AEGISTRACE_RATE_LIMIT_BACKEND=db`, multi-instance safe;
  falls back to memory on counter errors), request body limits (`≤1000` events/batch, field
  lengths capped), parameter clamping (`limit`, `offset`, `max_depth`), admin-gated metrics
  endpoint, security headers (`nosniff`, `DENY`, `no-referrer`, `no-store`,
  `Content-Security-Policy: default-src 'none'`, `Permissions-Policy`, HSTS on HTTPS),
  CORS allow-list, request-id and W3C `traceparent` headers, structured access logging
  (optional JSON).
- **Detection / trust**: deviations from the expected contract drive trust states; runtime
  detections are explicit heuristics (`basis` + `confidence`) and are alert-only unless the
  tenant policy enables `enforce_detections`.

## Trust assumptions and known limitations (read before relying on signatures)

1. A fully compromised **client host** can fabricate plausible events. Server-side
   expected-state checks raise the bar (an attacker must match pinned digests/path/prompt
   hashes), but host-level attestation (TEE, measured boot) is not implemented.
2. Digest pinning at baseline registration is trust-on-first-use unless your change process
   governs it (approvals, review, CI-generated baselines).
3. Hash chains detect tampering by someone who can modify rows but not the tenant's chain
   head; an attacker with arbitrary write access to both is outside the model. **Signed
   chain-head checkpoints** (`GET /api/v1/evidence/chain/checkpoint`, stored outside the DB
   via `scripts/anchor_checkpoints.py`) extend this: a later rewrite of rows *and* chain
   head contradicts an anchored checkpoint. Storing anchors in WORM/append-only storage is
   the operator's job — the platform produces and verifies the artefact only.
4. The in-process rate limiter is per instance by default; for multi-instance deployments
   set `AEGISTRACE_RATE_LIMIT_BACKEND=db` (shared fixed-window counters) or front the API
   with a shared gateway limiter.
5. Provider/framework SDK integrations are stub-verified; live-provider paths are untested
   here (no credentials).
6. Detection rules are indicators, not proof of attack; false positives are expected.
   Tune thresholds (`detection_min_confidence`) and use the feedback loop.
7. No independent penetration test or certification has been performed. `docs/compliance/`
   describes readiness and what evidence exists; it is not a compliance certificate.
8. The optional AI investigation summary calls an operator-configured model provider; its
   output is interpretation, can be wrong, and is never treated as evidence (stored beside
   the deterministic report with a disclaimer).
9. OIDC SSO, SAML 2.0 SP, SCIM 2.0 and WebAuthn/passkeys (v0.11.0) are verified against local
   stubs / a software authenticator only; run them against your real IdP / hardware
   authenticator before relying on them. OIDC/SAML logins are not challenged for a local
   TOTP (the IdP owns federated MFA). The per-IP login limiter is in-process unless
   `AEGISTRACE_RATE_LIMIT_BACKEND=db`. WebAuthn/SAML/SCIM have no console UI yet (API-only).
11. TOTP secrets are encrypted at rest with AES-256-GCM (`enc:v1:...`; recovery codes are hashed) using `AEGISTRACE_TOTP_ENCRYPTION_KEY` or a generated dev fallback key file `totp.key` next to the signing key. Without a configured env/KMS key, host compromise exposes the fallback key. TOTP replay within the accepted window is rejected via `totp_last_used_step`; admin reset-MFA exists (`user.mfa_reset`). Concurrent chain appends serialise via a transaction-scoped PostgreSQL advisory lock (or SQLite WAL write lock) — verified on PostgreSQL 16 and SQLite under concurrent load. The concurrent-ingest probe (2,400 events) found and verified the fix for a chain-corruption race present before v0.6.
10. Console users and roles are tenant-wide; there is no per-project/per-environment
    authorization scope, and user emails are globally unique across tenants.

## Secrets handling

- Never commit keys, database URLs with passwords, or `.env` files (`.gitignore` covers
  `*.pem`, `*.key`, `.env*`, `backend/keys/`, `backend/data/`).
- The CI runs `scripts/secret_scan.py` over tracked files.
- Rotate the bootstrap admin key after first login (`POST /api/v1/auth/keys` + revoke old).
- If a signing key is compromised: rotate (`POST /api/v1/keys/rotate`), then revoke the old
  key (`POST /api/v1/keys/{key_id}/revoke`) — every certificate it signed becomes invalid.

## Security testing in this repository

`backend/tests/test_security.py`, `test_audit_fixes.py`, `test_enterprise.py`,
`test_evidence.py`, `test_detection.py`, `test_impact.py`, `test_ingest_v2.py` cover auth,
RBAC, tenant isolation, rate limiting, input validation, content sanitisation, hash-chain
tampering, signing-key rotation/revocation, certificate forgery, erasure and retention.
`docs/compliance/SECURITY_QUESTIONNAIRE.md` maps controls to evidence for due diligence.
