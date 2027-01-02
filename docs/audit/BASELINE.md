# AegisTrace — Audit Baseline (v0.11.0, 2027-01-02)

> Ground truth snapshotted before any remediation in this audit cycle. Verified against
> the working tree, `origin/main`, tags, and `gh` API state — not copied from older
> inventories.

## Repository state at audit start

| Item | Verified value |
|---|---|
| Default branch | `main` |
| `origin/main` | `1eb3baa` (v0.11.0 + audit part 1) |
| Local `main` | `82c36d6` (ahead 1: agent-architecture audit part 2) |
| Working tree at audit start | Clean apart from an in-progress branch `fix/sdk-failure-telemetry` (SDK failure telemetry, committed as `15e4751` on the feature branch) |
| Latest release tag | `v0.11.0` → `c0e38d7` (annotated, DSSE manifest verified) |
| Recent tags | v0.9.1, v0.9.2, v0.9.3, v0.10.0, v0.11.0 |
| Open GitHub issues | 0 |
| GitHub PRs | #1–#2 merged (initial license/frontend lint); #3–#10 Dependabot dependency bumps **closed** (already applied in `package.json` — verified) |
| CI on `90811b5`/`c0e38d7` | Run `53203652943` — 7/7 green (backend, postgres, e2e, frontend, sdk-ts, dependency-audit, container-scan) |
| CI on v0.11.0 tag | Tag points at `c0e38d7` (manifest signed on clean tree `90811b5`) |
| `frontend/AGENTS.md` | Next.js 16 agent rules (breaking-changes notice; read next docs before editing — note for frontend work) |
| `AGENTS.md` at repo root | None; `frontend/AGENTS.md` only |
| Audit docs present | `docs/security/AGENT-ARCHITECTURE-AUDIT.md` (v0.11.0 audit), `docs/security/V0.10-AUDIT.md`, `docs/security/V0.9-SECURITY-REVIEW.md` |

## Feature inventory verified against code

| Capability | Code evidence | Status |
|---|---|---|
| Event ingestion (sync batch, idempotent, hash-chained) | `backend/app/api/v1.py`, `backend/app/collect/ingest.py`, `backend/app/evidence/chain.py` | Implemented, tested |
| Async ingestion queue + workers | `backend/app/collect/queue.py`, `backend/app/collect/worker.py` | Implemented, tested |
| Expected-vs-observed baseline verification | `backend/app/graph/service.py::compare_baseline` | Implemented, tested |
| Causal graph + blast radius + lineage | `backend/app/graph/`, `backend/app/impact/service.py` | Implemented, tested |
| Trust decisions, compromise propagation, quarantine | `backend/app/trust/service.py` | Implemented, tested |
| Detections AT-D001..AT-D014 (v1.1) | `backend/app/detect/` | Implemented, tested (AttackBench/DetectionBench present) |
| Ed25519 + canonical JSON + DSSE + in-toto certificates | `backend/app/core/crypto.py`, `backend/app/certs/service.py` | Implemented, tested |
| Evidence bundle export + offline verify CLI | `backend/app/evidence/bundle.py`, `sdk/aegistrace/verify.py` (`aegistrace-verify`) | Implemented, tested |
| Key registry: rotate / revoke / retired-vs-revoked | `backend/app/evidence/keys.py`, `backend/app/api/evidence.py` | Implemented, tested |
| Signed chain-head checkpoints | `backend/app/evidence/checkpoint.py`, `scripts/anchor_checkpoints.py` | Implemented, tested |
| Release manifest + SBOM + DSSE signature | `scripts/sign_release.py`, `scripts/generate_sbom.py`, `docs/releases/*` | Implemented, verified |
| Users, sessions, scrypt passwords, lockout, TOTP MFA (AES-GCM at-rest) | `backend/app/identity/`, `backend/app/api/users.py`, `backend/app/core/security.py` | Implemented, tested |
| OIDC SSO (PKCE, RS256/ES256) | `backend/app/core/oidc.py`, `backend/app/api/oidc.py` | Implemented, stub-IdP tested; **live IdP unverified** |
| WebAuthn / passkeys (v0.11.0) | `backend/app/api/webauthn.py`, models `UserPasskey`, `WebAuthnChallenge`, migration `a1f2c3d4e5f6` | Implemented, software-authenticator tested; **no console UI yet** |
| SAML 2.0 SP + SCIM 2.0 (v0.11.0) | `backend/app/core/saml.py`, `backend/app/api/saml.py`, `backend/app/api/scim.py`, `SamlState`, `ScimGroup` | Implemented, signed-stub tested; **live IdP unverified** |
| Pluggable signer (v0.11.0) | `backend/app/evidence/signer.py` (`Signer`, `LocalEd25519Signer`, `PemEd25519Signer`, `ExternalKeySigner`, `make_external_signer`) | Implemented, 4 tests; **no cloud KMS SDK shipped** |
| RBAC (admin/operator/agent/viewer) + tenant isolation | `backend/app/api/deps.py`, `require_role`, `tenant_uuid` | Implemented, tested |
| Two-person approvals | `backend/app/governance/approvals.py`, `backend/app/api/approvals.py` | Implemented, tested |
| Audit hash chain + erasure log | `backend/app/evidence/chain.py`, `ErasureLog` | Implemented, tested |
| Retention cleanup | `backend/app/maintenance/` | Implemented, tested |
| Compliance reports | `backend/app/reports/service.py`, `backend/app/api/reports.py` | Implemented, tested |
| OTel OTLP/HTTP JSON export (v0.10.0) | `backend/app/observability/otel.py` | Implemented, 12+ tests |
| AI-assisted investigation summary | `backend/app/investigations/ai.py` | Implemented; hardened by two agent-architecture audit passes (`1eb3baa`, `82c36d6`) |
| Python SDK (`aegistrace`) + 12 integrations | `sdk/aegistrace/` | Implemented; stub-tested; **live providers unverified** (no credentials) |
| TypeScript SDK | `sdk-ts/index.js` + `src/*` + tests | Implemented, `node --test` green (0 fail, 1 skipped) |
| Next.js console | `frontend/app/app/*` (overview, executions, graph, components, security, investigations, policies, evidence, certificates, incidents, admin, auth) | Implemented; Playwright E2E 34/34 (CI) |
| Docker Compose stack + Dockerfiles | `docker-compose.yml`, `deploy/Dockerfile.*` | Validated earlier; needs re-validation in this cycle |
| PostgreSQL 16 support + PITR drill + co-located bench | `benchmarks/`, `scripts/pg_pitr_drill.py`, `docs/reports/pg-pitr-drill/` | Implemented, manifests `ok=true` |
| CI (7 jobs) | `.github/workflows/ci.yml` | Green on `c0e38d7` |

## Tests at baseline

| Suite | Result (baseline) |
|---|---|
| Backend (SQLite) | **219 passed** (after `82c36d6`, incl. 7 AI-summary tests) |
| Backend (PostgreSQL 16) | CI job green on `c0e38d7` |
| SDK failure telemetry (branch) | **19 passed** (`test_sdk_failure_telemetry.py` + `test_sdk_integrations.py`) |
| TS SDK | 0 fail / 1 skipped (`node --test` in `sdk-ts`) |
| Frontend | `npm run lint` clean; `npm run build` succeeds (verified in this session for audit part 1) |
| Migration gate | `scripts/check_migrations.py` zero drift (verified for `a1f2c3d4e5f6`) |
| Secret scan | clean (417 tracked files) |
| Ruff (CI selection) | all checks passed |
| Bandit `-ll` | clean |
| Playwright E2E | 34/34 in CI (not re-run in this local session) |

## Known external blockers (unchanged)

1. **Card 007 — live provider smoke tests**: no OpenAI/Anthropic/Gemini/Bedrock credentials in environment. Stub/fake-provider tests only.
2. **Card 008 — independent penetration test / SOC 2 / ISO assessment**: requires paid external engagement.
3. **Production deployment / customer validation**: none; local Docker Compose only.

## Next steps (this audit cycle)

See `docs/audit/MASTER_EXECUTION_PLAN.md` for prioritized work items (P0–P2) with owners and
acceptance criteria.
