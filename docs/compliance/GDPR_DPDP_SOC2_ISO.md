# Compliance Control Mapping — GDPR, India DPDP Act, SOC 2, ISO 27001

> **Readiness, not certification — independent assessment required.**
> This document maps shipped AegisTrace v0.9.2 capabilities to common control themes. It is
> **not** a compliance certification, audit opinion, DPIA or legal advice. No independent
> penetration test, SOC 2 Type I/II engagement, ISO 27001 audit or legal review has been
> performed. Do not market AegisTrace as "GDPR compliant", "DPDP compliant", "SOC 2 certified"
> or "ISO 27001 certified" without an accredited independent assessment and your own legal
> review. The accurate statement is: **"designed with GDPR/DPDP/SOC 2/ISO controls in mind;
> readiness mapping available; not certified or independently audited."**

## 1. Data protection design (summary)

AegisTrace is self-hosted and data-minimising by default:

- **Hash by default**: the SDK sends SHA-256 digests of prompts, outputs, documents, tool args
  and exception messages; raw content leaves the process only with explicit double opt-in
  (`capture_content=True` in the SDK **and** `AEGISTRACE_ALLOW_CONTENT=true` or per-tenant
  `allow_content`).
- **Server-side defence in depth**: `sanitize_payload` in `backend/app/collect/ingest.py`
  hashes `CONTENT_KEYS` values unless content is allowed and replaces secret-pattern strings
  with `[REDACTED]`.
- **Storage**: raw events (hash-chained), executions/steps/edges, outputs (digests),
  components, baselines, integrity events, trust decisions, detections, incidents,
  certificates, investigations/notes, audit rows, usage counters, ingest jobs, erasure log,
  signing-key registry, console users/sessions (scrypt/ SHA-256 hashes only, TOTP secret and
  hashed recovery codes), OIDC state rows, approvals.
- **Deployment boundary**: no third-party sub-processors by default (optional AI summary and
  OIDC call only operator-configured endpoints; both disabled unless configured). Cross-border
  transfer is controlled by where the customer deploys the database. Encryption in transit
  (TLS at the operator's ingress) and at rest (encrypted volumes/TDE) are operator controls —
  the application does not encrypt database files itself.

## 2. GDPR (EU) mapping

| GDPR obligation | Implemented capability (v0.9.2) | Evidence in code | Gaps / operator action |
|---|---|---|---|
| Art. 5(1)(b) purpose limitation | Telemetry limited to provenance identity/digests; content hashed by default | `sdk/aegistrace/redaction.py`, `collect/ingest.py:sanitize_payload` | Controller defines purpose and lawful basis |
| Art. 5(1)(c) data minimisation | Hash-by-default SDK + server; documents reduced to `(id, sha256)` | `PRIVACY.md`, `test_audit_fixes.py` | Do not place raw PII in metadata; prefer pseudonymous `user_ref` |
| Art. 5(1)(e) storage limitation | Per-tenant `retention_days` (plan-capped: 365/730/3650), `POST /api/v1/admin/retention/run` with `dry_run`; raw-event prefix pruning advances `event_chain_floor_{seq,hash}`; deletes sessions expired >30 days and expired OIDC state | `maintenance/retention.py`, `test_evidence.py` | Derived evidence rows are intentionally **not** deleted by retention (integrity over storage) — document retention schedule |
| Art. 15/20 access & portability | `GET /api/v1/executions/{id}`, `.../passport`, `.../evidence` (signed self-contained bundle), `GET /api/v1/usage/export` (CSV), compliance report (JSON/markdown) | `api/v1.py`, `evidence/bundle.py`, `reports/service.py` | Provide a DSAR procedure around these endpoints |
| Art. 17 erasure | `DELETE /api/v1/executions/{id}?reason=` (admin, approval-guarded `execution.erase` when enabled): deletes raw events, outputs, edges, integrity events, detections, trust decisions, certificates, quarantine actions, execution; writes `erasure_log` (erased event seqs, counts, actor, reason) and `execution.erased` audit row; chain verification accepts gaps only for recorded seqs | `maintenance/retention.py:erase_execution`, `evidence/chain.py`, `test_evidence.py` | **Not auto-erased:** incident `evidence` JSON written earlier, audit rows (legal record), usage counters, backups. Scrubbing incident payloads is manual; document backup expiry. |
| Art. 25 privacy by design | Content off by default; server re-sanitisation; bounded batch/fields | `collect/schemas.py`, `ingest.py` | — |
| Art. 30 records of processing | Hash-chained audit log (`audit_log`) with actor/action/object/detail; usage counters; self-attested compliance report (`GET /api/v1/reports/compliance`, includes disclaimer) | `evidence/chain.py:append_audit`, `reports/service.py` | No formal ROPA template; self-attested only |
| Art. 32 security of processing | API keys SHA-256 at rest; console users scrypt + sessions SHA-256 + TOTP MFA + lockout; RBAC (4 roles); tenant isolation (404 cross-tenant); signing-key registry rotate/revoke; two-person approvals (8 kinds); rate limiting (memory or DB fixed-window); security headers; audit chain; TLS-ready | `core/security.py`, `identity/service.py`, `governance/approvals.py`, `evidence/keys.py` | At-rest encryption is infra; TOTP secret storage is plaintext unless the TOTP-encryption change lands in your tree (see `SECURITY.md`/`docs/security/`); no pen-test |
| Art. 33 breach notification | Detections, incidents, chain verification and investigations assist detection and scoping | `detect/`, `trust/engine.py`, `impact/service.py` | No automated regulator notification; process is the controller's |
| Art. 28 processor agreements | Self-hosted; no default sub-processors | — | Customer deployment/DPA responsibility |
| International transfers | Deployment-controlled; no default third-party data flow | `PRIVACY.md` | Optional AI summary sends trimmed report to an operator-configured provider — document if enabled |
| DPIA support | Threat model, data inventory, architecture, privacy doc | `docs/security/threat-model.md`, `PRIVACY.md` | No DPIA template produced |

## 3. India DPDP Act, 2023 mapping

AegisTrace is a processor-style tool used by a Data Fiduciary; consent, notice and purpose are
the fiduciary's duties. Mapping is to technical safeguards and data-principal rights support:

| DPDP requirement theme | Implemented capability | Gaps / operator action |
|---|---|---|
| Purpose limitation & minimisation | Hash-by-default capture; metadata allow-listing; content hashed server-side unless opted in | Fiduciary documents purpose/notice |
| Data principal rights — access & portability | Execution passport, signed evidence bundle, usage CSV, compliance report | Provide request-handling procedure |
| Right to erasure (§12(3)) | `DELETE /api/v1/executions/{id}` with audited `erasure_log`; chain gaps authorised only via log | Incident evidence JSON, audit rows, backups not auto-scrubbed (document) |
| Correction / completion | Not automated | Manual process via admin; no correction endpoint |
| Retention on withdrawal | Per-tenant `retention_days`; retention run with dry-run + floor anchor | Derived records retained for evidence integrity; define policy |
| Security safeguards | Access control (RBAC, MFA, lockout), audit trail, hash chains, Ed25519 signatures, tenant isolation, approvals, encryption-in-transit-ready | Operator enables TLS + encrypted volumes; no TOTP-at-rest encryption unless added; no certification; no India-region packaging |
| Breach intimation | Detection + incident workflow + chain verification aid investigation | No automated notification to Data Protection Board or principals |
| Consent managers / children's data | Out of scope for the platform | Not applicable to the tool itself |

## 4. SOC 2 readiness (Trust Services Criteria — Security; partial Availability)

| Control area | Current state (v0.9.2) | Remaining evidence needed |
|---|---|---|
| CC6.1–6.3 Logical access | Per-tenant API keys (SHA-256, expiry, rotate/revoke, last-admin guard); console users with scrypt; server-side sessions (12h TTL, revoke); TOTP MFA with replay guard and hashed recovery codes; OIDC SSO (Enterprise, stub-verified); RBAC 4 roles resolved per request; tenant scoping with 404 cross-tenant; per-account lockout; login + API rate limits (DB backend for multi-instance) | Access-review cadence, documented onboarding/offboarding, real IdP test, per-project RBAC |
| CC6.6–6.8 Boundary & encryption | CORS allow-list; security headers (CSP, Permissions-Policy, HSTS on HTTPS); hash-by-default privacy; Ed25519 signatures + DSSE; signing keys 0600 on disk; no app-level at-rest encryption | TLS termination + encrypted volumes/TDE under customer control; KMS/HSM roadmap |
| CC7.1–7.3 Monitoring & detection | `/healthz`, `/readyz` (DB + signing key), `/metrics` (admin-gated Prometheus text: HTTP counters, bounded p50/p95 gauges, queue depth, pending approvals, domain counters); 14 detection rules v1.1.0; structured logs + request-id/traceparent; incidents + investigations | Alerting stack is customer-deployed; OpenTelemetry export roadmap; TOTP-secret-at-rest depends on concurrent change |
| CC8.1 Change management | Git + 7-job CI (ruff, bandit, secret scan, pytest on SQLite + PostgreSQL 16, migration gate zero-drift, AttackBench, DetectionBench, perf, SBOM, frontend lint/build, Playwright E2E, Trivy HIGH/CRITICAL); two-person approvals for 8 high-risk product actions | Branch-protection/PR-review settings, release signing cadence, formal change log |
| CC9 Vendor/risk | No default sub-processors; SBOM (`docs/sbom/aegistrace.cdx.json`, CycloneDX 1.5); pip-audit informational; threat model + security review docs | Annual risk assessment, vendor register |
| A1 Availability | Single-node by design; PostgreSQL 16 with advisory-lock chain serialization + pool/statement-timeout config; logical restore drill (`scripts/pg_restore_drill.py`, `scripts/backup_restore.py`) | PITR/WAL drilling, HA/SLA, automated backups |

## 5. ISO 27001 (Annex A themes) alignment

| Theme | Existing material |
|---|---|
| A.5 Policies | `SECURITY.md`, `SECURITY_ROADMAP.md`, `CONTRIBUTING.md`, `THREAT_MODEL.md`, `INCIDENT_RESPONSE.md`; no formal ISMS policy set |
| A.8 Asset management | Data inventory in `PRIVACY.md`, `DATA_RETENTION.md`, `ARCHITECTURE.md`; no formal asset register |
| A.9 Access control | RBAC, API-key lifecycle, console users/sessions, TOTP MFA, lockout, OIDC SSO, two-person approvals, audit log |
| A.10 Cryptography | Ed25519, in-toto + DSSE, hash chains, key registry rotate/retire/revoke, checkpoints; no HSM/KMS |
| A.12 Operations security | CI gates, migration gate, retention/erasure, Docker hardening (non-root, npm removed, `.dockerignore`, `/metrics` admin-gated) |
| A.13 Communications | CORS allow-list, TLS-ready, security headers, trace context |
| A.14 Development & supply chain | Tests (162 SQLite; PG suite), benchmarks, SBOM, secret scan, gitleaks/semgrep/pip-audit/Trivy evidence in `docs/reports/V0.9-REPORT.md` |
| A.16 Incident management | `INCIDENT_RESPONSE.md`, incident/quarantine workflow, investigations |
| A.17 Continuity | `DISASTER_RECOVERY.md`, PG restore drill manifest (`docs/reports/pg-drill/`), checkpoint anchoring CLI |
| A.18 Compliance | This readiness mapping (gap map only) |

## 6. Independent-assurance checklist (required before any compliance claim)

1. Independent penetration test and remediation of findings.
2. Independent audit against the target framework (SOC 2 Type I/II, ISO 27001) by an accredited
   auditor, including operational evidence over an audit period.
3. Legal review of privacy documentation and DPA/ROPA/DPIA templates for target jurisdictions
   (EU/India).
4. Operational evidence: access reviews, change approvals, incident log, restore/PITR drill,
   monitoring/alerting runbooks in use.
5. A real production deployment under a signed agreement; no compliance claim before then.
