# AegisTrace Enterprise Guide

How to evaluate, deploy and operate AegisTrace in an enterprise environment, with an
honest list of what is ready and what still needs your verification.

## 1. Architecture at a glance

See `ARCHITECTURE.md`. Deployment options:

- **Single node**: API + console + SQLite (evaluation / small workloads).
- **Standard**: PostgreSQL + one or more API instances (async ingestion, external workers) +
  Next.js console behind your ingress with TLS.
- **Not offered**: hosted SaaS, HA multi-region, managed service (no such deployment exists).

## 2. Editions & licensing

License: MIT (see `LICENSE`). Edition boundaries (`COMMERCIAL_EDITION.md`) are implemented
as plan limits in `backend/app/core/entitlements.py`: retention max days and API-key count,
plus feature flags (compliance reports, SSO, private deployment). The Community plan keeps
all core capabilities (provenance, verification, detections, certificates, evidence export,
key rotation) — no feature is artificially removed.

## 3. Identity & access

- API keys per tenant (SHA-256 hashed, prefix shown). Roles: admin, operator, agent
  (ingest-only), viewer. Keys support expiry, rotation (old revoked, link recorded) and
  revocation; the last active admin key cannot be revoked.
- **SSO is implemented (Enterprise plan)** — OIDC (authorization-code + PKCE), SAML 2.0 SP
  (signed Response verification via `signxml`) and SCIM 2.0 provisioning (`/scim/v2/Users` +
  `/Groups`). TOTP MFA, WebAuthn/passkeys and SAML/SCIM/MFA are implemented in v0.11.0;
  they have been tested against local stub IdPs / a software authenticator only, not live
  providers. Console users (email + password, or passkey sign-in) are available on all plans.
  Passkey enrolment and SAML/SCIM status are API-only for now (no console UI yet).

## 4. Data protection

- Hash-by-default capture; server-side re-sanitisation; per-tenant content opt-in; per-tenant
  retention; audited erasure workflow; hash-chained audit trail.
- No third-party sub-processors: self-hosted, no outbound calls (except SMTP/etc. you add).
- Encryption at rest: use encrypted volumes (application-level payload encryption not built).
- Details: `PRIVACY.md`, `DATA_RETENTION.md`.

## 5. Security review artifacts available today

| Requested artifact | Status |
|---|---|
| Architecture & data-flow description | `ARCHITECTURE.md` |
| Threat model | `THREAT_MODEL.md`, `docs/security/threat-model.md` |
| Security controls overview | `SECURITY.md` |
| Vulnerability management process | `SECURITY.md` (disclosure), `SECURITY_ROADMAP.md`; no formal CVE SLA program yet |
| Penetration test report | **None** (not performed) |
| SOC 2 / ISO 27001 certificate | **None** (readiness map only: `docs/compliance/`) |
| SBOM | `docs/sbom/aegistrace.cdx.json` (CycloneDX 1.5, runtime closure) |
| DPA / sub-processor list | Not drafted (no hosted service to process data) |
| Security questionnaire responses | `docs/compliance/SECURITY_QUESTIONNAIRE.md` (honest answers incl. gaps) |
| Compliance report (self-attested) | `GET /api/v1/reports/compliance` (JSON/markdown; Professional/Enterprise plan) |
| AI component inventory / ML-BOM | `GET /api/v1/inventory`, `/api/v1/inventory/cyclonedx` (CycloneDX 1.5) |
| Two-person approvals for high-risk actions | `require_approvals` setting + `/api/v1/approvals` (202 → second admin decides → single-use) |
| Console users & sessions | `POST /api/v1/users`, email+password login, revocable expiring sessions, admin password reset |
| TOTP MFA + lockout | `/api/v1/auth/me/mfa/*`, recovery codes, single-use TOTP steps, per-account lockout (8 failures → 15 min), login TOTP prompt in the console, admin reset-MFA (approval-guarded) |
| Chain checkpoints | `GET /api/v1/evidence/chain/checkpoint` + `scripts/anchor_checkpoints.py` capture/verify — periodic signed anchors for external (WORM) storage |
| OIDC SSO (Enterprise) | `AEGISTRACE_OIDC_*` config; authorization-code + PKCE; JIT provisioning, domain allow-list; `sso` entitlement enforced |

## 6. Pilot deployment checklist

1. **Scope**: pick 1 agent workflow + 1 baseline owner + 1 security reviewer.
2. **Deploy**: Docker compose (Postgres) or manual install (`DEPLOYMENT.md`); run
   `python scripts/check_migrations.py`; confirm `/readyz`.
3. **Identity**: rotate bootstrap key; create `agent` keys for collectors, `operator` for
   responders, `viewer` for auditors; keep admin keys in your secret manager.
4. **Instrument**: add `aegistrace.init(...)` + `@trace` + integrations to the pilot
   workflow (`SDK_GUIDE.md`, `examples/`). Decide content policy (default hashed).
5. **Register baselines**: export the expected contract from your CI (steps, digests, prompt
   hashes, allowed destinations). Make baseline approvals part of change management.
6. **Verify**: run a normal execution → TRUSTED + certificate; export a bundle → verify
   offline with `aegistrace-verify`; confirm a deliberately deviating test execution is
   flagged (simulation, not a real attack).
7. **Respond**: rehearse the compromised-component runbook (`INCIDENT_RESPONSE.md`).
8. **Measure**: `/api/v1/usage`, detections precision (false positives), time-to-triage of
   an injected deviation. Write down results — no metric should be reported without its
   methodology.

## 7. Operations & support

- Monitoring endpoints: `/healthz`, `/readyz`, `/metrics` (admin key).
- Key rotation and retention runbooks: `OPERATIONS.md`.
- Backups/restore: `DISASTER_RECOVERY.md` (drill pending).
- Support model: community/OSS; no paid support agreement exists today.

## 8. Known enterprise gaps (plan around them)

- SSO (OIDC + SAML 2.0 SP + SCIM 2.0), TOTP MFA, and WebAuthn/passkeys exist (v0.11.0) and
  are tested against local stubs / a software authenticator, not live IdPs or hardware
  authenticators; passkey/SAML/SCIM configuration has no console UI yet. Console users exist,
  so approvals from session users bind to the user id; API-key admins still exist as a
  break-glass path. Roles are tenant-wide (no project-level scopes).
- No HA topology or load-tested PostgreSQL numbers in this repo.
- No independent audit/pen-test/SOC 2.
- Host-level attestation (TEE) and Sigstore keyless signing are roadmap items.
- Live provider integrations untested; Docker compose stack not run in this environment.
- Distributed rate limiting missing; in-process only.
