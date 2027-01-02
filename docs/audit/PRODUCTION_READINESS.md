# AegisTrace — Production Readiness Assessment (2027-01-02)

> Honest verdict: **not production-deployed; locally testable engineering gates largely pass,
> with explicit external blockers.** No certification, no customer validation, no production
> traffic evidence exists.

## Readiness matrix

| Dimension | Status | Evidence / caveat |
|---|---|---|
| Backend correctness | PASS | 242 backend tests passing (227 + 15 OTel), 3 skipped (live creds); migration zero-drift gate in CI |
| PostgreSQL 16 | PASS (CI) | CI postgres job green on `c0e38d7`; PITR drill manifests `ok=true`; local PG not re-run this cycle |
| SQLite local | PASS | full suite passes locally |
| Container build | PASS (CI) | Trivy container-scan job green on `c0e38d7`; no Dockerfile changes this cycle |
| Docker Compose stack | LIKELY PASS (not re-run locally) | validated in earlier cycle (4 healthy services, E2E 34/34); no compose changes |
| CI | PENDING on new branch | 7 jobs; prior `c0e38d7` green `53203652943` |
| Static security | PASS | ruff CI selection, bandit `-ll`, secret scan (430 files) clean |
| AuthN/AuthZ/Tenancy | PASS (local tests) | password/lockout/TOTP, sessions, RBAC, tenant scoping, approvals, WebAuthn/SAML/SCIM stubs |
| Evidence integrity | PASS | Ed25519/DSSE/in-toto/chain/checkpoint/bundle tamper tests |
| Offline verification | PASS | `aegistrace-verify` works without backend |
| Observability | PASS | structured logs + `/metrics` + optional OTel OTLP export (15 tests) |
| Backup/DR | PASS (documented + drill) | `DISASTER_RECOVERY.md`, PITR drill manifests |
| Capacity/performance | BOUNDED | local regression 189.6 ev/s SQLite; PG probe 83–86 ev/s; not a capacity benchmark |
| Identity live validation | PENDING | OIDC/SAML/WebAuthn stub/software only |
| Live providers | PENDING | no credentials (card 007); env-gated tests skip |
| Independent pen test / SOC2 / ISO | PENDING | external engagement (card 008) |
| Customer validation / production deploy | NOT DONE | no customers, no prod environment |

## Go/no-go for a paid production launch

- **Engineering**: green for a self-hosted pilot (single-node compose or PG + API + console),
  with the caveats above.
- **Sales-grade enterprise** ("production-ready" claim): **NO-GO until** live IdP/hardware
  validation, live provider smoke tests, external pen test, and a real capacity test on target
  infrastructure are completed.

## Operational checklist for a pilot operator

1. Set production secrets: `AEGISTRACE_SIGNING_KEY_PATH` (or `AEGISTRACE_SIGNER_MODE=pem` +
   `AEGISTRACE_SIGNER_KEY_PEM`), `AEGISTRACE_TOTP_ENCRYPTION_KEY` (32-byte base64),
   `AEGISTRACE_BOOTSTRAP_KEY`, `AEGISTRACE_DATABASE_URL` (PostgreSQL).
2. Back up the DB + signing key material; schedule `scripts/anchor_checkpoints.py` to WORM storage.
3. Configure `AEGISTRACE_RATE_LIMIT_BACKEND=db` for multi-instance deployments.
4. Configure OIDC/SAML/SCIM (Enterprise plan) and test against the real IdP.
5. Run `scripts/check_migrations.py`; apply migrations before start.
6. Enable `AEGISTRACE_OTEL_ENDPOINT` if shipping telemetry.


## Follow-up validation (2027-01-02, later session)

- **Docker Compose build + stack (local)**: `docker compose -f deploy/docker-compose.yml build` succeeded for
  `aegistrace-backend`, `aegistrace-worker`, `aegistrace-frontend`. `up -d`: PostgreSQL 16 and backend
  came up **healthy**; `GET /readyz` → `{"status":"ready","version":"0.11.0","key_id":"aegistrace-dev-1","database":"ok"}`.
  The frontend container could not bind host port 3000 because another local process occupied it
  (environment conflict, not a repo defect); worker was skipped because the stack was interrupted by that
  port failure. Stack torn down with `down -v`. CI `e2e` job on `0170a19`/`7c53ec1` passed 34/34 Playwright
  checks against this same compose topology.
- **AttackBench / DetectionBench re-run**: all attack scenarios detected (path-deviation, multi-component,
  forged-attestation, stale-trust, historical-dependency-compromise, behaviour-loop, prompt-provenance-change,
  self-rerun-claim, remote-mcp-transport); benign controls OK (`docs/benchmarks/{attackbench,detection-bench}-results.json`
  refreshed). Synthetic fixtures only — not real-world accuracy.
- **Console passkeys / identity-provider status UI** and **OTLP GenAI span ingestion** (`POST /api/v1/ingest/otlp/v1/traces`,
  opt-in `AEGISTRACE_OTEL_INGEST_ENABLED`) implemented with tests (full backend suite **232 passed, 3 skipped**;
  frontend lint + production build green).
- **GitHub CLI auth expired** during this session (`gh` OAuth token invalid) — focused PR for
  `feature/console-passkeys-otel` could not be opened via `gh`; the branch and `main` (`147e463`) were pushed
  via git. Re-authenticate `gh auth login` to open/merge the PR and view CI on `147e463`.
