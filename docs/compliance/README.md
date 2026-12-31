# Compliance & Governance Readiness

> **v0.3 note:** compliance reports (`GET /api/v1/reports/compliance`, JSON/markdown),
> CycloneDX 1.5 ML-BOM export and two-person approvals are implemented as *operational*
> controls. They are self-attested outputs from the tenant's own telemetry and do **not**
> constitute an audit, certification or legal compliance.
>
> **This is readiness material, not a compliance certification or legal advice.** No
> independent audit, certification, DPIA or legal review has been performed for AegisTrace.
> Do not market the product as "GDPR compliant", "SOC 2", "ISO 27001 certified" or similar
> without an actual independent assessment and your own legal review.

## Framework mapping (implemented capability → obligation → gap)

### GDPR (EU) readiness

| Obligation | AegisTrace capability | Status / gap |
|---|---|---|
| Art. 5(1)(c) data minimisation | hash-by-default capture; documents reduced to id+hash; args hashed | Implemented (`PRIVACY.md`) |
| Art. 5(1)(e) storage limitation | per-tenant `retention_days`; retention run prunes raw events from chain front with floor anchor | Implemented (`DATA_RETENTION.md`) |
| Art. 15/20 access & portability | execution passport + signed evidence bundle export | Implemented |
| Art. 17 erasure | `DELETE /executions/{id}` (admin, audited, erasure-log recorded) | Implemented; incident payloads & backups not auto-scrubbed (documented) |
| Art. 25 privacy by design | server-side sanitisation, content off by default | Implemented |
| Art. 30 records of processing | audit log (hash-chained), usage counters, compliance report | Partial — self-attested report exists; no formal ROPA template |
| Art. 32 security of processing | API-key hashing, RBAC, tenant isolation, TLS-ready, encryption-at-rest via your volumes, audit trail, key rotation, two-person approvals, shared rate limiting option | Partial — no pen-test, no app-level encryption, no SSO |
| Art. 33 breach notification | detections + chain verification + incident workflow assist detection | Process not defined by this repo |
| Art. 28 processor agreements | self-hosted; no sub-processors by default | Customer's deployment responsibility |
| International transfers | deployment-controlled; no third-party data flows | Customer's responsibility |
| DPIA support | threat model, data inventory, API access logging | No DPIA template produced |

### India DPDP Act, 2023 readiness

| Requirement theme | Capability | Gap |
|---|---|---|
| Purpose limitation / minimisation | default hashed collection, allow-lists of metadata keys | — |
| Notice/consent (controller duty) | not a data-fiduciary feature; AegisTrace is a processor-style tool | Customer policy responsibility |
| Data principal rights (access, correction, erasure) | passport/bundle export, audited erasure | Correction flow not automated |
| Retention / erasure on withdrawal | per-tenant retention, erasure endpoint + erasure log | — |
| Security safeguards | access control, audit, hash chains, signing, isolation | No certification; no India-region deployment packaging |
| Breach intimation | detection + incident handling support | No automated regulator notification |
| Consent managers / children's data | out of scope for the platform | Not applicable |

### SOC 2 readiness (TSC: Security; partial Availability)

| Control area | Current state |
|---|---|
| Logical access (CC6.1–6.3) | API keys hashed, roles, expiry/rotation/revocation, tenant scoping. Gap: no MFA/SSO, no per-user accounts, no formal access-review cadence |
| Change management (CC8.1) | Git + CI gates (tests, benchmarks, migration drift, bandit, secret scan); product-side two-person approvals for high-risk admin actions; no branch protection/approvals enforced in repo config |
| Risk assessment (CC3) | Threat model + audit findings docs; no annual risk assessment process |
| Monitoring (CC7) | `/metrics`, `/healthz`, `/readyz`; no alerting stack shipped; no incident log process |
| Encryption (CC6.7) | TLS-ready, hashing, Ed25519 signatures; at-rest encryption is infrastructure responsibility |
| Availability (A1) | Single-node architecture; backup/restore documented but restore drill pending; no SLA |
| Vendor management (CC9) | No sub-processors; providers are customer-selected |
| Evidence for audit period | Logs/audit are hash-chained but no evidence-collection automation |

### ISO 27001 alignment (Annex A themes)

- A.5 policies: SECURITY.md, CONTRIBUTING.md, SECURITY_ROADMAP.md exist; formal ISMS policy set does not.
- A.8 asset management: data inventory in `ARCHITECTURE.md` / `PRIVACY.md`; no formal asset register.
- A.9 access control: implemented RBAC + key lifecycle; gaps as above.
- A.10 cryptography: Ed25519, key registry, rotation/revocation, hash chains; no HSM/KMS.
- A.12 operations security: CI gates, migration gate, retention; no change-advisory process.
- A.13 communications: CORS allow-list, TLS-ready, security headers.
- A.14 acquisition/development: tests, benchmarks, supply-chain SBOM; dependency audit informational only.
- A.16 incident management: `INCIDENT_RESPONSE.md`.
- A.17 continuity: `DISASTER_RECOVERY.md` (drill pending).
- A.18 compliance: this document (gap map only).

### AI governance (EU AI Act hooks, NIST AI RMF-style controls)

- Record-keeping / logging (AI Act Art. 12-style): execution provenance, prompt hashes,
  step sequence, retention, evidence bundles.
- Human oversight support: investigations, reports, quarantine + approval-style trust
  actions (deterministic, auditable).
- Technical documentation: architecture, provenance spec, threat model, benchmark methodology.
- Transparency: detections expose confidence/basis; reports state limitations.
- Risk management: baseline contracts + deviations + propagation.
- Gaps: no conformity assessment, no FRIA template, no model-card registry, no EU-region
  deployment packaging.

## What must happen before any compliance claim

1. Independent penetration test and remediation.
2. Independent security/process audit against the target framework (SOC 2 Type I/II,
   ISO 27001 certification) by an accredited auditor.
3. Legal review of privacy docs + DPA/ROPA/DPIA templates for your jurisdiction.
4. Operational evidence: access reviews, change approvals, incident log, restore drill,
   monitoring/alerting.
5. A real production deployment with customer data under a signed agreement.

Until then, the accurate statement is: **"designed with GDPR/DPDP/SOC 2/ISO controls in
mind; readiness mapping available; not certified or independently audited."**
