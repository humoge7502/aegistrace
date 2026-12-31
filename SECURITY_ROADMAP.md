# Security Roadmap

Prioritised hardening work not yet implemented. Each item notes why it matters and what
"done" would look like. Nothing here is claimed as present.

## P1 — close material gaps

1. **External review of detection & benchmark fixtures.** Fixtures and rules share authors.
   Done = independent red-team review report + disagreement analysis in `docs/benchmarks/`.
2. **PostgreSQL integration tests + load test.** Current tests run on SQLite only. Done = CI
   service container running the suite + `FOR UPDATE` chain under concurrent writers +
   measured ingestion throughput on Postgres.
3. **Restore drill + backup automation.** `DISASTER_RECOVERY.md` describes the procedure;
   run it against a realistic dataset and record timings. Done = documented drill with RTO/RPO.
4. **Shared rate limiting & idempotency at the edge.** Replace the in-process token bucket
   with Redis/Postgres-backed limiter or enforce at the gateway for multi-instance installs.
5. **Provider live smoke tests.** Stub verification exists for all integrations; run against
   real OpenAI/Anthropic/Gemini/Bedrock credentials in a sandbox and record outputs. Done =
   recorded live-test run (never commit credentials).

## P2 — platform hardening

6. **Signing via KMS/HSM**, and Sigstore keyless signing (OIDC-backed ephemeral certs,
   transparency log) behind a pluggable signer interface.
7. **WORM / external anchoring.** Export periodic chain heads to append-only storage (S3
   Object Lock, or a transparency log) so tampering with DB + tenant row is detectable.
8. **SSO / OIDC + SCIM, user-level RBAC.** API keys remain for agents; humans use SSO with
   sessions; per-user audit identity. "Enterprise" feature flag already reserved.
9. **Two-person approval for high-risk operations** (key revocation, policy weakening,
   erasure) with approval records.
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
17. **SOC 2 / ISO 27001 readiness evidence collection** (policies, access reviews, change
    management records) — `docs/compliance/` is a starting gap map, not an audit.
18. **TypeScript SDK** for Node/edge agents.
19. **CycloneDX ML-BOM import/export** and DSSE envelope support for certificates.
20. **Graph store evaluation** (only if measured queries at scale exceed targets).
