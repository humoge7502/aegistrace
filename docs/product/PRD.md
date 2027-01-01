# Product Requirements Document (PRD) — AegisTrace

_Version: v0.9.2 · Status: working product with honest gap list · Audience: product, engineering, design partners_

## 1. Problem

Organisations run AI agents, RAG pipelines and tool-using workflows whose outputs matter
(financial decisions, customer communications, code changes, access grants). When something
goes wrong, teams cannot answer four basic questions with evidence:

1. **What executed?** Which model/version, prompts, retrieved documents, tools, MCP servers,
   dependencies and runtimes influenced this output?
2. **Did it follow the approved path?** Or did something unexpected influence it?
3. **Was a component tampered with or compromised, and which historical outputs did it affect?**
4. **Can an auditor prove the record was not altered after the fact?**

Existing LLM observability tools record traces but generally do not verify expected-vs-observed
execution, do not propagate a component compromise to affected outputs/certificates, and do not
produce independently verifiable evidence. Generic SIEM or supply-chain tools do not model
agent execution graphs.

## 2. Target customers (hypotheses — no customer validation yet)

No customer conversations, pilots, revenue or market validation have occurred. ICP is a
hypothesis to falsify with real users (see `PRODUCT_STRATEGY.md`).

- **Fintech / financial services** engineering teams shipping AI assistants and agents under
  model-risk, DORA, EU AI Act or FCA-style audit expectations.
- **AI infrastructure providers and agent-platform vendors** who need verificable trust
  features for their own customers.
- **Enterprise platform and security teams** deploying internal RAG and tool-using agents.
- **Regulated / high-trust AI operations** (insurance, healthcare-adjacent, legal) where outputs
  need an audit trail and exposure scope.

Initial buyer hypothesis: CISO, Head of AI Security, or Head of Platform Engineering at a
100–2,000-person company with an existing AI product and a compliance driver.

## 3. Differentiation (all implemented in v0.9.2)

| Capability | What it does | Implementation evidence |
|---|---|---|
| **Expected-vs-observed verification** | Baselines pin sequence, allow-lists, component digests, prompt hashes, document hashes and allowed destinations; withheld evidence is itself a deviation. `UNKNOWN ≠ TRUSTED`. | `graph/service.py:compare_baseline`, `trust/engine.py:decide_execution`, `test_thesis_chain.py`, AttackBench 14/14 + 3 benign |
| **Causal provenance graph** | Relational graph with observed `STEP`/`PRODUCED` edges and declared `DEPENDS_ON` edges; forward/backward BFS traversal with per-hop confidence (1.0 observed, 0.8^hops declared) and explicit basis. UI at `/app/graph`. | `impact/service.py`, `GET /api/v1/graph/traverse`, `frontend/components/GraphExplorerClient.tsx` |
| **Runtime detection engine** | 14 versioned rules `AT-D001..AT-D014` (v1.1.0) with severity, confidence, `observed`/`inferred` basis, dedupe fingerprint, operator feedback loop, optional policy enforcement (`enforce_detections`, `detection_min_confidence`). | `detect/rules.py`, `detect/engine.py`, DetectionBench 14/14 + 4 benign |
| **Compromise propagation & blast radius** | Marking a component COMPROMISED walks causal edges → invalidates executions, quarantines outputs, revokes certificates, opens an incident with hop-by-hop evidence; blast radius separates confirmed vs possible exposure, exposure window, affected outputs/users, remediation. Recovery requires re-execution (`rerun_of` → `RE-CERTIFIED`). | `trust/engine.py:compromise_component`, `impact/service.py:blast_radius`, `GET /api/v1/impact/components/{id}` |
| **Verifiable evidence** | Ed25519 in-toto Statement v1 certificates (plus DSSE PAE signatures), per-tenant hash chains for raw events and audit, signed evidence bundles, signed chain-head checkpoints, signing-key registry (rotate/retire/revoke), offline `aegistrace-verify certificate|bundle|dsse`. | `certs/service.py`, `evidence/{chain,keys,bundle,checkpoint}.py`, `sdk/aegistrace/verify.py`, `scripts/anchor_checkpoints.py` |
| **Cross-provider SDKs** | Python SDK (`@trace` sync/async, child runs, sampling, spool/retry, 12 provider/framework integrations — stub-verified) and zero-dependency TypeScript SDK emitting the same schema-v2 vocabulary with canonical digest parity. | `sdk/aegistrace/`, `sdk-ts/` |
| **Enterprise governance** | Tenant isolation, 4-role RBAC, API-key lifecycle, console users + sessions + TOTP MFA + lockout, OIDC SSO (Enterprise, stub-verified), two-person approvals for 8 high-risk action kinds, hash-chained audit trail, retention with floor anchor, erasure with erasure log, policy revisions + simulator, compliance report / CycloneDX 1.5 ML-BOM / usage CSV. | `governance/approvals.py`, `identity/service.py`, `maintenance/retention.py`, `reports/service.py` |

## 4. User stories (summary — full mapping in `USER_STORIES.md`)

| ID | Story | Acceptance criteria (testable) |
|---|---|---|
| US-01 | As a platform engineer, I instrument my agent with 3 lines so every run emits provenance. | `aegistrace.init(...)` + `@trace` emits `execution.started/finished`, `step.ended`; execution appears at `GET /api/v1/executions` with status `completed` and trust `UNKNOWN` when no baseline exists. |
| US-02 | As a security engineer, I define the approved execution contract so deviations are detected. | `POST /api/v1/baselines` with steps/allowed/digests/prompt hashes → a compliant run yields `TRUSTED` and a certificate (`GET /api/v1/certificates`); a run with a changed pinned digest yields `UNTRUSTED` and an integrity event `digest_mismatch`. |
| US-03 | As a responder, I see runtime threat detections with confidence and basis and triage them. | `GET /api/v1/detections` returns rule id/version, severity, confidence, `basis` ∈ {observed, inferred}; `POST /api/v1/detections/{id}/feedback` updates status, persists feedback, writes audit row, increments `detection_feedback`. |
| US-04 | As a security lead, when an MCP server or dependency is compromised I invalidate everything it influenced. | `POST /api/v1/components/{id}/trust {state: COMPROMISED}` marks dependent executions `UNTRUSTED`, quarantines outputs, revokes ACTIVE certificates, opens an incident; `GET /api/v1/impact/components/{id}` returns confirmed/possible exposure, window, outputs, users, remediation. |
| US-05 | As an auditor, I can independently verify an execution record without console or DB access. | `GET /api/v1/executions/{id}/evidence` returns a signed bundle; `aegistrace-verify bundle bundle.json --public-key operator.pem` exits 0 for an untampered bundle and 1 after any byte of core content is modified. |
| US-06 | As an operator, I investigate an incident with a deterministic evidence-grounded report. | `POST /api/v1/investigations` + notes + `GET /api/v1/investigations/{id}/timeline` + `POST .../report` produces a stored report with no LLM calls; optional AI summary returns 409 unless configured and is labelled `ai_generated: true`. |
| US-07 | As a compliance owner, I can enforce retention and honour erasure requests without breaking chain verification. | `POST /api/v1/admin/retention/run?dry_run=true` reports candidates; `dry_run=false` prunes raw events and advances the floor; `DELETE /api/v1/executions/{id}` deletes derived rows, writes `erasure_log`, appends audit row, and `GET /api/v1/evidence/chain/verify` still returns `valid: true`. |
| US-08 | As an administrator, I require a second person to approve destructive or key operations. | With `require_approvals=true`, guarded calls return 202 with `approval_id`; self-decision returns 422; a different admin key approves; repeating the call with `?approval_id=` succeeds once (`CONSUMED`); audit rows `approval.request/decide/consume` exist. |
| US-09 | As a security admin, my team signs in with per-user accounts, MFA and revocation. | `POST /api/v1/users` creates users; `POST /api/v1/auth/login` returns `totp_required` after password when MFA enabled; TOTP replay of the same 30s step is rejected; admin can list and revoke sessions; 8 failures lock the account for 15 min (423 only after correct password). |
| US-10 | As an operator, I observe ingestion health, queue depth and pending approvals. | `GET /metrics` (admin key) emits `http_requests_total`, `http_requests_errors_total`, `http_duration_ms_<class>_{p50,p95}_ms`, `aegistrace_ingest_queue_depth`, `aegistrace_pending_approvals`, `events_ingested`, `events_queued`, `components_compromised`, `api_keys_rotated`, `detection_feedback`, `executions_erased`; `/readyz` checks DB + signing key. |
| US-11 | As a security analyst, I trace causal provenance forward and backward from any component or execution. | `GET /api/v1/graph/traverse?node_kind=&node_id=&direction=&max_depth=` returns nodes with per-hop `confidence` and `basis`; `/app/graph` renders the traversal. |
| US-12 | As an ops engineer, I run the stack on PostgreSQL with async workers. | Docker Compose (`deploy/docker-compose.yml`) starts `postgres`, `backend`, `worker`, `frontend` healthy; `POST /api/v1/events/batch` returns 202 `job_id`; 2,400 events across 8 concurrent clients produce 0 errors and both chains verify. |
| US-13 | As a partner engineer, I can emit the same vocabulary from Node/TypeScript. | `sdk-ts` `withRun`/`step`/`childRun` produce canonical digests identical to the Python SDK for strings, numbers, booleans, null, objects; `node --test` passes 19 unit tests + env-gated live test. |
| US-14 | As a CISO, I get machine-readable inventory and a self-attested compliance report. | `GET /api/v1/inventory/cyclonedx` returns CycloneDX 1.5 with components/digests; `GET /api/v1/reports/compliance?format=markdown` returns a report including a disclaimer, chain verification status and limitations (402 on Community plan). |

## 5. Non-goals (v0.9.2)

- Not a runtime firewall, prompt-injection filter or inline LLM proxy; detection is post-hoc
  over telemetry and alert-only unless policy enables enforcement.
- Not host-level attestation: no TEE/measured boot/eBPF; a compromised client host can fabricate
  plausible events (documented limitation).
- Not a SaaS, no billing, no payment processing (plan switch is a billing-ready admin hook).
- Not an identity provider: OIDC SSO federates to the customer's IdP; no SAML, SCIM or
  WebAuthn/passkeys.
- Not a general SIEM/log store; retention prunes raw events, evidence integrity outranks
  storage savings.
- No certification or independent audit claims: GDPR/DPDP/SOC 2/ISO material is readiness
  mapping only.

## 6. Success metrics (product hypotheses; not yet measured)

| Metric | Definition | Target (pilot) |
|---|---|---|
| Verified coverage | % of pilot-workflow executions with a verified pass (`TRUSTED`/`RE-CERTIFIED`) or explained deviation | ≥ 90% |
| Time to identify exposure | Minutes from simulated compromise to affected outputs identified in blast radius | ≤ 15 min |
| Independent verification rate | Auditors able to verify an exported bundle offline unaided | 100% of reviewers |
| Detection precision | False-positive rate per 100 executions, tracked via feedback loop | Understood & documented |
| Ingestion reliability | Events accepted without loss under async load (chain valid, 0 errors) | 100% |
| Chain verification | Scheduled `GET /api/v1/evidence/chain/verify` returning `valid=true` | 100% of checks |

## 7. Implemented vs roadmap

**Implemented and verified in v0.9.2:** provenance ingestion (sync + async queue + worker),
causal graph and traversal, baselines (3 modes), 14 detection rules v1.1.0 with feedback,
trust engine with propagation/recovery/re-certification, blast radius, investigations +
deterministic report + optional AI summary, Ed25519 in-toto + DSSE certificates, signing-key
registry with live rotation/revocation, per-tenant hash chains with floor anchor and erasure
log, signed checkpoints + anchor CLI, evidence bundles + offline `aegistrace-verify`, console
users/sessions/TOTP MFA/lockout/OIDC stub, two-person approvals, policy revisions + simulator,
compliance report / inventory / CycloneDX 1.5 / usage CSV, retention + erasure, rate limiting
(memory + DB), security headers, structured logging + trace context, `/metrics` + `/readyz`,
Python SDK + TypeScript SDK, Next.js console with 17 routes including `/app/graph`, Docker
Compose stack, PostgreSQL 16 support with advisory-lock chain serialization, 7-job CI green
on main.

**Roadmap (see planned `ROADMAP.md` — created separately; not present in the tree until that
worker lands it; also `SECURITY_ROADMAP.md`):** WebAuthn/passkeys, SAML/SCIM, TOTP secret
at-rest encryption hardening, OpenTelemetry export, KMS/HSM/Sigstore signing, WORM/transparency
log shipping, multi-region deployment, per-project RBAC, host-level runtime agent (eBPF/TEE),
policy-as-code, billing integration, PITR/WAL drill, tuned PostgreSQL benchmark, npm publish
and `tsc` check of the TS SDK, live provider/IdP smoke tests.

**Known limits (honest):** no independent penetration test or certification; live provider
API wrappers and OIDC are stub-verified; hash chains protect against DB-only tampering, not an
attacker who rewrites the tenant head (checkpoints mitigate when stored externally); digest
pinning is TOFU unless governed; per-instance metrics and memory rate limiter unless DB
backend configured; no automatic expiry of pending approvals.
