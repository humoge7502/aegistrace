# Security Architecture Brief — AegisTrace v0.9.2

Audience: CISOs, security architects and technical due-diligence reviewers.
Scope: what the shipped code at v0.9.2 actually enforces, where its trust boundaries are, and
what it explicitly does **not** claim. Nothing here is a certification or audit opinion; no
independent penetration test or compliance audit has been performed.

## 1. What AegisTrace is (and is not)

AegisTrace is a self-hosted execution-integrity layer for AI agents. It records provenance
(what model, prompts, tools, MCP servers, retrieval sources and dependencies participated in
an execution), compares it to a registered expected contract, runs runtime detection rules,
propagates component compromise to affected outputs, and issues Ed25519-signed evidence that
can be verified offline.

It is **not** a runtime sandbox, firewall, model guardrail proxy, or host-integrity agent. It
does not sit in the request path of the LLM call — the application emits telemetry via an SDK
and the backend evaluates it asynchronously or synchronously at ingestion.

## 2. Trust boundaries

```
┌──────────────────────────────────────────────┐
│ Customer-controlled agent host               │
│  Python/TS SDK instrumented process          │  ← Boundary 1: SDK is self-reported
│  (holds agent API key at_..., role=agent)    │    telemetry. A compromised host can
└──────────────────────┬───────────────────────┘    withhold or fabricate events.
                       │ HTTPS, X-API-Key
┌──────────────────────▼───────────────────────┐
│ AegisTrace backend (FastAPI, /api/v1)        │  ← Boundary 2: authentication boundary.
│  RBAC, tenant scoping, rate limits,          │    Every query is tenant-scoped; roles
│  sanitisation, validation, chain append      │    are checked server-side per endpoint.
└──────────────────────┬───────────────────────┘
                       │ SQL (SQLAlchemy, parameterised)
┌──────────────────────▼───────────────────────┐
│ SQLite / PostgreSQL + tenant hash chains     │  ← Boundary 3: database. Hash chains
│ Signing-key files (Ed25519 PEM, 0600)        │    detect row tampering unless the
└──────────────────────┬───────────────────────┘    attacker can rewrite rows AND the
                       │                            tenant chain head.
┌──────────────────────▼───────────────────────┐
│ Independent verifier (offline, no console)   │  ← Boundary 4: verifier trusts only
│  `aegistrace-verify` + out-of-band public key│    the operator's public key (PEM
└──────────────────────────────────────────────┘    supplied out-of-band), not the DB
                                                     or dashboard.
```

**Boundary 1 caveat is the most important one.** Signatures prove what AegisTrace recorded and
attested, not that the client told the truth. Server-side expected-state checks (pinned
digests, path, prompt hashes) raise the bar for a fabricating client, and withheld evidence is
itself a deviation (`missing_provenance` → `UNKNOWN`), but host-level attestation (TEE,
measured boot, eBPF) is not implemented.

## 3. Evidence model

### 3.1 Algorithms and formats

| Primitive | Implementation |
|---|---|
| Canonical JSON | `backend/app/core/crypto.py`: `json.dumps(sort_keys=True, separators=(",",":"), ensure_ascii=False)` UTF-8 |
| Signatures | Ed25519 via `cryptography`; private keys never stored in DB or returned by the API |
| Statement format | in-toto Statement v1 (`https://in-toto.io/Statement/v1`) |
| Certificate predicate | `https://aegistrace.dev/attestations/execution-trust/v1`; subject digest = execution fingerprint (`sha256` over ordered `{kind,target,digest}`); certs carry both a canonical-JSON signature and a DSSE PAE signature (`certificates.dsse_signature`) |
| Evidence bundle | Self-contained JSON: execution, baseline, components, chained raw events, integrity events, detections, trust decisions, outputs, certificate, chain status, signer public PEM, and an `attestation` (in-toto Statement + signature + `dsse` envelope) over `bundle_sha256` (`sha256` of canonical JSON of the bundle excluding `attestation`, `signer`, `bundle_sha256`) |
| Chain-head checkpoint | `GET /api/v1/evidence/chain/checkpoint` returns a DSSE-wrapped in-toto Statement (`https://aegistrace.dev/attestations/chain-checkpoint/v1`) over both tenant chain heads and floors |
| Hash chains | Per-tenant, linear; `entry_hash = "sha256:" + sha256(prev_hash + "\n" + canonical_json(entry_fields))`; raw-event chain fields: `tenant_id, chain_seq, event_id, kind, execution_external_id, payload, schema_version, event_ts, received_at`; audit chain fields: `tenant_id, chain_seq, actor, action, object_kind, object_id, detail, created_at` |

### 3.2 Offline verification (`aegistrace-verify`)

- `aegistrace-verify certificate cert.json --public-key operator.pem [--fingerprint sha256:...]`
  checks signature, optional DSSE signature + payload match, `status == ACTIVE`, and optional
  subject fingerprint.
- `aegistrace-verify bundle bundle.json --public-key operator.pem` recomputes
  `bundle_sha256`, verifies the attestation signature and DSSE signature, checks subject and
  predicate hashes, recomputes every included event's `entry_hash`, and verifies the
  certificate signature when signed by the same key (a rotated key is reported as `null`
  check, verifiable out-of-band).
- `aegistrace-verify dsse envelope.json --public-key operator.pem` verifies DSSE PAE
  envelopes, including release manifests and checkpoints.

Exit code 0 = valid, 1 = invalid, 2 = usage/IO error. Passing the public key out-of-band is
stronger than relying on the key embedded in a bundle.

### 3.3 Key lifecycle

- Registry table `signing_keys` stores `key_id`, algorithm, public PEM, private-key filename
  and status (`active | retired | revoked`). Private keys are PEM files on disk next to
  `AEGISTRACE_SIGNING_KEY_PATH` (0600 best effort; on Windows chmod is best-effort and ACLs
  must be set by the operator).
- **Rotation** (`POST /api/v1/keys/rotate`, admin, approval-guarded kind
  `signing_key.rotate`): retires the active key, writes `<key_id>.pem` to the keys directory,
  activates the new key, and **immediately refreshes** `app.state.signing_key`,
  `public_key_pem` and `key_id` so subsequent issuances use the new key without restart.
  Startup resolves the active registry key, so rotations survive restarts. Retired keys keep
  verifying historical signatures.
- **Revocation** (`POST /api/v1/keys/{key_id}/revoke`, admin, approval-guarded kind
  `signing_key.revoke`): only non-active keys; certificates signed by a revoked key fail
  verification (`signing key ... REVOKED`).
- Public verification keys are exposed unauthenticated at `GET /api/v1/keys/public`
  (non-revoked only) by design so independent verification does not require console access.

### 3.4 Chain verification and authorised deletions

- `GET /api/v1/evidence/chain/verify` (read role) and `GET /api/v1/evidence/chain/verify-full`
  (adds signing-key registry status) recompute both chains from the tenant floor anchor.
- **Retention** deletes the expired prefix and advances `event_chain_floor_{seq,hash}`; the
  retained suffix verifies from the floor.
- **Erasure** (`DELETE /api/v1/executions/{id}`, admin, approval-guarded `execution.erase`)
  deletes the execution and derived rows, records exact erased sequence numbers in
  `erasure_log`, and appends an `execution.erased` audit row. Verification accepts gaps and
  trailing deletions only for sequences recorded in `erasure_log`.
- **External anchoring**: `scripts/anchor_checkpoints.py capture` appends signed checkpoints to
  a JSONL file and `verify` checks signatures, statement shape, subject digest, tenant
  consistency and monotonic sequences offline. Storing anchors in WORM/append-only storage
  outside the database is the operator's responsibility — the platform produces and verifies
  the artefact only.

## 4. Access control, tenancy and governance

- **Authentication**: per-tenant API keys (`at_…`, SHA-256 hashed at rest, prefix stored,
  optional expiry), console users (scrypt password hashes, per-user salt, min 12 characters)
  and server-side session tokens (`ats_…`, SHA-256 at rest, default 12h TTL,
  `AEGISTRACE_SESSION_TTL_HOURS`), both accepted via `X-API-Key` or `Authorization: Bearer`.
  Optional OIDC authorization-code + PKCE (RS256/ES256, state/nonce, domain allow-list, JIT
  provisioning, Enterprise `sso` entitlement; verified against a local stub IdP only).
- **MFA**: TOTP (RFC 6238, 6 digits, 30s, ±1 step) for password logins, 8 single-use recovery
  codes stored as SHA-256 hashes, replay prevention via `users.totp_last_used_step`, admin
  reset-MFA (`POST /api/v1/users/{id}/mfa-reset`, approval-guarded, audited). OIDC logins are
  governed by the IdP's MFA. See `SECURITY.md` / the TOTP at-rest note for secret storage
  status; database/volume encryption is the operator's control.
- **Lockout and limits**: per-account lockout (`AEGISTRACE_LOGIN_MAX_FAILURES=8`,
  `AEGISTRACE_LOGIN_LOCKOUT_MINUTES=15`; 423 only after a correct password so there is no
  account-state oracle), per-IP login limiter (`20/min`), per-key request limiter
  (`600/min`, in-process token bucket with bounded LRU eviction, or DB-backed fixed-window
  counters when `AEGISTRACE_RATE_LIMIT_BACKEND=db`).
- **RBAC**: `admin > operator > agent (ingest-only) | viewer` enforced server-side per
  endpoint; role changes take effect immediately for sessions.
- **Tenant isolation**: every tenant-owned table carries `tenant_id`; every query filters on
  the authenticated tenant; cross-tenant identifiers return 404. Console users are tenant-wide
  (no per-project RBAC); user emails are globally unique.
- **Two-person approvals** (`require_approvals` per tenant or globally): eight guarded kinds
  (`execution.erase`, `key.revoke`, `key.rotate`, `signing_key.revoke`, `signing_key.rotate`,
  `policy.update`, `retention.run`, `user.mfa_reset`). First call returns **202** with an
  approval id bound to the canonical payload hash; a different admin key or user must decide
  (`requester cannot decide their own approval request`); approval is single-use (`CONSUMED`);
  audited (`approval.request`, `approval.decide`, `approval.consume`). Pending approvals do not
  expire automatically.
- **Audit trail**: hash-chained `audit_log` per tenant (actor, action, object, detail) covering
  ingestion batches, baselines, trust changes, keys, policies, org/plan changes, approvals,
  retention, erasure, identity and MFA events. `GET /api/v1/audit` (admin) and
  `GET /api/v1/audit/verify` (admin).
- **Defence in depth**: hash-by-default payload sanitization on the SDK and again server-side;
  secret-pattern redaction; Pydantic validation and control-character rejection; bounded
  batches (`≤1000` events), param clamping, `limit≤200`/`500`; security headers (`nosniff`,
  `DENY`, `no-referrer`, `no-store`, `Content-Security-Policy: default-src 'none'`,
  `Permissions-Policy`, HSTS on HTTPS); CORS allow-list; same-origin check on state-changing
  console proxy routes; request-id and W3C `traceparent` propagation; structured JSON logging
  option.

## 5. Honest limitations (disclose before relying on signatures)

1. **Compromised client host** can fabricate plausible events. Server-side expected-state
   checks and certificate signing keys (never client-side) raise the bar; host-level
   attestation is not implemented.
2. **Digest pinning is trust-on-first-use** unless baseline registration is governed by a
   change process. Baselines are not signed or approval-guarded by default (only policy
   updates are in the approval list).
3. **Hash chains are tamper-evident against DB-only tampering** — an attacker with write
   access to both rows and the tenant chain head is outside the base model; signed checkpoints
   stored in WORM storage are needed to close that gap, and shipping them is operator work.
4. **Detection rules are heuristics** over self-reported telemetry. `basis=observed` means
   the signal is present in recorded telemetry; `basis=inferred` is a heuristic lead. Alert-
   only by default (`enforce_detections=false`); false positives are expected.
5. **Rate limiting is per-instance** unless `AEGISTRACE_RATE_LIMIT_BACKEND=db` is set. Per-event
   replay nonces are not implemented; a stolen long-lived agent key can replay batches (mitigated
   by `event_id` idempotency and duplicate-fingerprint detection AT-D010/AT-D013).
6. **No KMS/HSM or Sigstore keyless**; private keys are files on disk. No per-project RBAC,
   no SAML/SCIM, no WebAuthn/passkeys, no refresh-token rotation.
7. **OIDC, provider SDK integrations and the optional AI summary** are verified against local
   stubs only; run against your real IdP/provider before relying on them. The AI summary is
   labelled `ai_generated: true` and is never evidence.
8. **Encryption at rest** is not performed by the application (database files and backups are
   the operator's encrypted volumes; TLS termination is at the operator's ingress).
9. **No independent penetration test, SOC 2 / ISO 27001 audit or certification.** Compliance
   documents are readiness mapping only. Benchmarks (AttackBench 14/14, DetectionBench 14/14,
   rules v1.1.0) use fixtures authored alongside the engine — treat them as regression gates,
   not independent efficacy proof.

## 6. Reviewer checklist (what to verify yourself)

- `pytest backend/tests -q` and the PostgreSQL CI job (`postgres:16-alpine` + `alembic upgrade
  head`) pass; `scripts/check_migrations.py` reports zero drift.
- `test_security.py`, `test_enterprise.py`, `test_evidence.py`, `test_governance.py`,
  `test_identity.py`, `test_mfa.py`, `test_concurrency.py` cover RBAC, tenancy, chain tampering,
  key rotation/revocation, cert forgery, approvals, session/MFA and concurrent chain appends.
- Export an evidence bundle for a TRUSTED execution and verify it offline with
  `aegistrace-verify bundle` using the public key from `/api/v1/keys/public`.
- Run `scripts/anchor_checkpoints.py capture` + `verify` and confirm monotonic sequences.
- Review `docs/security/threat-model.md`, `SECURITY.md`, `SECURITY_ROADMAP.md`,
  `docs/compliance/README.md` and `docs/security/V0.9-SECURITY-REVIEW.md` (if present in your
  tree) for the full gap list.
