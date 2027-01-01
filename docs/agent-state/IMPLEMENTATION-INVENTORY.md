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

### 2026-12-31 — v0.2 enterprise hardening session (COMPLETE — verified locally)

Full evidence and claim matrix: `docs/reports/V0.2-REPORT.md`; self-review: `V0.2-REVIEW.md`.

Moved to **A (implemented + verified)** in this session:
- Runtime detection engine: 12 rules (AT-D001..D012), confidence/basis, dedupe, feedback
  loop, optional trust enforcement, API + Security Centre, DetectionBench 12/12 + 4 benign.
- Blast-radius engine: confirmed vs possible exposure, declared-dependency traversal with
  per-hop confidence, exposure window, affected users, remediation; `graph/traverse`,
  `executions/{id}/lineage`, `impact/components/{id}`.
- Investigation workspace: cases, notes, timeline, deterministic report generation.
- Evidence: per-tenant hash chains (raw events + audit) with verification endpoints; signing
  key registry with rotate/revoke; signed evidence bundles; offline `aegistrace-verify` CLI.
- Enterprise admin: API-key list/rotate/revoke/expiry; org settings; entitlements; policy
  revisions + simulator; usage metering; retention + erasure workflows.
- Ingestion v2: event_id idempotency, timestamp validation, per-event error isolation,
  dependency edges, environment-aware baselines, async queue + backpressure + worker CLI.
- SDK v0.2: envelope v2, async, child runs, sampling, retries/backoff, spool, canonical
  hashing fix, 7 new provider/framework integrations, OpenAI/Anthropic async+streaming.
- Console: Security Centre, Policy Centre, Investigations (list+detail), Evidence Centre,
  Administration, overview detection tiles; proxy allow-list; live SSR smoke-tested.
- Tooling/CI: migration gate script, SBOM generator, secret scanner, bandit, Makefile,
  .env.example, 6 examples + test, 22 root docs + compliance + business packs.

Moved to **B/C** (implemented, partial verification): PostgreSQL runtime (code portable, not
executed), Docker compose (files maintained, not run), live provider integrations
(stub-verified), restore drill (procedure only), failure recovery (erasure/retention/queue
covered; no chaos testing).

Still **E/F (documented/roadmap, not implemented)**: SSO/OIDC + per-user accounts, MFA,
KMS/HSM signer, Sigstore keyless, TEE/host attestation, distributed rate limiting,
per-event replay nonces, OTel export, TypeScript SDK, ML-BOM import/export, DSSE, two-person
approval, external chain anchoring, app-level at-rest encryption.

**Counts after session:** 104 tests passing; 2 new benchmark suites committed; migration
`d813ad131de1` with legacy-row upgrade + zero drift; docs set complete; frontend build + SSR
smoke verified. Commits: `a67576e`, `08053d8`, docs commit on top.


### 2026-12-31 — v0.3 governance, reporting, DSSE & platform hardening session (COMPLETE — verified locally)

Report: `docs/reports/V0.3-REPORT.md`; self-review: `V0.3-REVIEW.md`.

Moved to **A (implemented + verified)**:
- Two-person approvals (governance): payload-hash-bound requests, second-admin decision,
  single-use consumption, guards on erase / API-key revoke+rotate / signing-key
  rotate+revoke / policy update / retention enforcement; console approvals queue.
- Plan switch hook + real `compliance_reports` entitlement gating.
- Compliance report (JSON + markdown), AI-component inventory, CycloneDX 1.5 ML-BOM,
  usage CSV export; Reports & inventory console page.
- DSSE envelopes for certificates + bundles; SDK verifier `verify_dsse_envelope` + CLI
  `dsse`; signed release manifest script (`scripts/sign_release.py`).
- Optional AI-assisted investigation summary (opt-in OpenAI-compatible, grounded, labelled,
  tenant-scoped, audited, operator role); console section on investigation detail.
- DB-backed shared rate limiter (`RATE_LIMIT_BACKEND=db`); W3C traceparent + X-Request-ID
  headers; structured access log + optional JSON logging.
- Backup/restore/verify tool + automated SQLite restore drill test.
- Hardening test batch (malformed input, traversal/injection-shaped params, role matrix).
- Integrations console page (honest stub/live status + observed agent health).

Moved to **B (implemented, verification partial)**: SQLite restore drill verified;
PostgreSQL restore drill + load still pending. AI summary verified against a local stub
provider only (live model behaviour unverified).

Still **E/F (roadmap)**: SSO/OIDC + users, approval expiry, KMS/HSM, Sigstore keyless,
WORM anchoring, TEE/host attestation, per-event replay nonces, OTel export, TS SDK,
scheduled report delivery, container digests in release manifest, independent audit.

**Counts after session:** 128 backend tests; migration `48b4a4b4fc8f` (zero drift);
E2E 19/19; SBOM regenerated at 0.3.0; release manifest signed (DSSE).


### 2026-12-31 — v0.4 identity, SSO & explorer session (COMPLETE — verified locally)

Report: `docs/reports/V0.4-REPORT.md`; self-review: `V0.4-REVIEW.md`.

Moved to **A (implemented + verified)**:
- Console users (scrypt password hashes, admin create/list/update/reset, last-admin + self-
  disable guards) and server-side sessions (`ats_…`: login/logout/me, list/revoke sessions,
  self-service password change, expiry, role changes effective immediately).
- OIDC SSO (authorization code + PKCE S256, single-use state/nonce, discovery/JWKS cache,
  RS256/ES256 ID-token verification on cryptography, domain allow-list, email_verified,
  JIT provisioning, Enterprise `sso` gating) — verified against a local stub IdP.
- Console login tabs (API key | Email + password) + SSO button; team & sessions admin UI;
  logout revokes server-side sessions.
- Execution Explorer server-side filters (agent_ref, trust_state, status, environment,
  project) and `GET /api/v1/projects` (project × environment aggregation) + Reports card.
- Approvals requester binding extended to user identity.

Moved to **B (implemented, verification partial)**: OIDC against real IdPs (stub-only so far).

Still **E/F (roadmap)**: SAML/SCIM/MFA, refresh-token rotation, per-project RBAC, shared
login limiter, per-account lockout; and all prior roadmap items (KMS/HSM, Sigstore keyless,
WORM anchoring, TEE/host attestation, replay nonces, OTel, TS SDK, scheduled report delivery,
container digests, independent audit, Postgres drill, live AI provider eval).

**Counts after session:** 140 backend tests; migration `586c804679cd` (zero drift);
E2E 26/26; SBOM 0.4.0; release manifest regenerated (DSSE).


### 2026-12-31 — v0.5 MFA, lockout, identity retention, proxy DELETE fix (COMPLETE — verified locally)

Report: `docs/reports/V0.5-REPORT.md`; self-review: `V0.5-REVIEW.md`.

Moved to **A (implemented + verified)**:
- TOTP MFA (`core/totp.py`, RFC 6238): enroll/activate/disable, hashed single-use recovery
  codes, login `totp_required` flow, recovery-code login, audit rows, admin console
  "My security" panel, login TOTP prompt (E2E).
- Per-account lockout (max failures/lockout minutes; 423 after correct password only;
  admin reset unlocks; expiry); failure counters commit before 401 rollback.
- Shared login limiter honours `RATE_LIMIT_BACKEND=db`.
- Retention cleanup of expired console sessions (>30d past expiry) and expired OIDC states.
- Console proxy `DELETE` handler (was missing → admin DELETEs 405) + same-origin Origin
  check on state-changing console routes (`/api/backend/*`, `/api/session`, `/api/logout`).

Still **E/F (roadmap)**: WebAuthn/passkeys, TOTP secret at-rest encryption, admin reset-MFA,
TOTP replay cache; plus prior roadmap items (SAML/SCIM, refresh tokens, per-project RBAC,
live IdP test, KMS/HSM, Sigstore keyless, WORM anchoring, TEE, OTel, TS SDK, scheduled
reports, container digests, Postgres drill, live AI provider eval, independent audit).

**Counts after session:** 145 backend tests; migration `e2eeffe3ce5d` (zero drift);
E2E 34/34; SBOM 0.5.0; release manifest regenerated (DSSE).


### 2026-12-31 — v0.6 chain-concurrency fix, checkpoints, MFA gaps, load probe (COMPLETE — verified locally)

Report: `docs/reports/V0.6-REPORT.md`; self-review: `V0.6-REVIEW.md`.

Moved to **A (implemented + verified)**:
- **Concurrency fix (critical)**: `_locked_tenant` flushes pending changes, takes a tenant
  write/row lock with a no-op UPDATE before reading the chain head, refreshes the row;
  SQLite WAL + synchronous=NORMAL + busy_timeout 30 s + connect timeout 30 s. Load probe
  re-run: 2,400 events, 0 errors, raw + audit chains valid (376 ev/s, p50 53 ms, p95 2.1 s).
  Regression test `test_concurrency.py`.
- **Signed chain-head checkpoints** (`evidence/checkpoint.py`,
  `GET /api/v1/evidence/chain/checkpoint`) + `scripts/anchor_checkpoints.py capture|verify`
  (DSSE/in-toto, subject digest, tenant consistency, monotonic sequences, exit codes).
- **Admin reset-MFA** (`POST /api/v1/users/{id}/mfa-reset`, approval kind `user.mfa_reset`,
  clears MFA/lockout/sessions, audited; console button) and **TOTP replay guard**
  (`users.totp_last_used_step`, `verify_totp_step`; migration `854c7eeb501f`).
- **Compliance report CLI** `scripts/compliance_report.py` (offline DB / API mode, JSON or
  markdown, `--out`).
- **Concurrent load probe** `benchmarks/load_test.py`, `docs/benchmarks/load-results.json`,
  `BENCHMARK_METHODOLOGY.md` §5.

Still **E/F (roadmap)**: PostgreSQL load test + restore drill, WORM/transparency-log
shipping and scheduling examples for checkpoints; WebAuthn/passkeys, TOTP secret
encryption, refresh tokens, SAML/SCIM, per-project RBAC, live IdP test, KMS/HSM, Sigstore
keyless, TEE, OTel, TS SDK, scheduled reports (CLI exists), container digests, live AI
provider eval, independent audit, customer validation.

**Counts after session:** 151 backend tests; migration `854c7eeb501f` (zero drift);
E2E 34/34; load probe 2,400 events chain valid; SBOM 0.6.0.


### 2026-12-31 — v0.7 TypeScript/Node SDK (COMPLETE — verified locally)

Report: `docs/reports/V0.7-REPORT.md`; self-review: `V0.7-REVIEW.md`.

Moved to **A (implemented + verified)**:
- `sdk-ts/` (`@aegistrace/sdk` 0.7.0): zero-dependency ESM SDK mirroring Python event
  vocabulary — withRun/startRun/step/childRun/trace/pinPrompt/recordStep/recordDocuments/
  declareDependency/recordOutput/recordError/finish; CollectorClient batching, retries,
  permanent-4xx drop, JSONL spool OR memory requeue (no duplicate send), bounded buffer,
  sink mode; hash-by-default parity tested against Python vectors; `index.d.ts`.
- 20 Node tests (19 unit + env-gated live integration) — live run ingested a `ts-sdk-live`
  execution into a fresh backend (status completed, trust_state UNKNOWN absent baseline)
  and verified chains; runnable quickstart + provider adapter patterns (OpenAI Node,
  LangChain.js, Vercel AI SDK — illustrative, not executed).
- CI: `sdk-ts` job + live TS step in e2e job; console Integrations catalogue entry;
  SDK_GUIDE §9, INTEGRATIONS TS section, ARCHITECTURE SDK note.

Still **E/F (roadmap)**: npm publish, tsc typecheck of declarations, TS auto-flush timer,
provider-live smoke tests; plus prior roadmap (PostgreSQL load validation, WORM shipping,
live IdP test, WebAuthn/passkeys, TOTP secret encryption, SAML/SCIM, OTel export, KMS/HSM,
Sigstore keyless, TEE, independent audit, customer validation).

**Counts after session:** 151 backend tests; 20 TS SDK tests; E2E 34/34; migration
`854c7eeb501f` zero drift; SBOM 0.7.0; release manifest regenerated (DSSE).


### 2026-12-31 — v0.8 PostgreSQL 16 validation (COMPLETE — verified locally)

Report: `docs/reports/V0.8-REPORT.md`; self-review: `V0.8-REVIEW.md`.

Moved to **A (implemented + verified)**:
- PostgreSQL 16 (local Docker `postgres:16-alpine`): `alembic upgrade head` from base OK;
  full backend suite via `AEGISTRACE_TEST_DATABASE_URL` (fresh schema per test):
  **150 passed, 1 skipped** (SQLite-only backup drill test), including `test_concurrency.py`;
  load probe 8 workers × 15 × 20 = 2,400 events, 0 errors, chains valid
  (`docs/benchmarks/load-results-postgres.json`; 88 ev/s round-trip bound);
  restore drill `scripts/pg_restore_drill.py` → `ok: true`, counts match
  (3 executions, 12 raw events, 4 audit rows, 3 trust decisions, 1 detection), chains valid
  (`docs/reports/pg-drill/`).
- `backend/app/core/db.py`: `normalize_database_url` (postgres:// / postgresql:// →
  postgresql+psycopg://), `pool_pre_ping` for PG.
- `EventIn` rejects control characters in `execution_external_id`/`event_id` (422; NUL
  bytes previously crashed on PostgreSQL with 500).
- CI: `postgres` job (service postgres:16-alpine; alembic upgrade head; full suite).
- docs: DEPLOYMENT, DISASTER_RECOVERY (drill documented, PITR still operator-owned),
  OPERATIONS, `.env.example`, BENCHMARK_METHODOLOGY §5b.

Still **E/F (roadmap)**: PostgreSQL perf tuning + co-located benchmark, PITR/WAL drill,
Docker Compose full-stack CI; plus prior roadmap (WebAuthn, TOTP secret encryption, OTel
export, SAML/SCIM, KMS/HSM, Sigstore keyless, TEE, TS SDK polish, independent audit,
customer validation).

**Counts after session:** SQLite 151 tests; PostgreSQL 150 passed + 1 skipped; TS SDK
20/20; E2E 34/34; migration `854c7eeb501f` zero drift; SBOM 0.8.0; PG load + drill
artefacts recorded; release manifest regenerated (DSSE).


### 2027-01-01 — v0.9 security hardening, observability, detections v1.1, Provenance Explorer (COMPLETE — verified locally)

Report: `docs/reports/V0.9-REPORT.md`; self-review: `V0.9-REVIEW.md`.

Moved to **A (implemented + verified)**:
- **Security**: `RateLimiter` bounded eviction replaces full `clear()` (regression test);
  extended security headers (CSP, Permissions-Policy, HSTS on HTTPS); signing-key rotation
  refreshes in-memory `app.state` immediately and startup resolves the active registry key.
- **Observability**: `/readyz` checks DB + signing key; `/metrics` adds HTTP counters,
  bounded p50/p95 latency gauges per status class, pending-approvals gauge.
- **Detections v1.1.0 (14 rules)**: AT-D013 self-referential rerun claim, AT-D014 remote
  MCP transport outside contract; DetectionBench 14/14 + 4 benign.
- **Evidence**: `GET /api/v1/evidence/chain/verify-full`; execution detail evidence-bundle
  download button.
- **Frontend**: `/app/graph` Causal Provenance Explorer (forward/backward traversal,
  per-hop confidence/basis, edge markers) + sidebar/mobile nav entry; ESLint warnings cleaned.
- **SDK**: Python collector spool dedupe by `event_id`, atomic spool write, single-store
  failure handling, `pending()` includes spool.
- **Deployment**: Dockerfile.frontend `STANDALONE=1` fix; compose worker service,
  async ingest, DB rate-limiter, healthchecks; PG pool/statement-timeout settings.
- **Docs**: README, CHANGELOG, ARCHITECTURE, SECURITY, THREAT_MODEL, API_REFERENCE,
  DEPLOYMENT, OPERATIONS, `.env.example`, PROJECT-STATE.

Still **E/F (roadmap)**: Websocket/multi-region, SAML/SCIM, WebAuthn, TOTP secret
encryption, OTel export, live IdP/provider verification, PITR/WAL archiving, tuned PG
benchmark, Docker Compose full-stack CI run, Sandbox/TEE host attestation, KMS/HSM/Sigstore,
independent penetration test/audit, customer validation.

**Counts after session:** SQLite 161 backend tests; TS SDK 20/20 (19 unit + 1 skipped);
AttackBench 14/14 + 3 benign; DetectionBench 14/14 + 4 benign; migration `854c7eeb501f`
zero drift; SBOM 0.9.0 (47 components); frontend lint clean + build includes `/app/graph`.


### 2027-01-01 — v0.9.1 Docker Compose + PostgreSQL full-stack validation & fixes (COMPLETE — verified locally)

Report addendum: `docs/reports/V0.9-REPORT.md` §6.

Moved to **A (implemented + verified)**:
- **Docker Compose full stack** (postgres:16-alpine, backend, worker, frontend) built and run
  healthy; Playwright E2E **34/34** passed against the live stack; `/readyz` ready v0.9.1.
- **PostgreSQL async load probe** (2,400 events, 8 workers, async queue): **0 errors**, 120/120
  jobs done, raw+audit chains valid (2,652 raw events checked), 325.5 ev/s, p50 385 ms, p95 869 ms.
- **PostgreSQL chain deadlock fix**: `_locked_tenant` uses `pg_advisory_xact_lock` on PG
  (SQLite keeps write lock); regression test added (`test_concurrency.py`).
- **Container hardening**: `.dockerignore` (fixes signing-key leak into image), backend installs
  `[postgres]` extra, frontend `STANDALONE=1` + `HOSTNAME=0.0.0.0` + npm removed + apk upgrade;
  compose worker healthcheck override; Trivy HIGH/CRITICAL clean for both images.
- **Frontend**: Next 16.4.5 + deps upgraded; UTC `fmtDate` hydration fix; AttackBench results
  bundled into `frontend/benchmarks/`; E2E async polling.
- **Scanners**: semgrep 0 findings, gitleaks clean (allowlist), pip-audit clean, `.trivyignore`
  justified (pip vendored SBOM false positive).
- **Coverage measured**: 87% statements (6,172 total, 803 missed).

**Counts after session:** SQLite **162** backend tests (87% coverage); TS SDK 20/20; AttackBench
14/14; DetectionBench 14/14; migration zero drift; Docker Compose E2E 34/34; PG async probe
2,400 events 0 errors; SBOM 0.9.1.


### 2027-01-01 — v0.10.0 team-orchestration pass 1 (COMPLETE — verified locally; push pending)

Report: `docs/reports/V0.10-REPORT.md`; self-review: `V0.10-REVIEW.md`; board `.ecc/agent-kanban.json`.

Moved to **A (implemented + verified)**:
- **OpenTelemetry OTLP/HTTP JSON export** (card 004, zero new deps): `backend/app/observability/otel.py`
  (`OTelExporter`, payload builders), `Metrics.snapshot()`, lifespan + middleware wiring in
  `main.py`, `AEGISTRACE_OTEL_*` settings; metrics (`/v1/metrics`: HTTP counters + p50/p95 gauges,
  other counters) and HTTP server spans (`/v1/traces`, W3C trace/span ids, skip health probes);
  no-op when endpoint unset; bounded buffer; background flush + shutdown flush; 12 tests
  (`test_otel.py`); `OPERATIONS.md` §8.
- **PostgreSQL PITR / WAL-archive drill** (card 006): `scripts/pg_pitr_drill.py` (PG 16 container,
  `archive_mode=on`, `pg_basebackup`, `restore_command` + `recovery_target_time` + promote,
  `verify_all_chains` + counts, manifest `aegistrace-pg-pitr-drill-v1`, cleanup); manifests
  `docs/reports/pg-pitr-drill/aegistrace-pg-pitr-20270101T142746Z.json` (agent) and
  `…T144652Z.json` (independent integrator re-run), both `ok: true`; `DISASTER_RECOVERY.md`
  procedure + caveats (base backup must predate target — PG 16.16 FATAL otherwise).
- **Co-located PostgreSQL benchmark + pool sizing** (card 009): `benchmarks/pg_colocated_bench.py`
  (API + PG16 + load client on one Docker network, fresh DB per run, cleanup);
  `docs/benchmarks/pg-colocated-2027-01-01.json` — default 10/20: 83.0 ev/s p50 1.62 s; tuned
  16/32: 86.3 ev/s p50 1.67 s; both 0 errors, chains valid; `BENCHMARK_METHODOLOGY.md` §5c.
- Verification: SQLite 199 tests; PG 16 198 passed + 1 skipped; ruff/bandit/secret scan/migration
  gate; AttackBench/DetectionBench; TS SDK 19 unit; frontend lint+build; release 0.10.0 + signed
  manifest.

Still **E/F (roadmap)**: WebAuthn/passkeys (002), SAML 2.0 + SCIM 2.0 (003), pluggable
KMS/HSM/Sigstore signer (005), live provider smoke tests (007, blocked on credentials),
independent pen test/compliance (008, external auditor), live IdP OIDC test, capacity-grade PG
benchmark, production PITR/off-host WAL archive, OTel gRPC/SDK interop, Playwright E2E local
re-run, push + remote CI + release approval.

**Counts after pass:** SQLite 199 backend tests; PostgreSQL 16 198 + 1 skipped; TS SDK 20 (19 +
1 live skipped); E2E 34/34 (last run v0.9.x); SBOM 0.10.0; migration zero drift; release manifest
signed (v0.10.0).
