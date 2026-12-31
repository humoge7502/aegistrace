# AegisTrace — Project State

_Updated: 2026-12-31 (v0.2.0). Every agent must read this file before modifying code, and update
it after completing a meaningful task._

## Current phase

**v0.2.0 — verification, detection, evidence & enterprise administration — COMPLETE (verified locally).**
Delivery report: `docs/reports/V0.2-REPORT.md`. Inventory: `IMPLEMENTATION-INVENTORY.md`.
Self-review: `V0.2-REVIEW.md`. Historical v0.1 report: `docs/FINAL-REPORT.md`.

Gates green on the build machine (2026-12-31): **104 tests**, AttackBench 14/14 + 3 benign,
DetectionBench 12/12 + 4 benign, baseline comparison, perf harness, migration gate
(upgrade from v0.1 + zero drift), ruff, bandit -ll, secret scan clean, SBOM generated,
frontend lint 0 errors + build + live SSR smoke of all console pages (against the running API).

## Architecture snapshot

- Modular monolith: FastAPI (`backend/app`), SQLAlchemy 2.0 ORM. SQLite dev/test;
  PostgreSQL production via `AEGISTRACE_DATABASE_URL`.
- Planes: SDK → ingestion (sync or queued async) → graph/baselines → detections → trust/
  policy/evidence/impact/investigations → REST v1 + Next.js console.
- Causal graph relational (`edges`: STEP, PRODUCED, DEPENDS_ON) with bounded BFS traversal
  (confidence 1.0 observed edges, 0.8/hop declared dependencies).
- Trust engine: severity→state policy (+ optional detection enforcement), propagation to
  executions/outputs/certificates/incident, recovery + re-certification (`rerun_of`).
- Certificates: Ed25519 in-toto Statement v1; signing-key registry with rotate/revoke.
- Evidence: per-tenant hash chains for raw events + audit (floor anchor for retention,
  erasure_log for erasure gaps); signed evidence bundles; offline `aegistrace-verify` CLI.
- Detection engine: `detect/rules.py` (AT-D001..D012, RULES_VERSION 1.0.0) + `engine.py`
  (context, dedupe, persistence); alert-only unless policy `enforce_detections`.
- SDK: `aegistrace` 0.2.0 — event envelope v2, async, child runs, sampling, retries/spool,
  integrations (OpenAI, Anthropic, Gemini, Azure, Bedrock, HF, LiteLLM, LangChain,
  LlamaIndex, MCP, RAG, tools), `aegistrace-verify`.
- Frontend: Next.js console (Ledger design system): Overview, Executions, Components,
  Security Centre, Investigations (+detail), Policy Centre, Evidence Centre, Certificates,
  Incidents, AttackBench, Administration. Proxy allow-list in `frontend/app/api/backend/[...path]/route.ts`.

## Decisions log

v0.1: `docs/decisions/ADR-index.md` (ADR-001..006). v0.2 design notes are captured in
`ARCHITECTURE.md` and code docstrings (no new ADR files yet — add ADRs for: hash-chain
model, bundle format, detection rule contract, queue semantics when those change).

## Known bugs / open questions

- OPEN Q-1: Docker compose stack not run in the build environment (no daemon) — verify first.
- OPEN Q-2: PostgreSQL runtime/load not exercised (tests run on SQLite only).
- OPEN Q-3: Live provider smoke tests not run (no credentials); integrations stub-verified.
- OPEN Q-4: Remote GitHub Actions run not executed in this session (workflow + gates run
  locally). Push a branch and watch CI.
- OPEN Q-5: Patent counsel review required before any IP filing (unchanged).
- OPEN Q-6: External adversarial review of AttackBench/DetectionBench fixtures required
  before citing detection performance externally.

## Deferred work

- Multi-language SDKs (TypeScript next).
- SSO/OIDC + per-user accounts; KMS/HSM signer; Sigstore keyless; WORM anchoring.
- Host-level runtime agent (eBPF / TEE measured boot).
- Distributed rate limiting; per-event replay nonces; OTel export.
- Neo4j/graph DB (only if relational proven insufficient — ADR-002); Kafka/Redpanda (only at
  measured volume — ADR-001).

## How to continue (for the next agent)

1. Read `docs/reports/V0.2-REPORT.md` §7 (unverified) and §16 (recommended next steps).
2. Re-run gates: `make check` (or the individual commands in `CONTRIBUTING.md`).
3. Keep the claims discipline: update `IMPLEMENTATION-INVENTORY.md` categories and add tests
   with every change; never mark something verified without a command + result.
