# Security Roadmap

Prioritised hardening work not yet implemented. Each item notes why it matters and what
"done" would look like. Nothing here is claimed as present.

## P1 — close material gaps

1. **External review of detection & benchmark fixtures.** Fixtures and rules share authors.
   Done = independent red-team review report + disagreement analysis in `docs/benchmarks/`.
2. **PostgreSQL integration tests + load test.** Current tests run on SQLite only. Done = CI
   service container running the suite + `FOR UPDATE` chain under concurrent writers +
   measured ingestion throughput on Postgres.
3. **Restore drill + backup automation.** v0.3 adds `scripts/backup_restore.py` and an
   automated SQLite restore drill test (backup → erase → verify chains → restore). Done for
   SQLite; PostgreSQL restore drill + timings still pending.
4. ~~**Shared rate limiting.**~~ **Done in v0.3** — `AEGISTRACE_RATE_LIMIT_BACKEND=db` uses
   shared fixed-window counters. TODO: an edge/gateway limiter for unauthenticated traffic and
   per-event replay nonces remain open.
5. **Provider live smoke tests.** Stub verification exists for all integrations; run against
   real OpenAI/Anthropic/Gemini/Bedrock credentials in a sandbox and record outputs. Done =
   recorded live-test run (never commit credentials).

## P2 — platform hardening

6. **Signing via KMS/HSM**, and Sigstore keyless signing (OIDC-backed ephemeral certs,
   transparency log) behind a pluggable signer interface. (DSSE envelopes landed in v0.3.)
7. **WORM / external anchoring.** Signed chain-head checkpoints landed in v0.6
   (`GET /api/v1/evidence/chain/checkpoint`, `scripts/anchor_checkpoints.py capture|verify`,
   in-toto + DSSE, monotonic-sequence verification). Still open: built-in shipping to
   WORM storage (S3 Object Lock) or a transparency log, and scheduled capture examples for
   non-cron schedulers.
8. ~~**SSO / OIDC + sessions**~~ **OIDC SSO + console users/sessions landed in v0.4**
   (auth code + PKCE, Enterprise `sso` entitlement, per-user audit identity for sessions).
   TOTP MFA, per-account lockout and shared login limiting landed in v0.5; TOTP replay
   prevention and admin reset-MFA in v0.6. Still open: SCIM lifecycle, SAML,
   WebAuthn/passkeys, refresh-token rotation, project-scoped RBAC.
9. ~~**Two-person approval for high-risk operations**~~ **Done in v0.3** (erasure, API-key
   revoke/rotate, signing-key rotate/revoke, policy updates, retention enforcement; payload
   hash-bound, single-use, audited; v0.4 binds requests to the requester's user id or API-key
   id, so session users cannot self-approve either).
10. **Host-level runtime agent** (eBPF/process integrity, measured boot/TEE attestation)
    to reduce reliance on self-reported SDK telemetry. This is the biggest security-model
    upgrade (see `THREAT_MODEL.md`).
11. **Per-event replay protection**: session-bound nonces / short-lived agent tokens so
    captured event batches cannot be replayed by a stolen long-lived key.
12. **Data-at-rest encryption of raw event payloads** for deployments that opt into content
    capture (application-level envelope encryption with KMS-managed keys).

## P3 — scale & compliance

13. **OpenTelemetry export** (traces/metrics) and structured JSON logging shipping.
14. **Retention/erasure extension to incident payloads and backups** (crypto-shredding).
15. **Mutation testing / coverage gates** and property-based tests for graph traversal and
    chain verification.
16. **Independent penetration test** before any external "audited" claim.
17. **Compliance report delivery + scheduled exports** (v0.3 added on-demand JSON/markdown
    compliance reports and CycloneDX 1.5 ML-BOM; scheduled delivery/attestation not done).
18. **SOC 2 / ISO 27001 readiness evidence collection** (policies, access reviews, change
    management records) — `docs/compliance/` is a starting gap map, not an audit.
19. **TypeScript SDK** for Node/edge agents.
20. **CycloneDX ML-BOM export** landed in v0.3 (`/api/v1/inventory/cyclonedx`); import and
    richer BOM relations remain.
21. **Graph store evaluation** (only if measured queries at scale exceed targets).
