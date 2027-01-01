# AegisTrace — Agent Kanban Control Pane

_Updated: 2027-01-01 (v0.10 orchestration pass 1) · Integrator: coordinator (current session) · Source of truth: `.ecc/agent-kanban.json` and `.ecc/project-state.md`_

## Active Work Items

| Card | Title | Owner | State | Branch | Merge gate | Handoff |
|---|---|---|---|---|---|---|
| 001 | v0.9.3 TOTP at-rest encryption + SDK tests + docs | swarm (sec/sdk/docs) + coordinator | **merged** | `main` | 187 tests, PG suite, scanners, CI 7/7 green | `.ecc/project-state.md` |
| 002 | WebAuthn / passkeys second factor | security-lane (next cycle) | backlog (L) | — | tests + scanners + CI | `ROADMAP.md` |
| 003 | SAML 2.0 + SCIM 2.0 lifecycle | identity-lane (next cycle) | backlog (L) | — | tests + security review + CI | `ROADMAP.md` |
| 004 | OpenTelemetry OTLP export | **otel-work** (subagent) | **running** | `team/v0.10-orchestration` | `test_otel.py` + full suite + ruff/bandit | `.ecc/handoffs/card-004-result.md` |
| 005 | Pluggable signer: KMS / HSM / Sigstore | evidence-lane (next cycle) | backlog (M-L) | — | crypto tests + security review | `ROADMAP.md` |
| 006 | PostgreSQL PITR / WAL-archive drill | **pg-pitr-work** (subagent) | **running** | `team/v0.10-orchestration` | drill manifest ok=true on local PG 16 | `.ecc/handoffs/card-006-result.md` |
| 007 | Live provider smoke tests | unassigned | **blocked** | — | sandbox credentials | `INTEGRATIONS.md` |
| 008 | Independent pen test / compliance | external auditor | **blocked** | — | external auditor sign-off | `docs/security/V0.9-SECURITY-REVIEW.md` |
| 009 | Tuned co-located PostgreSQL benchmark | **pg-perf-work** (subagent) | **running** | `team/v0.10-orchestration` | 2,400-event probe 0 errors, chains valid, two pool configs, results JSON | `.ecc/handoffs/card-009-result.md` |

## Board State Summary
- **Merged**: 1 (card 001, v0.9.3)
- **Running**: 3 (cards 004, 006, 009 — pass `v0.10-pass-1`, branch `team/v0.10-orchestration` off `main@1d89885`)
- **Review**: 0 · **Ready**: 0 · **Backlog**: 3 (002, 003, 005) · **Blocked**: 2 (007, 008 — external dependency)
- **WIP limit**: 3 (one owner per card; disjoint file ownership; single worktree; agents never commit — integrator merges)

## Blocker Register

| Card | Owner | Blocker | Unblock action |
|---|---|---|---|
| 007 | unassigned | No live AI provider credentials | Founder provisions sandbox keys (env-gated, never committed) |
| 008 | external auditor | Requires paid external engagement | Founder approves audit procurement |

## Pass 1 contracts (pre-dispatch)
- Card 004 contract: `.ecc/handoffs/card-004.md` — scope: `backend/app/observability/*` (new), `core/metrics.py` (snapshot accessor only), `main.py` (lifespan + middleware span hook), `tests/test_otel.py` (new), `OPERATIONS.md` (append only). Integrator pre-added `otel_endpoint`, `otel_service_name`, `otel_export_interval_seconds`, `otel_headers`, `otel_max_buffer` to `core/config.py`.
- Card 006 contract: `.ecc/handoffs/card-006.md` — scope: `scripts/pg_pitr_drill.py` (new), `DISASTER_RECOVERY.md`, `docs/reports/pg-pitr-drill/*`. Docker container prefix `aegis-pitr-`, port 55440; other containers are off-limits.
- Card 009 contract: `.ecc/handoffs/card-009.md` — scope: `benchmarks/pg_colocated_bench.py` (new), optional `benchmarks/pg_colocated_compose.yml`, `docs/benchmarks/pg-colocated-*.json`, `BENCHMARK_METHODOLOGY.md` (append). Docker prefix `aegis-bench-`; pool knobs already exist in `core/db.py` (`AEGISTRACE_DB_POOL_SIZE`, `AEGISTRACE_DB_MAX_OVERFLOW`, ...).

## Evidence Links
- CI run `53133386839` (v0.9.3 code + PG fix): 7/7 green — https://github.com/humoge7502/aegistrace/actions/runs/53133386839
- CI run `53135161741` (re-signed manifest): 7/7 green — https://github.com/humoge7502/aegistrace/actions/runs/53135161741
- Release `v0.9.3` (Latest, signed in-toto/DSSE manifest + SBOM) — https://github.com/humoge7502/aegistrace/releases/tag/v0.9.3
- Security self-review: `docs/security/V0.9-SECURITY-REVIEW.md`
- Project Factory state: `.ecc/project-state.md`
- v0.10 pass artefacts: `.ecc/handoffs/card-00{4,6,9}-result.md` (after completion)

## Orchestration Notes
- Pass 0 (v0.9.3): native swarm (`docs-work`, `sec-work`, `sdk-work`) with disjoint file ownership; `sdk-work` token-limit failure recovered by coordinator.
- Pass 1 (v0.10): branch `team/v0.10-orchestration`; three parallel subagents (`otel-work`, `pg-pitr-work`, `pg-perf-work`) spawned with contract files + inline context; disjoint file ownership; agents produce code/tests/evidence and a result handoff, they do not commit; integrator reviews diffs, runs full gates (SQLite + PG where relevant + TS SDK + frontend build), merges deliberately into `main`, bumps version, writes release manifest, updates this pane.
- No overlapping writes: `core/config.py` is integrator-owned (fields pre-added); no two cards share a file in this pass.
- Reusable pattern candidates: (1) "PostgreSQL dual-backend validation gate" (from pass 0), (2) "pre-add shared config fields at dispatch so parallel cards never edit the same file" (this pass), (3) "card contract file + result handoff file under `.ecc/handoffs/`".
