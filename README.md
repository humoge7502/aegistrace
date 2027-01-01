# AegisTrace

**Continuous AI Execution Attestation, Runtime Threat Detection & Verifiable Evidence**

AegisTrace answers, with evidence, the questions that matter when an AI system produces an
output: *Which model, prompts, retrieved documents, tools, MCP servers and dependencies
influenced it? Did the execution follow the approved path? Was a component compromised — and
which historical outputs did it affect? Can an auditor verify the record independently?*

It ingests machine-readable provenance from a Python SDK, builds a causal execution graph,
compares **observed** execution against a registered **expected** contract, runs versioned
runtime detection rules, propagates compromise to affected outputs and certificates, and
issues Ed25519-signed, independently verifiable evidence.

---

## What's in v0.10 (added on top of v0.9.3)

| Area | Capability |
|---|---|
| **OpenTelemetry export** | Opt-in OTLP/HTTP JSON exporter (zero new deps): HTTP server spans (`/v1/traces`) + metrics (`/v1/metrics`: HTTP counters + p50/p95 gauges); no-op when `AEGISTRACE_OTEL_ENDPOINT` unset; bounded buffer, background flush, `OPERATIONS.md` §8 |
| **PostgreSQL PITR drill** | `scripts/pg_pitr_drill.py`: WAL archiving + `pg_basebackup` + restore-to-time + promote on PG 16, verifies chains + pre-target counts; manifest `ok: true` (agent run + independent integrator re-run); procedure in `DISASTER_RECOVERY.md` |
| **Co-located PG benchmark** | `benchmarks/pg_colocated_bench.py`: API + PG 16 + load client on one Docker network; default vs tuned pool both 0 errors, chains valid, 83.0 vs 86.3 ev/s (pool tuning within noise — documented honestly) |
| **Orchestration** | Team pass with agent Kanban: `.ecc/agent-kanban.json` + `.ecc/AGENT_KANBAN.md` control pane, card contracts + result handoffs in `.ecc/handoffs/` |

## What's in v0.9.1 (added on top of v0.9)

| Area | Capability |
|---|---|
| **PostgreSQL deadlock fix** | `pg_advisory_xact_lock` serialises chain appends per tenant instead of FK-conflicting `tenants` row locks; verified with 2,400 events on async PG stack (0 errors, chains valid) |
| **Docker Compose validated** | Full stack (`postgres`, `backend`, `worker`, `frontend`) runs healthy; Playwright E2E passes against it |
| **Container hardening** | `.dockerignore` excludes local signing keys/data; backend image installs `[postgres]` extra; frontend drops npm & upgrades Alpine; Trivy HIGH/CRITICAL clean |
| **Frontend fixes** | UTC `fmtDate` (fixes React hydration mismatch), AttackBench results bundled, deps upgraded (Next 16.4.5, sharp 0.35.6, ...) |
| **Scanners** | Semgrep clean, gitleaks clean (`.gitleaks.toml`), pip-audit clean, `.trivyignore` justified |

## What's in v0.9 (added on top of v0.8)

| Area | Capability |
|---|---|
| **Rate limiter fix** | Bounded LRU-ish eviction instead of clearing all buckets at capacity (closes a DoS bypass) |
| **Signing-key live sync** | Key rotation immediately updates in-memory signer + startup resolves active registry key |
| **Observability** | `/readyz` checks DB + signing key; `/metrics` adds HTTP counters, bounded p50/p95 latency, queue depth, pending approvals |
| **Detections v1.1** | 14 rules: AT-D013 self-referential rerun claim, AT-D014 remote MCP transport outside contract |
| **Provenance Explorer** | `/app/graph` — forward/reverse causal traversal with per-hop confidence and basis |
| **Evidence** | `/api/v1/evidence/chain/verify-full`, evidence-bundle download from execution detail, CSP/Permissions-Policy/HSTS headers |
| **SDK robustness** | Python collector dedupes by `event_id`, atomic spool writes, single-store failure handling |
| **Deployment** | Fixed Docker frontend standalone build; compose adds worker + healthchecks |

## What's in v0.8 (added on top of v0.7)

| Area | Capability |
|---|---|
| **PostgreSQL 16 validated** | Full backend suite on PostgreSQL (150 passed + 1 SQLite-only skip), `alembic upgrade head` from base on PG, CI `postgres` job |
| **PG concurrency + load** | 8 concurrent writers × 2,400 events on PG: 0 errors, raw + audit chains valid (`docs/benchmarks/load-results-postgres.json`; round-trip-bound 88 ev/s — not a tuned benchmark) |
| **PG restore drill** | `scripts/pg_restore_drill.py`: pg_dump → restore into sibling DB → row-count compare + chain verify → manifest (`docs/reports/pg-drill/`, `ok: true`) |
| **Fix** | NUL/control characters in event ids now 422 (was a 500 on PostgreSQL); plain `postgresql://` URLs routed to psycopg v3; `pool_pre_ping` on PG |

## What's in v0.7 (added on top of v0.6)

| Area | Capability |
|---|---|
| **TypeScript / Node SDK** | Zero-dependency ESM SDK (`sdk-ts/`, `@aegistrace/sdk`): `withRun`/`step`/`childRun`, schema-v2 events, hash-by-default digest parity with Python, batched collector with retries, spool, bounded buffer, `index.d.ts` |
| **Verification** | 20 Node tests (19 unit + live integration against a real backend); CI `sdk-ts` job + live step in e2e; examples for OpenAI Node / LangChain.js / Vercel AI (patterns, not live-tested) |

## What's in v0.6 (added on top of v0.5)

| Area | Capability |
|---|---|
| **Chain concurrency fix** | Concurrent ingestion no longer corrupts the hash chains — found by a new load probe (2,400 events, 8 clients); tenant write lock before head read; SQLite WAL + busy timeout; regression test |
| **External anchoring** | Signed chain-head checkpoints (`GET /api/v1/evidence/chain/checkpoint`, DSSE in-toto statement) + `scripts/anchor_checkpoints.py` capture/verify with monotonic sequence checks |
| **MFA gaps closed** | Admin reset-MFA (approval-guarded, audited), TOTP replay prevention, console "reset MFA" button |
| **Reporting ops** | `scripts/compliance_report.py` — cron-friendly compliance report (offline DB or API, JSON/markdown) |
| **Load validation** | `benchmarks/load_test.py` + recorded results (`docs/benchmarks/load-results.json`): 2,400 events, 0 errors, chains valid, 376 ev/s on SQLite |

## What's in v0.5 (added on top of v0.4)

| Area | Capability |
|---|---|
| **MFA** | TOTP two-factor for console users (enroll → `otpauth://` URI → activate → 8 single-use recovery codes); password login prompts for the code; disable with password; audited |
| **Brute-force protection** | Per-account lockout (8 failures → 15 min) without a lockout oracle; shared login limiter honours the `db` backend |
| **Data lifecycle** | Retention purges long-expired console sessions and expired OIDC state rows |
| **Console** | "My security" two-factor panel in Administration; login TOTP/recovery prompt; fixed missing proxy `DELETE` (session revoke now works from the UI); same-origin check on state-changing console routes |

## What's in v0.4 (added on top of v0.3)

| Area | Capability |
|---|---|
| **Human identity** | Console users with scrypt-hashed passwords, server-side sessions (`ats_…`, expiring, revocable), login/logout, admin reset, self-service password change |
| **SSO** | OIDC authorization-code + PKCE (RS256/ES256 verification without a JWT dependency), state/nonce, domain allow-list, JIT provisioning; Enterprise `sso` entitlement enforced |
| **Console** | Login tabs (API key / Email + password) + SSO button; Team & Sessions management in Administration |
| **Execution Explorer** | Server-side filters: agent_ref, trust_state, status, environment, project |
| **Projects & environments** | `GET /api/v1/projects` aggregation + Reports page card |

## What's in v0.3 (added on top of v0.2)

| Area | Capability |
|---|---|
| **Governance** | Two-person approvals for erasure, key revoke/rotate, signing-key rotate/revoke, policy updates and retention enforcement (202 + approval id → different admin decides → single-use consume) |
| **Reporting** | Compliance report (JSON + markdown, gated to Professional/Enterprise), AI-component inventory, CycloneDX 1.5 ML-BOM export, usage CSV |
| **Standards** | DSSE envelopes for certificates and evidence bundles (`aegistrace-verify dsse`), signed release manifest (in-toto + DSSE) |
| **AI-assisted investigation** | Optional OpenAI-compatible summary of the deterministic report — disabled by default, labelled AI-generated, tenant-scoped, audited |
| **Scale & observability** | Shared DB rate-limit backend for multi-instance deployments, W3C traceparent + request-id headers, structured JSON logging |
| **Resilience** | `scripts/backup_restore.py` (SQLite hot backup, manifest digests, restore, `--verify-chains`) with an automated restore drill |
| **Console** | Reports & inventory page, Integrations page (honest verification status + agent health), approvals/plan controls in Administration |

## What's in v0.2

| Area | Capability |
|---|---|
| **Provenance** | SDK events (execution, steps, prompts, outputs, component observations, dependencies), hash-chained raw log per tenant |
| **Expected vs observed** | Baselines: sequence / allowed-set / policy-only, pinned component digests, prompt hashes, allowed destinations & documents; withheld evidence is a deviation |
| **Trust** | Explainable severity→state decisions (UNKNOWN ≠ TRUSTED), quarantine, recovery, re-certification (`rerun_of`), compromise propagation, incidents |
| **Detection** | 12 versioned rules (prompt-injection indicators, tool misuse, suspicious MCP, dependency substitution, model routing, data access, exfiltration, privilege, compromised integration, replay, behaviour deviation, policy bypass) with confidence + basis, feedback loop, optional enforcement |
| **Blast radius** | Confirmed vs possible exposure, declared-dependency traversal with per-hop confidence, exposure window, affected outputs/users, remediation; forward/backward graph traversal, lineage |
| **Investigations** | Cases, notes, merged timeline, deterministic generated reports |
| **Evidence** | Ed25519 in-toto certificates, signing-key registry (rotate/revoke), per-tenant hash chains for events + audit, signed evidence bundles, offline `aegistrace-verify` CLI |
| **Enterprise** | Tenant isolation, 4-role RBAC, API-key lifecycle (expiry/rotate/revoke), org settings, policy revisions + simulator, usage metering, plan entitlements, retention + erasure workflows, audit chain |
| **Ingestion** | Sync or queued async (202 jobs, backpressure, standalone workers), event_id idempotency, timestamp validation, per-event error isolation |
| **SDK** | `@trace` sync/async, steps, child runs, sampling, retries/backoff, spool; OpenAI, Anthropic, Gemini, Azure OpenAI, Bedrock, Hugging Face, LiteLLM, LangChain, LlamaIndex, MCP, RAG, tools |
| **Console** | Overview, Executions/graph, Components, Security Centre, Investigations, Policy Centre, Evidence Centre, Certificates, Incidents, AttackBench, Administration |

## Quickstart

```bash
python -m venv .venv && source .venv/Scripts/activate   # Linux/macOS: .venv/bin/activate
pip install -e ./backend -e ./sdk pytest

uvicorn backend.app.main:app --port 8420                 # prints a bootstrap admin key once
python demo/killer_demo.py                               # reproducible end-to-end demo
python examples/simple_llm.py                            # runnable SDK examples (no server)
pytest backend/tests -q                                  # 104 tests
```

Console: `cd frontend && npm ci && npm run build && npm start` (set `AEGISTRACE_API_URL`).

Postgres / Docker: see `DEPLOYMENT.md`. Configuration: `.env.example`.

## Repository layout

| Path | Contents |
|---|---|
| `backend/` | FastAPI service (ingestion, graph, detection, trust, evidence, impact, investigations, admin) + Alembic migrations + tests |
| `sdk/` | `aegistrace` Python SDK + integrations + `aegistrace-verify` offline CLI |
| `frontend/` | Next.js console (Ledger design system) |
| `benchmarks/` | AttackBench (14+3), DetectionBench (12+4), baseline comparison, perf harness |
| `demo/` | Reproducible killer demo (trusted → compromise → blast radius → recovery) |
| `examples/` | Six runnable examples: simple LLM, RAG, tool agent, multi-agent, MCP, enterprise |
| `scripts/` | migration gate, SBOM generator, secret scan |
| `docs/` | Architecture, decisions, research, compliance, business packs, state, reports |

## Documentation

- Start here: `ARCHITECTURE.md` · `SECURITY.md` · `THREAT_MODEL.md`
- Product & architecture (v0.9.2): `docs/product/PRD.md` · `docs/product/USER_STORIES.md` · `docs/architecture/CURRENT_ARCHITECTURE.md`
- Security, compliance & business: `docs/business/SECURITY_BRIEF.md` · `docs/compliance/GDPR_DPDP_SOC2_ISO.md` · `docs/business/CUSTOMER_ONBOARDING_PACK.md` · `docs/operations/DASHBOARDS_ALERTS.md`
- Developers: `SDK_GUIDE.md` · `API_REFERENCE.md` · `INTEGRATIONS.md` · `CONTRIBUTING.md` · `CHANGELOG.md`
- Operators: `DEPLOYMENT.md` · `OPERATIONS.md` · `DATA_RETENTION.md` · `PRIVACY.md` · `INCIDENT_RESPONSE.md` · `DISASTER_RECOVERY.md`
- Evidence & benchmarks: `BENCHMARK_METHODOLOGY.md` · `ATTACKBENCH.md` · `docs/benchmarks/`
- Commercial: `PRODUCT_STRATEGY.md` · `ENTERPRISE_GUIDE.md` · `COMMERCIAL_EDITION.md` · `docs/business/` · `docs/compliance/`
- Status: `docs/reports/V0.10-REPORT.md` · `docs/reports/V0.9-REPORT.md` · `docs/agent-state/IMPLEMENTATION-INVENTORY.md`

## Honest status (v0.10.0)

**Verified in this repository:** **199 backend tests passing on SQLite** (187 v0.9.3 + 12
OpenTelemetry tests) and on **PostgreSQL 16** (full suite, local Docker; 1 SQLite-only
backup test skipped), TOTP at-rest encryption + SDK integration tests (v0.9.3), AttackBench
14/14 + 3 benign controls, DetectionBench 14/14 + 4 benign controls, migration upgrade from
v0.1 with zero drift, ruff / bandit (medium+) / secret scan clean, SBOM 0.10.0, offline
bundle/DSSE verification via CLI, Python SDK + TypeScript SDK tests (20/20: 19 unit + 1 live
skipped), frontend lint + production build, Playwright E2E against the live stack (34/34,
v0.9.1/v0.9.3), **PostgreSQL PITR drill** (`scripts/pg_pitr_drill.py`, manifest ok=true;
agent run + independent re-run) and **co-located PostgreSQL probe** (2,400 events, 0 errors,
chains valid for two pool configs — 83–86 ev/s, a consistency signal, not a capacity
benchmark). Full v0.10 specifics: `docs/reports/V0.10-REPORT.md`; v0.9.3:
`docs/reports/V0.9-REPORT.md`; v0.8: `docs/reports/V0.8-REPORT.md`.

**Not verified / not present:** OIDC against a real IdP (local stub only), live provider API
calls (stub-verified only), tuned capacity-grade PostgreSQL benchmark (co-located probe is
same-VM Docker Desktop, single uvicorn worker), production PITR on durable/off-host WAL
archive or managed PG (local single-node drill only), WebAuthn/passkeys, SAML/SCIM, pluggable
KMS/HSM/Sigstore signer, independent penetration test or certification, host-level TEE
attestation, production deployment. CI workflows for these gates are written; this pass was
committed locally — push/CI run is pending.
See `docs/reports/V0.10-REPORT.md` §5 for the complete open list.

## License

MIT — see [LICENSE](LICENSE).
