# AegisTrace — Implementation Inventory

_Inventory date: 2026-12-31 · Baseline commit: `b07f476` · Baseline gates: 48 tests passing,
AttackBench 14 attack / 3 benign (P=1.0 R=1.0), perf harness runs._

Method: full read of every source file in `backend/`, `sdk/`, `benchmarks/`, `demo/`,
`deploy/`, `.github/`, plus every authored doc, followed by running the test suite and
all three benchmarks. Categories: **A** implemented+verified, **B** implemented but
under-tested, **C** partially implemented, **D** mocked/simulated, **E** documented-not-
implemented, **F** missing, **G** broken/insecure.

> This file is the single source of truth for "what is actually built". It is updated at
> the end of every work session. A claim without a test or command is not category A.

## A. Implemented and verified (baseline, pre-existing)

| Capability | Location | Evidence |
|---|---|---|
| Event vocabulary v1 ingestion (`execution.started/finished`, `step.ended`, `component.observed`, `output.produced`, `prompt.pinned`) | `backend/app/collect/ingest.py`, `schemas.py` | `test_thesis_chain.py` |
| Hash-by-default payload sanitization (server-side, recursive) | `ingest.py:sanitize_payload` | `test_audit_fixes.py` |
| Relational causal graph (components, executions, outputs, edges) | `backend/app/domain/models.py`, `graph/service.py` | injection + chain tests |
| Expected-vs-observed baseline comparison: sequence / allowed_set / policy_only, digest pinning, prompt pinning, withheld-evidence checks | `graph/service.py:compare_baseline` | `test_units.py`, `test_audit_fixes.py` |
| Explainable trust decision + severity→state policy | `trust/engine.py`, `policy/engine.py` | `test_thesis_chain.py` |
| Compromise propagation (component → executions → outputs → certificates → incident) | `trust/engine.py:compromise_component` | `test_compromise_propagation_invalidates_history` |
| Recovery + re-certification (`rerun_of`) | `trust/engine.py:recover_component`, `decide_execution` | `test_recovery_and_recertification` |
| Ed25519-signed in-toto Statement v1 certificates + verification + revocation | `certs/service.py`, `core/crypto.py` | `test_clean_execution_is_trusted_and_certified`, `test_forged_certificate_rejected` |
| Per-tenant API keys (hash), roles admin/operator/agent/viewer, RBAC, tenant scoping | `api/deps.py`, `api/v1.py`, `core/security.py` | `test_security.py` |
| Token-bucket rate limiting (single instance, bounded) | `core/security.py` | `test_rate_limiting` |
| Audit log on mutations | `api/v1.py:_audit`, `ingest.py` | `test_audit_log_written_for_mutations` |
| Python SDK: `@trace`, step spans, prompt pinning, output hash, embedded sink, HTTP client, offline buffer | `sdk/aegistrace/` | `test_sdk.py` |
| SDK integrations: OpenAI, Anthropic, MCP session, RAG, tool decorator (stub-verified) | `sdk/aegistrace/integrations/` | `test_sdk.py` |
| Next.js console: landing, login, overview, executions, graph, components, incidents, certificates, AttackBench, settings | `frontend/` | `npm run build`, committed UI screens |
| AttackBench 14+3 fixtures, baseline comparison, perf harness | `benchmarks/` | results JSONs in `docs/benchmarks/` |
| Alembic initial migration | `backend/alembic/` | drift-check script |
| CI: tests + attackbench + comparison + perf + frontend build | `.github/workflows/ci.yml` | committed |
| Killer demo (normal→compromise→detection→quarantine→recovery→re-certify) | `demo/killer_demo.py` | runs locally |
| Threat model, architecture, provenance spec, ADRs | `docs/` | authored |

## B. Implemented but insufficiently tested (baseline)

- `outputs` relation to trust decisions — covered indirectly only.
- `component.observed` creating step edges without recording steps in `Execution.steps`
  (edge exists but is invisible to baseline comparison) — semantic gap.
- Frontend: only build-level verification; no automated browser tests in repo.
- Alembic drift is checked manually, not in CI.
- Rate limiter eviction ("clear all") under memory pressure is untested.

## C. Partially implemented (baseline)

- **SDK collector**: retries do not back off (single attempt per emit), no event ids, no
  timestamps, no schema version, no sampling, no async decorator support, no disk spool.
- **Ingestion**: synchronous only, one transaction per batch, no per-event idempotency,
  no timestamp validation, no async queue/backpressure, no per-event error isolation.
- **Graph**: `DEPENDS_ON` edge kind exists but nothing creates or traverses it; no generic
  traversal endpoint; no confidence semantics.
- **Impact analysis**: direct "which executions used this component" only; no transitive
  blast radius, no confirmed-vs-possible classification, no temporal exposure window.
- **Certificates**: single process-local signing key; no key registry, rotation,
  revocation, or public-key distribution; verification keyed to current runtime key only.
- **Policy**: single default policy, no revision history, no dry-run/simulation.
- **Tenancy/org**: tenants exist; no org settings, no per-tenant retention override, no
  usage metering, no plan/entitlement boundary.
- **API keys**: create + verify only; no list/rotate/revoke/expiry.

## D. Mocked or simulated (baseline)

- Provider integrations (OpenAI/Anthropic/MCP) are wrapper code verified against local
  stubs; no live provider call has ever been made (no credentials in environment).
- Demo model/MCP/tool responses are deterministic fixtures (labelled as such).
- AttackBench fixtures are local simulations of tampering (labelled as such).

## E. Documented but not implemented (baseline)

- Hash-chained events / tamper-evident audit trail (threat model says `[F]`).
- Signing-key rotation endpoint, HSM/KMS, Sigstore keyless (`[F]`).
- Replay nonces (`[F]`).
- Retention enforcement job (`[F]`).
- OTel export / distributed rate limiter (`[F]`).
- Host-level runtime agent (eBPF) — `[PROPOSED]`.
- TypeScript SDK — deferred.
- DSSE envelope, CycloneDX ML-BOM import/export, SBOM/CBOM — `[PROPOSED]`.
- Enterprise SSO/OIDC — designed only.

## F. Missing vs the mission specification (baseline)

1. Runtime threat-detection engine (prompt-injection indicators, tool misuse, agent
   behaviour deviation, suspicious MCP, dependency substitution, data-access/exfil
   indicators, privilege-boundary, replay, policy bypass) with rule ids, versioning,
   confidence, explainability, dedup, feedback loop.
2. Dedicated blast-radius engine (forward/reverse traversal, confirmed vs possible,
   exposure window, investigation report, remediation recommendations).
3. Investigation workspace (entities, notes, timeline, report, export).
4. Cryptographic key lifecycle + evidence bundles + offline verification CLI.
5. Enterprise admin: API-key rotation/revocation/expiry, org settings, policy history and
   simulation, usage metering, entitlements/edition boundary, retention + erasure workflows.
6. Queue-based / horizontally scalable ingestion path with backpressure and 202 jobs.
7. Additional provider/framework integrations: Gemini, Azure OpenAI, Bedrock, Hugging
   Face, LangChain, LlamaIndex, LiteLLM.
8. Async SDK support, sampling, retries/backoff, persistent spool, dependency capture,
   parent/child (agent-to-agent) contexts, async step spans.
9. Required root documentation set (SECURITY.md, ARCHITECTURE.md, THREAT_MODEL.md,
   API_REFERENCE.md, SDK_GUIDE.md, INTEGRATIONS.md, DEPLOYMENT.md, OPERATIONS.md,
   DATA_RETENTION.md, PRIVACY.md, BENCHMARK_METHODOLOGY.md, ATTACKBENCH.md,
   PRODUCT_STRATEGY.md, ENTERPRISE_GUIDE.md, COMMERCIAL_EDITION.md,
   INCIDENT_RESPONSE.md, DISASTER_RECOVERY.md, CHANGELOG.md, CONTRIBUTING.md,
   SECURITY_ROADMAP.md).
10. Runnable examples for simple LLM / RAG / tool agent / multi-agent / MCP / enterprise.
11. Detection-focused benchmark beyond the deviation engine; latency/overhead metrics for
    detections; evidence-verification success measurement.
12. Compliance-readiness materials (GDPR, India DPDP, SOC 2 readiness, ISO 27001
    alignment), enterprise security questionnaire pack, product brief, pilot guide,
    pricing/edition architecture, ROI framework, demo script.
13. SBOM generation, dependency/vulnerability scanning in CI, secret scanning, SAST.
14. Frontend: Security Centre detections, Policy Centre, Investigation workspace,
    Evidence Centre (bundle export + key info), Organisation/Administration (keys,
    usage, retention, audit verify).
15. Migration upgrade test + drift gate in CI; failure-recovery tests.

## G. Broken or insecure (baseline)

- None known-critical in the baseline audit (2 HIGH + 10 MED fixed, 9 LOW tracked in
  `AUDIT-FINDINGS.md`).
- Known design weaknesses (documented, not regressions):
  - In-process rate limiter is per-instance and clears the whole map at capacity.
  - SDK `hash_content` for dicts uses spaced JSON separators while backend
    `canonical_json` is compact — same object hashed on both sides yields different
    digests. (Bug found during this inspection; fix in this work session.)
  - `GET /api/v1/overview` loads all executions/components into memory — unbounded
    query on large tenants. (Fix in this work session.)

---

## Work-session log (append-only)

### 2026-12-31 — v0.2 enterprise hardening session

Started from the inventory above. Scope executed in this session (each line appended only
after its tests pass; see `docs/reports/V0.2-REPORT.md` for final verification matrix):

- (in progress)
