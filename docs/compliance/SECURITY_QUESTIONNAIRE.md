# Enterprise Security Questionnaire — Response Pack

Honest answers for due-diligence questionnaires. Copy into the customer's template; keep the
"Evidence" references so reviewers can verify. Status legend: **Implemented** (code + test),
**Partial**, **Not implemented**, **Customer/Infra responsibility**.

## A. Product & architecture

| Question | Answer | Status / Evidence |
|---|---|---|
| What does the product do? | Verifies AI execution against expected contracts, runs runtime detections, propagates compromise to affected outputs/certificates, emits verifiable evidence. | `ARCHITECTURE.md` |
| Deployment model? | Self-hosted (Docker compose or manual); no SaaS offered. | `DEPLOYMENT.md` |
| Languages/stack? | Python 3.11+ (FastAPI, SQLAlchemy 2), Next.js 16 console, PostgreSQL/SQLite. | repo |
| Multi-tenant? | Yes — tenant id on every row, enforced in query layer, unique per tenant. | `test_security.py`, `test_enterprise.py` |
| Data residency options? | Deployment-controlled; no third-party data transfer by design. | `PRIVACY.md` |

## B. Access control

| Question | Answer | Status / Evidence |
|---|---|---|
| Authentication mechanism? | Per-tenant API keys (`at_...`, SHA-256 hashed at rest), optional expiry. | Implemented — `core/security.py`, `test_enterprise.py` |
| SSO/MFA? | Not implemented (Enterprise flag placeholder). | **Not implemented** — `SECURITY_ROADMAP.md` |
| Role model? | admin / operator / agent (ingest-only) / viewer, enforced server-side per endpoint. | Implemented — `API_REFERENCE.md`, `test_security.py` |
| Key rotation/revocation? | Admin endpoints; rotation links old→new and revokes old; last active admin key protected. | Implemented — `api/admin.py` |
| Cross-tenant isolation tested? | Yes, including all v0.2 endpoints. | `test_security.py`, `test_enterprise.py`, `test_impact.py` |
| Secrets management? | Env vars/secret manager; signing keys on disk outside VCS; CI secret scan. | Implemented — `SECURITY.md`, `scripts/secret_scan.py` |

## C. Cryptography

| Question | Answer | Status / Evidence |
|---|---|---|
| Algorithms? | Ed25519 signatures; SHA-256 digests and hash chains; canonical JSON (sorted keys, compact). | Implemented — `core/crypto.py`, `evidence/chain.py` |
| What is signed? | Per-execution in-toto Statement v1 certificates and evidence-bundle attestations. | Implemented — `certs/service.py`, `evidence/bundle.py` |
| Key storage? | PEM file on host (0600 best-effort), public keys in registry; never in DB/private responses. | Implemented; HSM/KMS **not implemented** |
| Key rotation/revocation? | Rotate (retire) + revoke; revoked keys invalidate their certificates. | Implemented — `test_evidence.py` |
| Independent verification? | Offline CLI `aegistrace-verify` for certificates and bundles; public keys at `/api/v1/keys/public`. | Implemented — `sdk/aegistrace/verify.py` |
| Tamper-evident logs? | Per-tenant hash chains for raw events and audit rows; verification endpoints. | Implemented — `test_evidence.py`; limitation: attacker with DB + tenant-row write bypasses |
| Timestamp integrity? | Timestamps are part of hashed event fields; client timestamps validated (future skew rejected). External TSA anchoring **not implemented**. | Partial |

## D. Application security

| Question | Answer | Status / Evidence |
|---|---|---|
| Penetration test? | None performed. | **Not implemented** |
| SAST / lint / secrets in CI? | ruff, bandit (medium+), secret scan, pytest suite, benchmark gates, migration drift gate. | `.github/workflows/ci.yml` |
| Dependency scanning? | SBOM (CycloneDX 1.5) generated; `pip-audit` runs informationally in CI. | `docs/sbom/`, CI |
| Input validation? | Pydantic v2 schemas, bounded fields/batches, clamped limits, parameterised ORM queries. | `collect/schemas.py`, tests |
| Injection risks? | No raw SQL string interpolation; ORM + bound params. | code review |
| XSS/CSRF? | Console uses React escaping, API key in httpOnly cookie (SameSite=Lax), JSON APIs; no HTML rendering of untrusted data. | frontend review; no automated DAST |
| SSRF? | Backend makes no outbound requests; the console proxy allow-lists first path segment and rejects dot segments. | `frontend/app/api/backend/[...path]/route.ts` |
| Rate limiting? | Per-key in-process token bucket; **not distributed**. | `core/security.py` |
| Audit logging? | All mutations audited, hash-chained; admin-read endpoint + verify endpoint. | `api/common.py`, `test_evidence.py` |
| Vulnerability disclosure? | Private advisory process documented. | `SECURITY.md` |

## E. Data protection & privacy

| Question | Answer | Status / Evidence |
|---|---|---|
| Is prompt/output content stored? | Not by default — hashed only. Raw content requires explicit double opt-in. | `PRIVACY.md`, `test_audit_fixes.py` |
| PII handling? | Data minimisation; docs advise pseudonymous user refs; no PII classification engine. | `PRIVACY.md` |
| Retention configurable? | Per-tenant days within plan limit; enforcement endpoint/job. | `test_evidence.py` |
| Deletion/erasure? | Admin endpoint, irreversible for execution data, audited with erasure-log; incident payloads not auto-scrubbed. | `DATA_RETENTION.md` |
| Encryption in transit / at rest? | TLS-ready (customer terminates); at-rest encryption is infrastructure. App-level encryption **not implemented**. | `PRIVACY.md` |
| Sub-processors? | None by default (self-hosted). | — |
| GDPR/DPDP/SOC2/ISO certified? | **No.** Readiness mapping exists; no audit or certification. | `docs/compliance/README.md` |

## F. Reliability & availability

| Question | Answer | Status / Evidence |
|---|---|---|
| HA / failover? | Not built in; scale via PostgreSQL + multiple API nodes + external workers. | `DEPLOYMENT.md` |
| Backup/restore? | Procedures documented; restore drill pending. | `DISASTER_RECOVERY.md` |
| Monitoring? | `/healthz`, `/readyz`, `/metrics` (Prometheus text); no alerting stack shipped. | `OPERATIONS.md` |
| Load test on PostgreSQL? | Not performed (perf numbers are SQLite single-node). | `BENCHMARK_METHODOLOGY.md` |
| SLO/SLA? | None offered. | — |

## G. AI-specific controls

| Question | Answer | Status / Evidence |
|---|---|---|
| Can it detect prompt injection? | Only indicators observable in supplied telemetry (metadata patterns, prompt-provenance anomalies) — heuristic, labelled inferred; cannot read hashed content. | `detect/rules.py` AT-D001 |
| Can it detect malicious MCP/tool usage? | Digest pinning, attestation presence, risky-name/flag heuristics, compromised-component detection, destination allow-list. Heuristic where marked. | AT-D002/D003/D007/D008/D009 |
| AI-assisted investigation? | Deterministic report generation from stored evidence; no LLM calls. | `investigations/service.py` |
| Does it claim perfect detection? | No. Benchmarks are fixture-bound; independent review pending. | `BENCHMARK_METHODOLOGY.md` |

## H. Supply chain

| Question | Answer | Status / Evidence |
|---|---|---|
| SBOM available? | CycloneDX 1.5 runtime closure. | `docs/sbom/aegistrace.cdx.json` |
| Build reproducibility? | Pinned `package-lock.json`, pip ranges; no reproducible-build attestations. | CI |
| Signed releases? | Not implemented. | `SECURITY_ROADMAP.md` |
| Open-source license? | MIT. | `LICENSE` |

## Summary for reviewers

Strong today: provenance model, expected-vs-observed verification, evidence cryptography
(signatures, chains, offline verification), tenant isolation, audit trail, privacy defaults,
automated tests/benchmarks.

Not done today: independent audit/pen-test, SSO/MFA, HSM/KMS, host-level attestation,
distributed rate limiting, PostgreSQL load testing, formal compliance certifications,
restore drill, live-provider verification for integrations. Do not represent otherwise.
