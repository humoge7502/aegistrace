# AegisTrace — Known Limitations (2027-01-02)

This file consolidates, honestly, what AegisTrace does **not** do or has **not verified**.

## Cryptographic / evidence

- A signature proves what AegisTrace recorded; it does not prove a client host was uncompromised.
- Baseline digest pinning is trust-on-first-use unless provisioned via a governed change process.
- External anchoring (signed checkpoints) is operator-driven; a WORM bucket / transparency log is not bundled.
- `ExternalKeySigner` is an adapter boundary; no cloud KMS/HSM/Sigstore SDK is shipped — operators supply `sign_fn`/public key. No hardware-backed attestation claim is made.
- Revoked signing keys invalidate signatures; retired keys remain verifiable (by design).
- Key rotation does not re-sign historical certificates (verification resolves by `key_id`).

## Runtime / provenance

- Hidden tool calls from an uninstrumented client cannot be observed; expected-vs-observed only sees what the SDK reports.
- No OTel GenAI span ingestion endpoint (export only).
- Detections are indicators, not proof; synthetic AttackBench/DetectionBench numbers are not real-world accuracy.
- LLM (AI investigation summary) is optional and disabled unless configured; it is interpretation, labelled, and never part of the evidence record.

## Identity / enterprise

- OIDC, SAML 2.0, and WebAuthn are tested against local stubs/software authenticators only — live IdP/hardware validation pending.
- WebAuthn/SAML/SCIM have no console UI (API-only).
- Live provider smoke tests for OpenAI/Anthropic/Gemini/Bedrock/Azure/HF/LiteLLM/integrations are not run (no credentials); env-gated tests skip honestly.
- TOTP encryption dev fallback `totp.key` sits next to signing key if `AEGISTRACE_TOTP_ENCRYPTION_KEY` unset (production should set it or use KMS).
- SQLite is for local/dev; PostgreSQL 16 is validated in CI and PITR drill, but not capacity-tested at production scale.

## Deployment / process

- No independent penetration test, SOC 2, or ISO certification (external engagement required).
- No production deployment or customer validation.
- Docker Compose validated locally/CI; not hardened for multi-region or zero-downtime upgrades.
- Rate limiting in-memory by default (DB backend optional).
- Capacity claims unsupported; only local regression/probe benchmarks exist.
