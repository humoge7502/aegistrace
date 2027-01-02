# AegisTrace Roadmap

> **Current version: v0.11.0.** This roadmap is a statement of intent and known limits, not a
> commitment or a claim that unlisted work exists. Status is marked honestly: items under
> *Near-term* and *Medium-term* are **planned / not implemented** unless explicitly noted.

## Shipped in v0.11.0 (2027-01-02) + audit cycle

- **WebAuthn / passkeys** ✅ — registration/login options+verify, passkey list/delete, server-side single-use challenges, RP ID/origin verification, sign-counter replay guard. Stub/software-authenticator tested; **no console UI** yet; live hardware authenticators unverified.
- **SAML 2.0 + SCIM 2.0** ✅ — SAML SP metadata, AuthnRequest redirect, ACS with `signxml` X.509 signature verification + replay-guard + Enterprise gating; SCIM `/Users` + `/Groups` with tenant scoping and last-active-admin guard. Stub-tested; live IdP unverified.
- **Pluggable signer boundary** ✅ — `Signer` protocol, local / PEM-injected modes, `ExternalKeySigner` adapter boundary for KMS/HSM/Sigstore (no cloud KMS SDK bundled).
- **Audit-cycle fixes** ✅ — SDK failure telemetry (failed model/tool calls recorded), retention prune of WebAuthn/SAML rows, cross-language golden canonical vectors, env-gated live provider tests (skip without creds), SDK version sync 0.11.0.
- **Audit reports** — `docs/audit/*` (baseline, gap analyses, remediation, red-team self-assessment, performance, production readiness, known limitations).

## Near-term — next (planned, not implemented)

- **Console UI for WebAuthn/SAML/SCIM** — passkey enrolment/sign-in and SSO/SCIM status in the console.
- **OTel GenAI span ingestion** — optional OTLP trace receiver mapped to provenance events (today export-only).
- **Pluggable signer cloud adapters** — shipped adapters for AWS KMS / GCP KMS / PKCS#11 HSM / Sigstore keyless over the existing `ExternalKeySigner` boundary.
- **Capacity-grade PostgreSQL benchmark** — bare-metal/co-located Linux, multi-worker uvicorn, realistic event mix, published p50/p95/p99 separating load probe from capacity claim.

Implemented, tested in this repository, and honest about what "tested" means:

| Area | What exists today |
|---|---|
| **Python SDK** (`sdk/aegistrace`) | `init` (HTTP collector or embedded sink), `@trace` (sync + async), `step` spans, `child_run` parent/trace linkage, `pin_prompt`, `record_output`, `record_documents`, `declare_dependency`, hash-by-default redaction (SHA-256), schema-v2 event envelope, sampling, bounded retry/backoff, atomic spool, event-id dedupe |
| **Provider/framework integrations** (`sdk/aegistrace/integrations/`) | OpenAI, Anthropic (sync + async), Gemini (`google.generativeai` + `google.genai` client), Azure OpenAI, AWS Bedrock, Hugging Face, LiteLLM, LangChain callback handler, LlamaIndex handler, MCP session + server/tool attestation, RAG retrieval, `@tool` decorator. **Stub-verified in tests; live provider paths are unverified without credentials.** |
| **TypeScript / Node SDK** (`sdk-ts/`) | Zero-dependency ESM SDK: `withRun`, `step`, `childRun`, schema-v2 events, digest parity with Python (canonical JSON / SHA-256), batched collector with retries/spool/bounded buffer, TypeScript declarations, examples (examples are patterns, not live-tested) |
| **Ingestion & trust engine** (`backend/app`) | Expected-vs-observed baseline comparison (sequence, allow-lists, component digests, prompt hashes), causal provenance graph with forward/reverse traversal, versioned detection rules (14 rules incl. AT-D013 self-referential rerun, AT-D014 remote MCP transport), compromise propagation / blast-radius impact analysis, two-person approvals for high-risk actions |
| **Evidence & verifiability** | Per-tenant hash chains for raw events and audit log, Ed25519-signed in-toto certificates (DSSE), signed evidence bundles, exportable public-key offline verifier (`aegistrace-verify` CLI + SDK `verify.py`), signed chain-head checkpoints + `scripts/anchor_checkpoints.py capture|verify`, key rotation/revocation |
| **Identity & access** | Console users + sessions (hashed passwords, per-account lockout, login rate limiting), OIDC SSO (auth code + PKCE), RFC 6238 TOTP MFA with replay prevention, admin approval-guarded reset, and **AES-256-GCM at-rest encryption of TOTP secrets** (`enc:v1:`, legacy plaintext migrated on activate; `AEGISTRACE_TOTP_ENCRYPTION_KEY` or dev fallback key file). |
| **Storage & deployment** | SQLite (default, WAL) and PostgreSQL 16 (`psycopg` v3, advisory-lock serialised chain appends, `alembic upgrade head` validated from base). Docker Compose stack (`postgres`, `backend`, `worker`, `frontend`) with healthchecks. Async ingestion queue/worker. **PG benchmarks are correctness/load probes**: round-trip-bound ~88 ev/s (v0.8), async 8-worker Compose probe ~325 ev/s (v0.9.1), co-located Docker-network probe 83–86 ev/s for default vs tuned pool (v0.10; pool tuning within noise, single uvicorn worker, same Docker Desktop VM) — **not a tuned capacity benchmark.** |
| **Restore drills** | SQLite restore drill test (backup → erase → verify chains → restore). PostgreSQL logical dump/restore drill (`scripts/pg_restore_drill.py`, manifest in `docs/reports/pg-drill/`) and **PostgreSQL PITR drill** (`scripts/pg_pitr_drill.py`: WAL archiving → base backup → restore-to-time → promote on PG 16, chains + counts verified; manifests in `docs/reports/pg-pitr-drill/`, procedure in `DISASTER_RECOVERY.md`). Production durable/off-host WAL archiving and managed-PG PITR remain operator-owned. |
| **Observability** | `/healthz`, `/readyz` (DB + signing key), `/metrics` (HTTP counters, bounded p50/p95, queue depth, pending approvals), structured JSON access logs with request_id, rate limiting (in-process memory or DB-backed shared counters), security headers (CSP, Permissions-Policy, HSTS), and **opt-in OpenTelemetry OTLP/HTTP JSON export** (HTTP server spans + metrics; zero-dependency exporter, no-op when `AEGISTRACE_OTEL_ENDPOINT` unset; `OPERATIONS.md` §8) |
| **Console & reporting** | Next.js console (Overview, Executions + Provenance Explorer `/app/graph`, Components, Security Centre, Investigations + optional AI summary, Policy Centre, Evidence Centre, Certificates, Incidents, AttackBench, Administration), on-demand JSON/markdown compliance reports, CycloneDX 1.5 ML-BOM export |
| **Verification & CI** | Backend pytest suite (SQLite + PostgreSQL CI job), Playwright browser E2E against live Docker Compose stack, `sdk-ts` Node tests, ruff + bandit + semgrep + gitleaks + pip-audit + Trivy (HIGH/CRITICAL gated) |

## Shipped in v0.10 (team-orchestration pass, 2027-01-01)

- **OpenTelemetry export** ✅ — opt-in OTLP/HTTP JSON exporter (HTTP server spans + metrics), zero new dependencies; `OPERATIONS.md` §8. Not covered: gRPC/protobuf, OTel SDK interop, DB/client spans, sampling.
- **PostgreSQL PITR drill** ✅ — `scripts/pg_pitr_drill.py` (WAL archive → base backup → restore to time → promote; chains + counts verified; manifests in `docs/reports/pg-pitr-drill/`; `DISASTER_RECOVERY.md`). Production off-host archive / managed-PG PITR remain operator-owned.
- **Co-located PostgreSQL benchmark + pool sizing** ✅ (bounded) — `benchmarks/pg_colocated_bench.py`; 2,400 events, 0 errors, chains valid, default vs tuned pool (83.0 vs 86.3 ev/s — within noise); documented in `BENCHMARK_METHODOLOGY.md` §5c. A capacity-grade bare-metal benchmark is still open.

## Near-term — next (planned, not implemented)

- **WebAuthn / passkeys** — passwordless and phishing-resistant second factor in addition to TOTP.
- **SAML 2.0 and SCIM 2.0** — enterprise IdP SSO beyond OIDC and automated user lifecycle provisioning/deprovisioning.
- **Pluggable signer with KMS / HSM / Sigstore** — move signing keys out of process via a `Signer` interface (AWS KMS, GCP KMS, PKCS#11 HSM) and Sigstore keyless signing (OIDC-backed ephemeral certs + transparency log).
- **Capacity-grade PostgreSQL benchmark** — bare-metal/co-located Linux, multi-worker uvicorn, realistic event mix, published p50/p95/p99 separating load probe from capacity claim.

## Medium-term (planned, not implemented)

- **Multi-region** — active-passive (and later active-active) deployment, cross-region replication, regional failover with monotonic chain-head checkpoint verification.
- **Per-project RBAC** — fine-grained roles and permissions scoped per project/environment (currently roles are tenant-wide), including project-scoped API keys.
- **Host-level runtime agent / eBPF** — Linux eBPF / process-integrity and measured-boot/TEE monitoring to corroborate or replace self-reported SDK telemetry (the biggest security-model upgrade; see `THREAT_MODEL.md`).
- **Transparency log / WORM shipping** — built-in shipping of signed chain-head checkpoints to a public/private transparency log (Rekor-style) or S3 Object Lock WORM storage, with scheduled capture guidance.
- **Policy-as-code** — machine-readable policy/conformance bundles (version-controlled, testable, reviewable) governing detection thresholds, trust enforcement, retention and approval requirements.
- **Billing integration** — wire the existing usage metering (`usage_daily`, `/api/v1/usage`) and edition entitlements to a payment/subscription provider; today billing is architectural only (no payment processing).

## Non-goals and explicit limits

These are deliberate boundaries, not items waiting on a roadmap:

- **Cryptographic signatures prove record integrity, not truthfulness.** Ed25519 signatures, hash chains, DSSE/in-toto certificates and external checkpoints prove that a recorded event, certificate or bundle was produced by the holder of the signing key and has not been altered or silently reordered since. They **cannot** prove that a compromised host, trojanised SDK or malicious operator reported honestly at the time of recording. Reducing reliance on self-reported telemetry requires the host-level runtime agent / TEE work above.
- **Detection heuristics are indicators, not proof.** Runtime detection rules (prompt-hash drift, sequence anomalies, undeclared tools/MCP servers, transport deviations, self-referential rerun claims, etc.) surface explainable, confidence-scored indicators of deviation. A triggered rule is not proof of compromise or wrongdoing; a clean run is not proof of compliance. Rules and benchmark fixtures share authors until independently reviewed (see `SECURITY_ROADMAP.md`).
- **Blast-radius exposure is bounded by recorded provenance.** Impact analysis can only propagate over observed/declared graph edges; uninstrumented models, tools, side channels or out-of-band data flows are invisible.
- **Not a WAF / runtime sandbox / model firewall.** AegisTrace records, verifies and detects; it does not block model prompts, enforce network egress, sandbox tool execution or scan model weights.
- **No live-provider verification claims.** Provider integrations are stub-verified; live-path accuracy against real OpenAI/Anthropic/Gemini/Bedrock/Azure/Hugging Face/LiteLLM/LangChain/LlamaIndex SDKs remains unverified until exercised with real credentials in a sandbox.
- **No compliance certification.** Outputs assist audit preparation (evidence bundles, certificates, CycloneDX ML-BOM, compliance reports); AegisTrace is not SOC 2 / ISO 27001 certified and does not by itself make a deployment compliant.
- **No commercial validation claim.** Pricing/edition architecture exists in code; no billing is activated and no customer pilots or revenue are claimed.
