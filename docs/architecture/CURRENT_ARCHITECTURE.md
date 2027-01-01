# Current Architecture — AegisTrace v0.10.1

_Status: reflects the shipped code at v0.10.1 (`backend/app/main.py: VERSION = "0.10.1"`). This
supersedes the older `ARCHITECTURE.md` (v0.9.0) for day-to-day engineering reference; ADRs live
in `docs/decisions/` and design notes in `docs/architecture/`._

## 1. System shape

AegisTrace is a modular monolith with five logical planes plus two SDKs and a Next.js console.
It ingests provenance from instrumented agent processes, builds a causal execution graph,
compares observed behaviour against a registered expected contract (baseline), runs versioned
runtime detections, propagates component compromise across the graph, and emits Ed25519-signed
evidence verifiable offline.

```
Agent process ──(POST /api/v1/events/batch)──▶ FastAPI backend ──▶ SQLite/PostgreSQL
 (Python SDK /                                   (sync or 202 queue)        │
  TypeScript SDK)                                                          ▼
        ▲                                              Next.js console (frontend/)
        │
  aegistrace-verify CLI (offline bundle/certificate/DSSE verification)
```

## 2. Planes and module map (`backend/app`)

| Plane | Modules | Responsibility |
|---|---|---|
| **Ingestion** | `collect/ingest.py`, `collect/queue.py`, `collect/worker.py`, `collect/schemas.py` | Pydantic envelope validation (`1..1000` events), control-char rejection, timestamp skew check (`AEGISTRACE_EVENT_TIMESTAMP_SKEW_SECONDS`, default 300s), `event_id` tenant-scoped idempotency, `sanitize_payload` defense-in-depth hashing/redaction, per-tenant hash-chained raw log (`evidence/chain.py`). Sync path or async `ingest_jobs` queue (`AEGISTRACE_INGEST_ASYNC=true` → 202, 503 + `Retry-After` at `AEGISTRACE_INGEST_QUEUE_MAX`). Workers claim jobs with an atomic conditional `UPDATE` (`claim_next_job`) and are safe to run as multiple processes (`python -m backend.app.collect.worker`). |
| **Causal graph** | `graph/service.py`, `domain/models.py`, `domain/enums.py` | Components (20 kinds), executions, steps, outputs, edges (`STEP` execution→component, `PRODUCED` execution→output, `DEPENDS_ON` component→component), canonical fingerprint (`sha256` over ordered `{kind,target,digest}`), baseline comparison (`sequence` / `allowed_set` / `policy_only`, digest pinning, prompt pinning, withheld-evidence checks, allow-lists, document hashes, allowed destinations). |
| **Detection** | `detect/rules.py`, `detect/engine.py` | Rules **v1.1.0 — 14 versioned rules** `AT-D001..AT-D014` (see §5). Each finding carries `severity`, `confidence`, `basis` (`observed` vs `inferred`), rule id/version, and is deduped by fingerprint. Alert-only unless tenant policy sets `enforce_detections` (with `detection_min_confidence`). Operator feedback loop (`acknowledged | false_positive | resolved | open`). |
| **Trust, policy & evidence** | `trust/engine.py`, `policy/engine.py`, `certs/service.py`, `evidence/{chain,keys,bundle,checkpoint}.py`, `impact/service.py`, `investigations/{service,ai}.py`, `maintenance/retention.py` | Severity→state decisions (`UNKNOWN ≠ TRUSTED`), compromise propagation (`all_history` or `from_compromise_time`), recovery + `RE-CERTIFIED` via `rerun_of`, blast radius (confirmed vs possible, declared-dependency hops at `0.8^hops`), certificates (in-toto Statement v1 + Ed25519 + DSSE PAE signature), signing-key registry + live rotation, evidence bundles, signed chain-head checkpoints, investigations (notes, merged timeline, deterministic report, optional AI summary), retention + erasure. |
| **Governance, identity & admin** | `governance/approvals.py`, `identity/service.py`, `core/{security,passwords,oidc,totp,ratelimit,usage,entitlements,logging,config}.py`, `reports/service.py` | Two-person approvals (8 kinds, payload-hash bound, single-use), console users (scrypt passwords), server-side sessions (`ats_…`, SHA-256 at rest, 12h default TTL), OIDC authorization-code + PKCE (RS256/ES256), TOTP MFA with replay-step guard and single-use recovery codes, per-account lockout, in-process or DB-backed rate limiting, plan entitlements (community/professional/enterprise), compliance report / inventory / CycloneDX 1.5 / usage CSV. |
| **Interface** | `main.py`, `api/{v1,security,evidence,investigations,admin,approvals,reports,users,oidc}.py`, `frontend/` | REST API v1 (OpenAPI at `/openapi.json`, Swagger at `/docs`), operational endpoints `/healthz`, `/readyz`, `/metrics` (admin key), Next.js 16 console (Ledger design system) with 17 routes under `/app/*` including `/app/graph` (Causal Provenance Explorer). |

## 3. PostgreSQL chain serialization (v0.9.1/v0.9.3)

Both the raw-event hash chain and the audit chain are per-tenant, linear, and appended inside
the caller's transaction (`evidence/chain.py`). `_locked_tenant` serializes concurrent writers:

- **PostgreSQL**: `session.flush()` first (so pending edits to org settings / plan / approval
  toggles are not discarded by the refresh), then
  `SELECT pg_advisory_xact_lock(hashtextextended(:tenant_key, 0))`, then a
  `populate_existing=True` `SELECT` of the tenant row. The advisory lock is transaction-scoped
  (released at commit/rollback) and has no foreign-key interaction — row locks on `tenants`
  deadlocked with child-table `FOR KEY SHARE` locks under concurrent async API + worker traffic
  (fixed in v0.9.1, verified at 2,400 events / 8 clients / 0 errors / 325 ev/s).
- **SQLite**: `session.flush()`, no-op `UPDATE tenants ...` to take the write lock, then
  refreshed `SELECT`. SQLite runs WAL + `busy_timeout=30000` + connect `timeout=30`.

Authorised deletions preserve verifiability: retention advances
`event_chain_floor_{seq,hash}`; erasure writes exact sequence numbers to `erasure_log` and
chain verification accepts gaps only for those sequences.

## 4. Runtime topology (`deploy/docker-compose.yml`)

| Service | Image / build | Notes |
|---|---|---|
| `postgres` | `postgres:16-alpine` | Persistent volume `pgdata`, `pg_isready` healthcheck. |
| `backend` | `deploy/Dockerfile.backend` (`python:3.13-slim`, non-root `aegis`, installs `./backend[postgres]` + SDK) | Port 8420; `AEGISTRACE_INGEST_ASYNC=true`, `AEGISTRACE_INGEST_WORKER_ENABLED=false`, `AEGISTRACE_RATE_LIMIT_BACKEND=db`, `AEGISTRACE_LOG_JSON=true`; `/readyz` healthcheck; shared `keys` volume. |
| `worker` | same image, command `python -m backend.app.collect.worker` | PID-liveness healthcheck; depends on healthy postgres + backend. |
| `frontend` | `deploy/Dockerfile.frontend` (multi-stage Node 22 Alpine, standalone output, `HOSTNAME=0.0.0.0`, npm removed from runtime, non-root `node`) | Port 3000; `AEGISTRACE_API_URL=http://backend:8420`; `/login` healthcheck. |

Local/single-host development uses SQLite (`backend/data/aegistrace.db`) with Uvicorn on port
8420 and the Next.js dev/standalone server on 3000. `.dockerignore` excludes local signing keys,
data, VCS and caches from build context.

## 5. Detections v1.1.0 (14 rules)

| Rule | Category | Basis | Default severity | Signal |
|---|---|---|---|---|
| AT-D001 | prompt_injection | inferred | high | Instruction-override patterns/flags in metadata; unexpected prompt roles; system/developer prompt drift |
| AT-D002 | tool_abuse | inferred | high | Risky tool name or risk/approval metadata outside contract |
| AT-D003 | mcp | inferred | high | MCP step missing pinned attestation; external transport flags |
| AT-D004 | supply_chain | observed | critical | Dependency/runtime digest changed vs prior execution |
| AT-D005 | model_integrity | inferred | high | Model outside allow-list, novel vs prior runs, routing flags |
| AT-D006 | data_access | inferred | medium | Retrieval target/document outside allow-list or pinned document hashes |
| AT-D007 | exfiltration | inferred | critical | Outbound step to destination outside allow-list or flagged external |
| AT-D008 | privilege | inferred | critical | Privileged operation/tool outside contract |
| AT-D009 | integration_integrity | observed | critical | Component used while marked COMPROMISED |
| AT-D010 | replay | observed | medium | Identical fingerprint repeated ≥3 times (declared reruns exempt) |
| AT-D011 | behaviour | inferred | medium | Step-count outlier, 3× consecutive identical step, novel step kind |
| AT-D012 | policy | observed | high | `policy_override` / `skip_checks` / `bypass_detection` style flags in metadata |
| AT-D013 | rerun_integrity | observed | high | Execution declares itself as its own `rerun_of` |
| AT-D014 | mcp_transport | inferred | high | MCP invoked over `http`/`sse`/`streamable_http`/`websocket` or `remote: true` outside contract |

`basis=observed` means the signal is present in recorded telemetry; `basis=inferred` means a
heuristic interpretation. Rules never read hashed content — metadata only.

## 6. Console surface (`frontend/app/app/*`)

`/app` (Overview) · `/app/executions` (+ `/app/executions/[id]` with evidence-bundle export) ·
`/app/graph` (Causal Provenance Explorer: forward/backward traversal, depth 1–10, per-hop
confidence and basis) · `/app/components` · `/app/security` (Security Centre) ·
`/app/investigations` (+ `/app/investigations/[id]`) · `/app/policies` (Policy Centre with
simulator) · `/app/evidence` (chain verify + key registry) · `/app/reports` (compliance report,
inventory, projects) · `/app/integrations` · `/app/certificates` · `/app/incidents` ·
`/app/attackbench` · `/app/admin` (org, plan, approvals, keys, users, sessions, MFA, usage,
retention, audit) · `/app/settings`.

The console talks to the backend through `frontend/app/api/backend/[...path]/route.ts`, which
allow-lists the first path segment, rejects dot segments, enforces same-origin on state-changing
methods, and forwards `GET/POST/PUT/PATCH/DELETE`.

## 7. CI (`.github/workflows/ci.yml`) — 7 jobs

| Job | What it runs |
|---|---|
| `backend` | ruff (fatal-error/undefined/unused rules), bandit medium+, `scripts/secret_scan.py`, `pytest backend/tests`, `scripts/check_migrations.py` (upgrade from v0.1 + zero drift), AttackBench, DetectionBench, baseline comparison, perf harness, SBOM generation + artifact upload |
| `sdk-ts` | `node --test` (20 tests: 19 unit + 1 env-gated live) |
| `postgres` | `postgres:16-alpine` service, `alembic upgrade head`, full backend suite with `AEGISTRACE_TEST_DATABASE_URL` |
| `dependency-audit` | `pip-audit` (informational, advisory-feed dependent) |
| `e2e` | seeds demo data, TypeScript SDK live test, Next.js lint + build + start, Playwright browser E2E |
| `frontend` | `npm ci`, lint, production build |
| `container-scan` | builds backend + frontend images, Trivy HIGH/CRITICAL with `.trivyignore`, `exit-code: "1"` |

v0.9.3 recorded all 7 remote jobs green on `main` (run `53120896605`).

## 8. SDKS and offline verification

- **Python** (`sdk/aegistrace`, `__version__ = "0.9.2"`): `init`, `@trace` (sync/async),
  `start_run`/`child_run`/`step`/`pin_prompt`, sampling, hash-by-default redaction, batched
  collector with retries/backoff, atomic JSONL spool deduped by `event_id`, bounded buffer;
  integrations for OpenAI, Anthropic, Gemini, Azure OpenAI, Bedrock, Hugging Face, LiteLLM,
  LangChain, LlamaIndex, MCP, RAG and tools (stub-verified); CLI `aegistrace-verify
  certificate|bundle|dsse`.
- **TypeScript** (`sdk-ts/`, zero-dependency ESM): `withRun`/`step`/`childRun`, hash-by-default
  parity with the Python canonical digests, batched collector with spool/retry; hand-written
  `index.d.ts` (not yet `tsc`-checked in CI; not published to npm).

## 9. Known gaps (honest)

- No host-level attestation (TEE/measured boot/eBPF); SDK telemetry is self-reported and a
  compromised client host can fabricate plausible events.
- No KMS/HSM or Sigstore keyless signing — private Ed25519 keys are PEM files on disk (0600
  best effort on Windows).
- No built-in WORM/transparency-log shipping for checkpoints (operator runs
  `scripts/anchor_checkpoints.py` against external append-only storage).
- No SAML/SCIM, WebAuthn/passkeys, per-project RBAC or refresh-token rotation. OIDC is
  stub-verified only. Per-event replay nonces not implemented.
- Live provider API integrations and live IdP flows are stub-verified only; PITR/WAL archiving
  not drilled (logical dump/restore only); PG performance not tuned beyond the default pool.
- Prometheus metrics are in-process per instance and bounded (last 512 samples per status
  class); no OpenTelemetry exporter yet.
- TOTP secrets: see `docs/security/` and `SECURITY.md` for current at-rest status; database and
  volume encryption are operator responsibilities.
- No independent penetration test, audit or certification; compliance material is readiness
  mapping only.
