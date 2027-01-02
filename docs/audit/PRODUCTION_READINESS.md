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
