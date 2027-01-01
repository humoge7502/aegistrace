# Task Board — AegisTrace

IDs: AT-###. Status: todo | doing | done | blocked. Evidence is required for `done`.

| ID | Title | Owner role | Depends | Status | Evidence |
|---|---|---|---|---|---|
| AT-001 | Repo scaffold, state docs, ADRs | Architect | — | done | this repo, docs/decisions |
| AT-002 | Ecosystem/standards/prior-art research docs | Research | — | doing | docs/research/* (agent running) |
| AT-003 | ACM VIT design research + original design system | UI/UX | — | done | docs/design/*.md |
| AT-010 | Domain model + enums + migrations | Backend | AT-001 | done | backend/app/domain |
| AT-011 | Event ingestion + redaction (collector) | Backend | AT-010 | done | backend/app/collect |
| AT-012 | Causal graph builder + expected/observed deviation detection | Provenance | AT-011 | done | backend/app/graph |
| AT-013 | Trust engine: states + propagation + evidence chains | Trust | AT-012 | done | backend/app/trust |
| AT-014 | Policy engine (block/quarantine/invalidate/approve) | Policy | AT-013 | done | backend/app/policy |
| AT-015 | AI Trust Certificates: issue/verify/revoke (Ed25519, in-toto layout) | Certs | AT-013 | done | backend/app/certs |
| AT-016 | REST API v1 + auth/RBAC + tenancy + audit + rate limit | Backend | AT-011..015 | done | backend/app/api |
| AT-020 | Python SDK: @trace, steps, redaction, HTTP+embedded transports | SDK | AT-011 | done | sdk/aegistrace |
| AT-021 | SDK integrations: OpenAI, Anthropic, MCP, RAG, tools | SDK | AT-020 | done | sdk/aegistrace/integrations |
| AT-030 | Test suite: unit/integration/security/E2E | QA | AT-016,AT-020 | done | backend/tests |
| AT-040 | Killer demo (definitive experiment, reproducible) | Runtime | AT-016 | done | demo/killer_demo.py |
| AT-041 | AttackBench: 14 attack scenarios + metrics | Red team | AT-012,AT-013 | done | benchmarks/attackbench |
| AT-042 | Baseline comparison (SBOM-only, attestation-only, provenance-only) | Benchmark | AT-041 | done | benchmarks/baseline_comparison.py |
| AT-050 | Frontend: landing, login, overview, executions, graph, incidents, certificates, AttackBench | Frontend | AT-016 | done | frontend/ + docs/ui-screens (judge 9/9) |
| AT-060 | Docker/compose + CI workflow | DevOps | AT-016 | done | deploy/ (run verified locally where daemon allows) |
| AT-070 | Research docs integration + FINAL-REPORT.md | Research | AT-002, all | done | docs/FINAL-REPORT.md |
| AT-080 | Final audit (arch/security/QA/UX/red-team self-critique) | All | AT-070 | done | docs/agent-state/AUDIT-FINDINGS.md (21 findings; HIGH+MED fixed) |

## v0.2.0 — verification, detection, evidence & enterprise (2026-12-31)

| ID | Task | Owner | Depends | Status | Evidence |
|---|---|---|---|---|---|
| AT-100 | Detection engine: 12 versioned rules, confidence/basis, dedupe, feedback, policy enforcement | Security | AT-012 | done | backend/app/detect, tests, DetectionBench 12+4 |
| AT-101 | Blast radius + traversal + lineage + investigation workspace | Provenance | AT-013 | done | backend/app/impact, backend/app/investigations, tests |
| AT-102 | Hash chains (raw events, audit) + signing-key registry + evidence bundles + offline CLI | Evidence | AT-015 | done | backend/app/evidence, sdk/aegistrace/verify.py, tests |
| AT-103 | Enterprise admin: API-key lifecycle, org settings, entitlements, policy revisions/simulator, usage, retention/erasure | Backend | AT-016 | done | backend/app/api/{admin,evidence,investigations,security,common}.py, tests |
| AT-104 | Ingestion v2: idempotency, timestamp validation, error isolation, async queue + worker, dependencies | Backend | AT-011 | done | backend/app/collect/{queue,worker}.py, tests |
| AT-105 | SDK v0.2: async, child runs, sampling, retries/spool, 7 new integrations, canonical hash fix | SDK | AT-020 | done | sdk/aegistrace, tests |
| AT-106 | Console: Security Centre, Policy Centre, Investigations, Evidence Centre, Administration, overview tiles | Frontend | AT-103 | done | frontend/app/app/*, components, SSR smoke |
| AT-107 | Migration d813ad131de1 + drift gate script | Backend | AT-010 | done | scripts/check_migrations.py |
| AT-108 | CI: migration gate, DetectionBench, bandit, secret scan, SBOM, pip-audit (info) | DevOps | AT-100..107 | done (workflow; remote run pending) | .github/workflows/ci.yml |
| AT-109 | Examples (6 runnable) + test | DX | AT-105 | done | examples/, test_examples.py |
| AT-110 | 22 root docs + compliance/business packs + Makefile + .env.example | Docs | all | done | root *.md, docs/compliance, docs/business |
| AT-111 | Final report + self-review + state updates | Docs | AT-110 | done | docs/reports/V0.2-REPORT.md, V0.2-REVIEW.md |
| AT-112 | Playwright browser E2E (login, 11 pages, detection triage, investigation+note) + CI job | QA | AT-106 | done (17/17 local; CI job added) | frontend/tests/e2e.mjs, ci.yml e2e job |

## v0.3.0 — governance, reporting, DSSE, hardening (2026-12-31)

| ID | Task | Owner | Depends | Status | Evidence |
|---|---|---|---|---|---|
| AT-120 | Two-person approvals (5 guarded action kinds, 202→decide→consume, audit) + console queue | Governance | AT-103 | done | governance/approvals.py, api/approvals.py, test_governance.py |
| AT-121 | Plan switch hook + compliance_reports entitlement gating | Backend | AT-103 | done | POST /admin/plan, test_reports.py |
| AT-122 | Compliance report (json+md), inventory, CycloneDX 1.5 ML-BOM, usage CSV | Reporting | AT-103 | done | reports/service.py, api/reports.py, test_reports.py |
| AT-123 | DSSE envelopes (certs, bundles), SDK + CLI verify, release manifest signing | Evidence | AT-102 | done | core/crypto.py dsse_*, sdk verify, sign_release.py, test_platform.py, test_release_manifest.py |
| AT-124 | Optional AI-assisted investigation summary (opt-in, grounded, labelled) | AI | AT-101 | done | investigations/ai.py, api/investigations.py, test_ai_summary.py |
| AT-125 | Shared DB rate limiter; traceparent/request-id; structured + JSON logging | Platform | AT-016 | done | core/ratelimit.py, core/logging.py, main.py middleware, test_platform.py |
| AT-126 | Backup/restore/verify tool + automated SQLite restore drill | Resilience | AT-102 | done | scripts/backup_restore.py, test_backup_restore.py |
| AT-127 | Hardening test batch (malformed / traversal / role matrix) | Security | AT-030 | done | test_hardening.py |
| AT-128 | Console: Reports & inventory, Integrations, Admin approvals/plan, AI summary section; E2E 19/19 | Frontend | AT-120..124 | done | frontend/app/app/{reports,integrations}, admin/investigation components, e2e.mjs |

## v0.4.0 — identity: users, sessions, OIDC SSO, explorer filters (2026-12-31)

| ID | Task | Owner | Depends | Status | Evidence |
|---|---|---|---|---|---|
| AT-130 | Console users + scrypt passwords + admin lifecycle + guards | Identity | AT-030 | done | identity/service.py, core/passwords.py, api/users.py, test_identity.py |
| AT-131 | Server-side sessions (ats_ tokens, expiry, revoke, logout, password change) | Identity | AT-130 | done | api/users.py, deps.py, test_identity.py |
| AT-132 | OIDC SSO (auth code + PKCE, RS256/ES256 verify, JIT, Enterprise gating) | Identity | AT-130, AT-121 | done | core/oidc.py, api/oidc.py, test_oidc.py |
| AT-133 | Console login tabs + SSO button + OIDC callback routes + logout revocation | Frontend | AT-131, AT-132 | done | LoginForm.tsx, app/api/{session,logout,oidc}, e2e 26/26 |
| AT-134 | Admin Team & Sessions UI | Frontend | AT-130 | done | AdminClient.tsx, admin/page.tsx |
| AT-135 | Execution Explorer filters + `GET /api/v1/projects` + Reports card | Backend+Frontend | AT-103 | done | executions/page.tsx, reports/service.py, test_reports.py |

## v0.5.0 — MFA, lockout, identity retention, proxy fix (2026-12-31)

| ID | Task | Owner | Depends | Status | Evidence |
|---|---|---|---|---|---|
| AT-140 | TOTP MFA (enroll/activate/disable, recovery codes, login challenge) | Identity | AT-131 | done | core/totp.py, api/users.py, test_mfa.py |
| AT-141 | Per-account lockout + shared (db) login limiter | Identity | AT-131 | done | identity/service.py, api/deps.py login_rate_ok, test_mfa.py |
| AT-142 | Retention cleanup for expired sessions + OIDC states | Platform | AT-126 | done | maintenance/retention.py, test_mfa.py |
| AT-143 | Console: My-security MFA panel + login TOTP prompt + proxy DELETE fix + Origin check | Frontend | AT-140 | done | AdminClient.tsx, LoginForm.tsx, lib/origin.ts, route.ts, e2e 34/34 |
| AT-144 | Admin password reset lifts lockout | Identity | AT-141 | done | api/users.py reset_password, test_mfa.py |

## v0.6.0 — chain concurrency fix, checkpoints, MFA gaps, load probe (2026-12-31)

| ID | Task | Owner | Depends | Status | Evidence |
|---|---|---|---|---|---|
| AT-150 | Fix concurrent chain corruption (tenant write lock before head read) + WAL pragmas | Evidence | — | done | evidence/chain.py, core/db.py, test_concurrency.py, load probe 2,400 events valid |
| AT-151 | Signed chain-head checkpoints + anchor capture/verify script | Evidence | AT-150 | done | evidence/checkpoint.py, api/evidence.py, scripts/anchor_checkpoints.py, test_checkpoints.py |
| AT-152 | Admin reset-MFA (approval-guarded) + TOTP replay prevention + console button | Identity | AT-140 | done | api/users.py, governance/approvals.py, migration 854c7eeb501f, test_mfa.py |
| AT-153 | Compliance report CLI + concurrent load probe harness | Platform | AT-150 | done | scripts/compliance_report.py, benchmarks/load_test.py, docs/benchmarks/load-results.json |

## v0.7.0 — TypeScript / Node SDK (2026-12-31)

| ID | Task | Owner | Depends | Status | Evidence |
|---|---|---|---|---|---|
| AT-160 | TS SDK core (redaction parity, collector, run/step/child/flush) + types | SDK | — | done | sdk-ts/{index.js,index.d.ts,src/*}, 19 unit tests |
| AT-161 | TS SDK live integration test + CI job + live step in e2e job | SDK/CI | AT-160 | done | sdk-ts/test/live.test.mjs (20/20 local), .github/workflows/ci.yml |
| AT-162 | Examples (quickstart runnable; OpenAI Node/LangChain.js/Vercel AI patterns) + docs | Docs | AT-160 | done | sdk-ts/examples/*, sdk-ts/README.md, SDK_GUIDE §9, INTEGRATIONS.md |
| AT-163 | Console Integrations catalogue + version 0.7.0 bump | Frontend | AT-160 | done | frontend/lib/integrations.ts, versions |

## v0.8.0 — PostgreSQL 16 validation (2026-12-31)

| ID | Task | Owner | Depends | Status | Evidence |
|---|---|---|---|---|---|
| AT-170 | PG test mode (`AEGISTRACE_TEST_DATABASE_URL`, fresh schema per test) + fix PG failures (control chars, backup skip, CLI test URL) | Platform | — | done | conftest.py, collect/schemas.py, docs/reports/V0.8-REPORT.md |
| AT-171 | PG migrations + concurrent load probe | Platform | AT-170 | done | alembic on PG 16, docs/benchmarks/load-results-postgres.json (2,400 events, chains valid) |
| AT-172 | PG restore drill script + local drill | Platform | AT-170 | done | scripts/pg_restore_drill.py, docs/reports/pg-drill/ manifest (ok: true) |
| AT-173 | Engine PG config (URL normalisation, pool_pre_ping) + CI postgres job + docs | Platform/CI | AT-170 | done | core/db.py, .github/workflows/ci.yml, DEPLOYMENT/DISASTER_RECOVERY/OPERATIONS |

## v0.10.0 — team-orchestration pass 1: OTel, PG PITR drill, co-located PG probe (2027-01-01)

> Live board: `.ecc/agent-kanban.json` + `.ecc/AGENT_KANBAN.md`; card contracts/results in `.ecc/handoffs/`.

| ID | Task | Owner | Depends | Status | Evidence |
|---|---|---|---|---|---|
| AT-180 | OpenTelemetry OTLP/HTTP JSON export (metrics + HTTP spans, opt-in, zero deps) | otel-work (subagent) | — | merged | backend/app/observability/otel.py, tests/test_otel.py (12), OPERATIONS.md §8, handoff card-004-result.md |
| AT-181 | PostgreSQL PITR / WAL-archive restore drill script + procedure | pg-pitr-work (subagent) | — | merged | scripts/pg_pitr_drill.py, docs/reports/pg-pitr-drill/*.json (ok=true ×2), DISASTER_RECOVERY.md |
| AT-182 | Co-located PostgreSQL benchmark + pool sizing validation | pg-perf-work (subagent) | — | merged | benchmarks/pg_colocated_bench.py, docs/benchmarks/pg-colocated-2027-01-01.json, BENCHMARK_METHODOLOGY.md §5c |
| AT-183 | Integrator: gates, version 0.10.0, release manifest, board/control pane update, rebase on main | coordinator | AT-180/181/182 | done | docs/reports/V0.10-REPORT.md, docs/agent-state/V0.10-REVIEW.md, .ecc/AGENT_KANBAN.md |

## Open questions / blockers

- Q-1 Docker daemon not running locally → compose run-verification pending (not blocking P0).
- Q-2 Real-provider smoke tests deferred (no API keys available in environment; stubs used).
- Q-5 (v0.2) PostgreSQL runtime + load test not executed (SQLite suite only).
- Q-6 (v0.2) Remote GitHub Actions run not yet observed; gates pass locally.
- Q-7 (v0.2) Restore drill not executed; procedure in DISASTER_RECOVERY.md.
- Q-8 (v0.2) Independent red-team review of detection fixtures/rules pending.
- Q-9 (v0.3) Postgres restore drill + load test pending (SQLite drill verified).
- Q-10 (v0.3) AI summary verified against local stub; live provider evaluation pending.
- Q-11 (v0.3) Pending approval requests never expire; approvals bind to API keys until SSO.
- Q-12 (v0.4) OIDC real-IdP sandbox test pending (stub IdP covered).
- Q-13 (v0.4) Global email namespace; JIT SSO into oldest tenant; login limiter per-instance; no SAML/SCIM/MFA.
- Q-14 (v0.5) TOTP secret plaintext in DB; no replay cache in ±30s window; no admin reset-MFA endpoint; OIDC logins skip local TOTP.
- Q-15 (v0.6) PostgreSQL concurrency not load-tested; checkpoint storage/scheduling operator-owned; reset-MFA button not browser-E2E'd.
- Q-16 (v0.7) TS provider examples are patterns only; no npm publish; index.d.ts not tsc-checked in CI; no TS auto-flush timer; Python SDK spool+requeue duplicate quirk remains.
- Q-17 (v0.8) PG load is round-trip bound and untuned; PITR not drilled; Docker Compose full-stack and remote postgres CI job not executed.
- Q-18 (v0.10) OTel is OTLP/HTTP JSON only (no gRPC/SDK/sampling/retry); PITR drill is single-node local Docker (production archive operator-owned; base backup must predate target); co-located PG probe not capacity-grade; Playwright E2E not re-run locally this pass; push/CI/tag/release pending approval.
