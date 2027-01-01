# AegisTrace — Project State

_Updated: 2027-01-01 (v0.10.0). Every agent must read this file before modifying code, and update
it after completing a meaningful task._

## Current phase

**v0.10.0 — team-orchestration pass 1: OpenTelemetry OTLP/HTTP export, PostgreSQL PITR/WAL-archive
drill, co-located PostgreSQL benchmark + pool-sizing validation — COMPLETE (verified locally,
pushed to origin/main as `a41ba9a`, tagged/released `v0.10.0`; CI run `53157798231`).**
Report: `docs/reports/V0.10-REPORT.md`; self-review: `docs/agent-state/V0.10-REVIEW.md`; board:
`.ecc/agent-kanban.json` + `.ecc/AGENT_KANBAN.md`; card handoffs: `.ecc/handoffs/card-00{4,6,9}-result.md`.
Previous: `docs/reports/V0.9-REPORT.md`, `docs/reports/V0.8-REPORT.md`. Inventory:
`IMPLEMENTATION-INVENTORY.md`.

Gates green on the build machine (2027-01-01): SQLite **199 backend tests** (187 v0.9.3 + 12
OpenTelemetry); PostgreSQL 16 full suite **198 passed + 1 skipped** (SQLite-only backup drill);
migration gate zero drift; ruff, bandit -ll, secret scan clean; AttackBench 14/14 + 3 benign;
DetectionBench 14/14 + 4 benign; TS SDK 19 unit (+1 live skipped); frontend lint 0 errors +
build; PITR drill manifests `ok: true` (agent run + independent integrator re-run, chains valid,
phase-2 rows absent after restore); co-located PG probe 2,400 events × 2 pool configs: 0 errors,
chains valid (83.0 vs 86.3 ev/s — pool tuning within noise, not a capacity benchmark);
SBOM 0.10.0; signed 0.10.0 release manifest verified offline. Note: another session's console
design pass (`c1c9a2c` on main) was already in main; the team branch was rebased onto it before
ff-merge (duplicate commit dropped).

## Architecture snapshot (v0.3)

- FastAPI backend (`backend/app`), SQLAlchemy 2.0. Modular monolith; SQLite dev/test,
  PostgreSQL prod (`AEGISTRACE_DATABASE_URL`).
- Planes: SDK → ingestion (sync or queued async) → graph/baselines → detections → trust/
  policy/evidence/impact/investigations → governance (approvals) → reports/inventory →
  REST v1 + Next.js console.
- Causal graph relational (`edges`: STEP, PRODUCED, DEPENDS_ON); bounded BFS traversal.
- Trust engine: severity→state policy (+ optional detection enforcement), propagation to
  executions/outputs/certificates/incident, recovery + re-certification (`rerun_of`).
- Evidence: Ed25519 in-toto Statement v1 certificates with a second DSSE (PAE) signature
  (`certificates.dsse_signature`); signing-key registry (rotate=retire / revoke); per-tenant
  hash chains (raw events + audit) with floor anchor + erasure_log; signed evidence bundles
  with `attestation.dsse`; offline verifier CLI `aegistrace-verify certificate|bundle|dsse`.
- Detection engine: `detect/rules.py` (AT-D001..D014, v1.1.0) — alert-only unless policy
  `enforce_detections`.
- Governance: `governance/approvals.py` + `api/approvals.py` — two-person approvals for
  `execution.erase`, `key.revoke/rotate`, `signing_key.revoke/rotate`, `policy.update`,
  `retention.run` (enforce) when `require_approvals` is effective. Guard returns 202 with
  approval id; different admin key decides; approved id bound to canonical payload hash;
  single-use; audited (`approval.request/decide/consume`).
- Reports: `reports/service.py` + `api/reports.py` — compliance report (json|markdown;
  gated by `compliance_reports` entitlement), inventory, CycloneDX 1.5 ML-BOM, usage CSV.
- AI summary: `investigations/ai.py` + `POST /investigations/{id}/ai-summary` — opt-in
  OpenAI-compatible provider; ground-only prompt; stored `investigation.ai_summary` with
  `ai_generated: true`, evidence refs, disclaimer; audited; operator/admin role.
- Identity: `identity/service.py` + `core/passwords.py` (scrypt) + `core/oidc.py` (discovery,
  JWKS, PKCE, RS256/ES256 id-token verification) + `api/users.py`/`api/oidc.py`. Console users
  (`users`) and server-side sessions (`user_sessions`, `ats_…` tokens), OIDC SSO gated by the
  Enterprise `sso` feature, single-use `oidc_states`. Sessions and API keys share the
  X-API-Key/Bearer channel; role resolved per request. Approvals bind to API-key id or user id. **MFA**: TOTP (`core/totp.py`) enroll/activate/
  disable, 8 hashed single-use recovery codes, login requires `totp_code`/`recovery_code`
  when enabled; per-account lockout (8 failures → 15 min, 423 only after correct password);
  login limiter honours `RATE_LIMIT_BACKEND=db`; retention purges expired sessions/OIDC states.
- Platform: `core/ratelimit.py` (`RATE_LIMIT_BACKEND=db` fixed-window counters) +
  `core/logging.py` (traceparent/request-id contextvars, JSON formatter); access log line
  per request.
- SDK: `aegistrace` 0.3.0 (envelope v2, async, child runs, sampling, retries/spool,
  integrations, `aegistrace-verify` incl. `dsse`).
- Frontend (Next.js, Ledger design): Overview, Executions, Components, Security Centre,
  Investigations (+detail incl. AI summary section), Policy Centre, Evidence Centre,
  Reports & inventory, Integrations, Certificates, Incidents, AttackBench, Administration
  (org, plan switch, approvals queue, keys, usage, retention, audit).
- Tooling: `scripts/{check_migrations,generate_sbom,secret_scan,backup_restore,sign_release}.py`.

## Decisions log

v0.1: `docs/decisions/ADR-index.md` (ADR-001..006). v0.2/v0.3 design decisions are captured
in `ARCHITECTURE.md`, code docstrings, and `docs/reports/V0.2-REPORT.md` §5 /
`V0.3-REPORT.md` §5. Add ADRs when these invariants change: hash-chain field set, bundle
layout (attestation/signer excluded from bundle hash), DSSE dual-signature approach,
approval payload-hash binding, tenant plan semantics.

## Known bugs / open questions

- OPEN Q-1: Docker compose stack not run in the build environment (no daemon).
- OPEN Q-2: PostgreSQL runtime/load + restore drill not exercised (SQLite only).
- OPEN Q-3: Live provider smoke tests not run; AI summary tested against a local stub only.
- OPEN Q-4: Remote GitHub Actions run not observed in this session (gates pass locally).
- OPEN Q-5: Patent counsel review required before any IP filing (unchanged).
- OPEN Q-6: External adversarial review of benchmarks required before external claims.
- OPEN Q-7: Pending approval requests never expire automatically.
- OPEN Q-8: RESOLVED in v0.4 — console users + sessions exist; approvals from session users bind to the user id.
- OPEN Q-12 (v0.4): OIDC verified against a local stub IdP only; live IdP sandbox test pending.
- OPEN Q-13 (v0.4): email namespace is global; JIT SSO users join the oldest tenant; no SAML/SCIM; login limiter per-instance unless RATE_LIMIT_BACKEND=db.
- OPEN Q-14 (v0.5): RESOLVED (v0.9.3) — TOTP secrets now AES-256-GCM encrypted at rest (`enc:v1:`, legacy plaintext migrated on activate; `AEGISTRACE_TOTP_ENCRYPTION_KEY` or dev fallback key file). OIDC logins still skip local TOTP (IdP owns federated MFA). (TOTP replay guard and admin reset-MFA landed in v0.6.)
- OPEN Q-15 (v0.6): concurrent-ingest chain fix verified under load on SQLite only (PostgreSQL row-lock path reasoned, not load-tested); checkpoint anchors must be stored/scheduled by the operator (no built-in WORM shipping); reset-MFA console button not browser-E2E'd; chain appends serialise per tenant (latency tail under concurrency).
- OPEN Q-16 (v0.7): TS SDK provider examples are patterns (not run against provider SDKs); no npm publish; index.d.ts is hand-written and not tsc-checked in CI; no timer auto-flush in TS SDK; Python SDK still spools+requeues duplicates on exhausted retries (masked by event_id idempotency).
- OPEN Q-17 (v0.8): PostgreSQL load numbers are round-trip bound (Windows host → Docker Desktop port-forward) and not tuned (default pool 5+10, no batching); PITR/WAL archiving not drilled (logical pg_dump restore only); Docker Compose full-stack not in CI; postgres CI job not yet executed remotely.
- OPEN Q-18 (v0.10): OTel exporter is OTLP/HTTP JSON only (not gRPC, not the OTel SDK; best-effort, no sampling, no retry queue, per-instance metrics); PITR drill is single-node local Docker (production durable/off-host WAL archive + managed-PG PITR remain operator-owned; base backup must predate target); co-located PG benchmark (same Docker Desktop VM, single uvicorn worker, pool tuning within noise) is not capacity-grade; Playwright E2E not re-run locally in this pass; local main not yet pushed — remote CI/tag/release pending founder approval.

## Deferred work

- WebAuthn/passkeys, TOTP secret encryption, refresh-token rotation; SAML/SCIM; per-project RBAC; live IdP test.
- PostgreSQL runtime + load validation, restore drill on PostgreSQL; WORM/transparency-log shipping of checkpoints; scheduled-capture examples beyond cron.
- npm publish + tsc typecheck of `sdk-ts` declarations; TS SDK auto-flush timer; Python SDK spool dedup quirk.
- PostgreSQL tuning (pool size, per-request batching, co-located deployment), PITR drill, Docker Compose full-stack CI run.
- KMS/HSM signer; Sigstore keyless; WORM external anchoring.
- Host-level runtime agent (eBPF / TEE measured boot); per-event replay nonces.
- OTel export; TypeScript SDK; scheduled compliance report delivery; container image
  digests in the release manifest; richer CycloneDX BOM relations/import.
- Graph store evaluation only if relational proven insufficient (ADR-002).

## How to continue (for the next agent)

1. Read `docs/reports/V0.3-REPORT.md` §4 (unverified) and §7 (next steps).
2. Re-run gates: `make check` (or the individual commands in `CONTRIBUTING.md`).
3. Keep the claims discipline: update `IMPLEMENTATION-INVENTORY.md` categories and add tests
   with every change; never mark something verified without a command + result.
4. After committing, refresh the release manifest: `python scripts/sign_release.py --version <v>`
   then verify with `aegistrace-verify dsse docs/releases/release-manifest.dsse.json --public-key docs/releases/release-public-key.pem`.

- v0.10 remaining: capacity-grade PG benchmark (bare-metal Linux, multi-worker, realistic mix); production PITR (durable WAL archive, managed PG); OTel gRPC/SDK interop/sampling; WebAuthn (card 002), SAML/SCIM (card 003), pluggable KMS/HSM/Sigstore signer (card 005); live provider smoke tests (card 007, blocked on credentials); independent pen test/compliance (card 008); Playwright E2E local re-run; push + remote CI + GitHub release approval.
