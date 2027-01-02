# AegisTrace — Security Validation Summary (2027-01-02)

**Status: self-assessment passed for locally testable controls; independent validation PENDING.**

## Controls validated by executable tests

- Tenant isolation: every list/get/update filtered by `tenant_id`; cross-tenant tests pass.
- RBAC: role checks on all mutating admin/identity/evidence endpoints; viewer/agent denied tests pass.
- Authentication: scrypt passwords, per-account lockout, TOTP replay guard, recovery codes, session
  revocation, OIDC stub flow, WebAuthn software-authenticator flow, SAML signed-stub flow.
- SCIM: tenant-scoped, Enterprise-gated, last-active-admin lockout guard (new).
- Evidence integrity: Ed25519 canonical JSON, DSSE, in-toto certs, evidence bundle, checkpoints,
  hash chains, key rotation/revocation; tamper tests pass.
- Offline verification: `aegistrace-verify dsse|bundle` works without backend (`test_release_manifest.py`,
  `test_evidence.py`).
- AI summary: prompt-injected free text withheld; output labelled; stale flag set server-side and
  client-side; rate-limited; endpoint sanitised.
- SDK telemetry: failed calls recorded (hashed error) — no silent loss of failed path (new).
- Static: ruff (CI selection) clean; bandit `-ll` clean; secret scan clean (430 files).

## Residual risks / limitations

1. No independent penetration test or SOC 2/ISO certification (external; card 008).
2. Live provider, live IdP, and real hardware authenticator validation not performed.
3. Signature proves record integrity, not truthfulness of a compromised client host (documented).
4. `ExternalKeySigner` is an adapter boundary without bundled cloud KMS SDK; operator supplies `sign_fn`.
5. No OTel GenAI span ingestion; SDK wrappers required for provenance capture.
6. Passkey/SAML/SCIM configuration has no console UI.
7. AI summary is optional; disabled unless explicitly configured.
8. Rate limiting is in-process by default (DB-backed option exists for multi-instance).
9. Production deployment / multi-node capacity unvalidated.
