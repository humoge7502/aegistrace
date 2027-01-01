# AegisTrace — Architecture (v0.9)

_Status: reflects the implementation at v0.9.0. Detailed design notes and ADRs live in
`docs/architecture/` and `docs/decisions/`._

## 1. What AegisTrace is

AegisTrace is an execution-integrity and runtime-trust layer for AI systems. It ingests
machine-readable provenance from instrumented applications (Python SDK), reconstructs a
causal graph of every component that influenced an execution, compares observed execution
against a registered expected contract, runs versioned threat-detection rules, propagates
compromise to every affected execution/output/certificate, and produces cryptographically
verifiable evidence (signed certificates and self-contained evidence bundles).

It is a modular monolith (ADR-001) with clear internal boundaries so parts can be scaled
out (ingestion queue, standalone workers) or extracted later.

## 2. Planes

```
┌──────────────────────────────────────────────────────────────────────────────┐
│ AGENT PLANE — Python SDK (sdk/aegistrace)                                   │
│  @trace (sync/async) · step spans · prompt pinning · output hashing          │
│  child_run (agent-to-agent, shared trace) · declare_dependency               │
│  integrations: OpenAI · Anthropic · Gemini · Azure OpenAI · Bedrock ·        │
│                Hugging Face · LiteLLM · LangChain · LlamaIndex · MCP · RAG · │
│                tools                                                         │
│  hash-by-default redaction · batching · retries/backoff · spool · sampling   │
└───────────────────────────────┬──────────────────────────────────────────────┘
                                │ HTTPS  POST /api/v1/events/batch
┌───────────────────────────────▼──────────────────────────────────────────────┐
│ INGESTION PLANE (backend/app/collect)                                       │
│  Pydantic envelope (kind, event_id, schema_version, ts, payload)             │
│  timestamp validation · event_id idempotency · server-side sanitization     │
│  per-tenant hash-chained raw log (prev_hash → entry_hash)                   │
│  sync path OR async queue (ingest_jobs + backpressure + worker threads)    │
└───────────────────────────────┬──────────────────────────────────────────────┘
┌───────────────────────────────▼──────────────────────────────────────────────┐
│ CAUSAL GRAPH PLANE (backend/app/graph, backend/app/domain)                  │
│  Components (kind/name/version, expected vs observed digest, trust state)   │
│  Executions (ordered steps, fingerprint, environment/project/trace/parent)  │
│  Outputs · Edges: execution -step→ component · execution -produced→ output  │
│               component -depends_on→ component (declared)                   │
│  Baselines (expected contract: sequence / allowed_set / policy_only)       │
│  compare_baseline → IntegrityEvents (digest_mismatch, unexpected_component, │
│  path_deviation, missing_step, prompt_mismatch, missing_provenance)         │
└───────────────────────────────┬──────────────────────────────────────────────┘
┌───────────────────────────────▼──────────────────────────────────────────────┐
│ DETECTION PLANE (backend/app/detect)                                        │
│  14 versioned rules (AT-D001..D014): prompt-injection indicators, tool      │
│  misuse, suspicious MCP & remote MCP transport, dependency substitution,    │
│  model routing change, data-access, exfiltration indicator, privilege       │
│  boundary, compromised integration, repeated fingerprint, behaviour         │
│  deviation, policy bypass, self-referential rerun claim                     │
│  each finding: severity · confidence · basis(observed|inferred) · evidence  │
│  dedupe by fingerprint · operator feedback loop · optional policy enforcement│
└───────────────────────────────┬──────────────────────────────────────────────┘
┌───────────────────────────────▼──────────────────────────────────────────────┐
│ TRUST & EVIDENCE PLANE (trust, policy, certs, evidence, impact, investigations)│
│  decide_execution: deviations (+ enforced detections) → trust state        │
│  compromise_component: propagate over causal edges → executions → outputs →  │
│    certificates revoked → incident with evidence chains                     │
│  blast_radius: confirmed vs possible exposure, dependency traversal,        │
│    temporal window, outputs, certificates, remediation                      │
│  certificates: Ed25519-signed in-toto Statement v1                          │
│  signing-key registry: rotate (retire) / revoke                             │
│  per-tenant hash chains for raw events + audit (floor anchor + erasure log) │
│  evidence bundle: self-contained signed export, offline verification CLI    │
│  investigations: cases, notes, timeline, deterministic report               │
└───────────────────────────────┬──────────────────────────────────────────────┘
┌───────────────────────────────▼──────────────────────────────────────────────┐
│ INTERFACE PLANE                                                              │
│  REST API v1 (/api/v1)   ·  Next.js console (frontend/)                     │
│  Security Centre · Policy Centre · Investigations · Evidence · Admin        │
└──────────────────────────────────────────────────────────────────────────────┘
```

SDKs (outside `backend/`): `sdk/aegistrace` (Python) and `sdk-ts/` (TypeScript/Node,
zero dependencies, ESM) both emit the same schema-v2 event vocabulary; `aegistrace-verify`
(offline bundle/DSSE verifier) lives in the Python SDK.

## 3. Modules (backend/app)

| Module | Responsibility |
|---|---|
| `core/config.py` | 12-factor settings (`AEGISTRACE_*`) |
| `core/db.py` | engine/session factory; SQLite dev/test, PostgreSQL prod |
| `core/crypto.py` | canonical JSON, Ed25519 sign/verify, key file load/create |
| `core/security.py` | API-key generation/hash, secret-pattern redaction, token bucket |
| `core/usage.py` | per-tenant daily usage counters |
| `core/entitlements.py` | plan limits/features (community/professional/enterprise) |
| `domain/models.py`, `enums.py` | ORM models + enums (single source of truth) |
| `collect/schemas.py` | event envelope + request schemas |
| `collect/ingest.py` | event dispatch → raw chain → graph → deviations → detections → trust |
| `collect/queue.py`, `worker.py` | async ingestion jobs, claim/process, worker thread/CLI |
| `graph/service.py` | components/steps/outputs/edges, fingerprint, baseline comparison |
| `detect/rules.py`, `engine.py` | detection rule catalogue (14 rules, AT-D001..D014, v1.1.0) + context builder + dedupe |
| `trust/engine.py` | trust decisions, propagation, recovery, impact view |
| `policy/engine.py` | default rules, effective rules, simulation |
| `certs/service.py` | certificate build/issue/verify |
| `evidence/checkpoint.py` | Signed chain-head checkpoints (in-toto + DSSE) for external anchoring |
| `evidence/chain.py` | raw-event + audit hash chains, verification |
| `evidence/keys.py` | signing-key registry lifecycle |
| `evidence/bundle.py` | signed evidence-bundle export |
| `impact/service.py` | graph traversal, lineage, blast radius |
| `investigations/service.py` | cases, notes, timeline, report generation |
| `investigations/ai.py` | optional AI-assisted summary of the deterministic report (disabled unless configured; grounded, labelled) |
| `governance/approvals.py` | two-person approvals: payload-hash-bound requests, second-admin decision, single-use consumption |
| `reports/service.py` | compliance report (JSON/markdown), AI-component inventory, CycloneDX 1.5 ML-BOM, usage CSV |
| `core/ratelimit.py` | shared fixed-window rate-limit counters (`rate_limit_counters`) for multi-instance deployments |
| `core/logging.py` | W3C trace-context parsing, request/trace contextvars, JSON log formatter |
| `identity/service.py` | console users, scrypt password auth, server-side sessions (create/resolve/revoke) |
| `core/passwords.py` | scrypt password hashing/verification (stdlib) |
| `core/oidc.py` | OIDC discovery/JWKS, PKCE, RS256/ES256 ID-token verification, code exchange |
| `core/totp.py` | RFC 6238 TOTP generation/verification and otpauth:// provisioning URIs (stdlib) |
| `maintenance/retention.py` | retention pruning + erasure workflows |
| `api/v1.py` | core REST routes |
| `api/security.py`, `evidence.py`, `investigations.py`, `admin.py` | domain routers |
| `api/approvals.py`, `reports.py` | approvals + reporting/inventory routers |
| `api/users.py`, `oidc.py` | identity: users, sessions, password login, OIDC SSO |
| `api/common.py`, `deps.py` | serializers, tenant lookups, auth, RBAC |

## 4. Data model (tables)

`tenants` (plan, settings, chain heads/floors), `api_keys` (hash, role, expiry,
rotation link), `signing_keys` (registry), `policies`, `policy_revisions`, `components`,
`baselines`, `executions`, `outputs`, `edges`, `raw_events` (hash-chained), `integrity_events`,
`trust_decisions`, `detections`, `certificates`, `incidents`, `quarantine_actions`,
`investigations`, `investigation_notes`, `audit_log` (hash-chained), `usage_daily`,
`ingest_jobs`, `erasure_log`, `metric_samples`.

All tenant-owned rows carry `tenant_id`; every query filters by the authenticated tenant.
Alembic migration `d813ad131de1` upgrades a v0.1 database in place (legacy rows get
defaults); `scripts/check_migrations.py` is the CI gate for upgrade + zero drift.

## 5. Key flows

**Ingestion → verdict.** `execution.started` selects the active baseline (environment-aware),
pre-registers expected components; `step.ended` records ordered steps + causal edges and
upserts component digests; `output.produced` attaches digest; `execution.finished` computes
the fingerprint, compares against the baseline, runs detections, maps severity→state
(critical/high→UNTRUSTED, medium/low→DEGRADED, no baseline→UNKNOWN, no steps→UNKNOWN),
quarantines outputs and issues a certificate for TRUSTED/RE-CERTIFIED.

**Compromise → blast radius.** `POST /components/{id}/trust {state: COMPROMISED}` marks the
component, walks causal STEP edges to executions, marks them UNTRUSTED with per-hop evidence,
quarantines outputs, revokes certificates, opens an incident; `GET /impact/components/{id}`
adds the analytical view: confirmed (direct observed use while compromised, or digest
mismatch) vs possible (declared DEPENDS_ON hop, confidence 0.8^hops), exposure window,
dependent components, affected users (from execution metadata), remediation.

**Evidence.** Each raw event and audit row is hash-chained per tenant
(`entry_hash = sha256(prev_hash + "\n" + canonical_json(fields))`). Certificates are
Ed25519 signatures over canonical JSON of in-toto Statement v1 documents. Evidence bundles
embed the execution, its raw chained events, deviations, detections, decisions, outputs,
certificate, signer public key and a signed attestation over the bundle hash; the SDK's
`aegistrace-verify` CLI verifies certificates and bundles offline.

**Expected vs observed.** A Baseline carries ordered steps, allow-lists, pinned component
digests, prompt hashes and optional `allowed_destinations` / `document_hashes`. Withheld
evidence (missing digest for a pinned target, unpinned expected prompt, missing expected
step) is itself a deviation so runs cannot pass silently.

**Causal provenance traversal.** `/app/graph` (console) and `GET /api/v1/graph/traverse`
serve forward (what depends on this node) and backward (what influenced it) BFS over
`edges`, bounded to depth ≤10, with per-hop confidence (observed causal edge 1.0; declared
dependency 0.8) and explicit basis labels.

**Runtime detections (v1.1).** 14 versioned rules AT-D001..D014; findings carry explicit
`basis` (observed fact vs inferred heuristic), `confidence`, dedupe fingerprint, and
operator feedback loop. Alert-only unless the tenant policy enables `enforce_detections`.

## 6. Scaling path

- Ingestion: set `AEGISTRACE_INGEST_ASYNC=true`; run API instances with
  `AEGISTRACE_INGEST_WORKER_ENABLED=false` and N × `python -m backend.app.collect.worker`
  (atomic conditional claim, safe on PostgreSQL; SQLite for single host).
- Database: PostgreSQL via `AEGISTRACE_DATABASE_URL=postgresql+psycopg://...`; the queue,
  chain locks (`SELECT ... FOR UPDATE` on tenant row) and JSON columns are portable.
- Rate limiting is in-process (per instance) — documented limitation; put a shared limiter
  or gateway in front for multi-instance deployments.
- Graph traversal is bounded BFS over indexed edges (depth ≤ 10 via API); reassess a graph
  store only if measured latency at scale requires it (ADR-002).

## 7. Trust boundaries and honest limits

- Signatures prove what AegisTrace recorded/issued; a fully compromised client host can
  fabricate plausible events (server-side expected-state checks raise the bar; TEE /
  measured boot is future work).
- Digest pinning at baseline registration is trust-on-first-use unless governed.
- Detection rules are heuristics over supplied telemetry; `basis` and `confidence` are
  always explicit, and false positives are expected — use feedback and policy thresholds.
- Hash chains are tamper-evident against database-only tampering, not against an attacker
  who can rewrite both rows and the tenant chain head (tenant-row write access).
- Detections are alert-only by default; set policy `enforce_detections` to feed them into
  trust decisions.
