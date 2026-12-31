# AegisTrace — Project State

_Updated: 2026-12-31 (v0.3.0). Every agent must read this file before modifying code, and update
it after completing a meaningful task._

## Current phase

**v0.3.0 — governance, compliance reporting, DSSE, platform hardening — COMPLETE (verified locally).**
Report: `docs/reports/V0.3-REPORT.md`. Previous: `docs/reports/V0.2-REPORT.md` (v0.2.0),
`docs/FINAL-REPORT.md` (v0.1.0). Inventory: `IMPLEMENTATION-INVENTORY.md`. Self-review:
`V0.3-REVIEW.md`. Release manifest (DSSE): `docs/releases/`.

Gates green on the build machine (2026-12-31): see `docs/reports/V0.3-REPORT.md` §3 —
128 backend tests, migration gate (legacy v0.1 upgrade + zero drift), ruff, bandit -ll,
secret scan, SBOM, frontend lint 0 errors + build, Playwright E2E 19/19, live proxy smoke
(plan switch → compliance markdown → CycloneDX → Reports page), restore drill test, DSSE
offline verification.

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
- Detection engine: `detect/rules.py` (AT-D001..D012) — alert-only unless policy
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
- OPEN Q-8: Approvals bind to admin API keys, not human identities (needs SSO/users).

## Deferred work

- SSO/OIDC + per-user accounts; KMS/HSM signer; Sigstore keyless; WORM external anchoring.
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
