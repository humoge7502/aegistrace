# Contributing to AegisTrace

Thanks for considering a contribution. This repository values **verified claims over
impressive ones** — every capability you add must come with a test or a reproducible
command, and every limitation you discover must be written down.

## Development setup

```bash
python -m venv .venv && source .venv/Scripts/activate      # or .venv/bin/activate
pip install -e ./backend -e ./sdk pytest pytest-timeout ruff cryptography bandit
cd frontend && npm ci && cd ..
```

The existing detailed guide (skills, gates, conventions) is at `docs/CONTRIBUTING.md`;
this file is the short contract.

## Required gates before a PR

```bash
make lint            # ruff (E9,F63,F7,F82,F401,F811,F841) + bandit -ll
make test            # pytest backend/tests -q  (must be all green)
make migrate-check   # upgrade v0.1→head, fresh head, zero schema drift
make bench           # AttackBench, DetectionBench, baseline comparison, perf harness
python scripts/secret_scan.py
cd frontend && npm run lint && npm run build
# optional but expected for console changes (needs API + console running):
#   AEGISTRACE_KEY=<admin key> npm run e2e
```

CI runs the same gates (`.github/workflows/ci.yml`), plus an informational `pip-audit` job.

## Rules of the codebase

1. **No fabricated results, metrics, customers, audits or certifications.** If something
   wasn't run, say `UNVERIFIED`/`PENDING` in docs and reports.
2. **Schema changes require an Alembic migration** and must pass `make migrate-check`
   (legacy-row upgrade + zero drift). Use batch mode; give new non-null columns server
   defaults so existing databases upgrade.
3. **Every query is tenant-scoped.** New endpoints must resolve the tenant from the API key
   and return 404 for other tenants' identifiers. Add a cross-tenant test.
4. **RBAC is explicit per route.** Use the role sets in `backend/app/api/common.py`; document
   the role next to the route in `API_REFERENCE.md`.
5. **Mutations are audited** via `audit_record` (hash-chained). Never write `AuditLog` rows
   directly.
6. **Privacy default is hash-only.** Never log or return raw prompt/content unless the
   tenant explicitly opted in; new payload keys that carry content must be added to
   `CONTENT_KEYS` in `core/security.py`.
7. **New detections**: add a rule to `detect/rules.py` with a stable id (`AT-D0xx`), bump
   `RULES_VERSION`, document basis/confidence, add positive + negative tests, and a
   DetectionBench scenario when it maps to a threat. Fix false positives by tightening the
   rule, not by weakening the test.
8. **Hash-chain / evidence changes**: never change the field set hashed in `evidence/chain.py`
   without a migration/version plan — existing chains must keep verifying.
9. **Signature semantics**: retired keys verify, revoked keys do not. Keep the offline
   verifier (`sdk/aegistrace/verify.py`) byte-compatible with backend canonical JSON and
   chain hashing; update both + tests together.
10. **Frontend**: server components fetch via `apiFetch`; client mutations go through
    `/api/backend/<root>/...` and the allow-list in `frontend/app/api/backend/[...path]/route.ts`.
    Do not add a proxy root without updating the allow-list. `npm run lint` and `npm run build`
    must pass.

## Tests: what "done" looks like

- Bug fix → regression test that fails before and passes after.
- Feature → unit/integration tests for the happy path, the denial path (RBAC/tenant) and a
  validation error.
- Benchmark/claim → committed result JSON produced by a script under `benchmarks/`.
- Docs → update `docs/agent-state/IMPLEMENTATION-INVENTORY.md` (category A–G) and
  `docs/tasks/TASK-BOARD.md`.

Do not weaken assertions, skip tests, or delete failing tests to get green. If a test is
wrong, explain why in the PR description.

## Commit / PR conventions

- Conventional commits (`feat(scope):`, `fix(scope):`, `docs:`, `test:`, `chore:`).
- One coherent change per PR; include the commands you ran and their results.
- Security-sensitive changes (auth, crypto, tenancy, evidence) require a second reviewer or
  an explicit self-review checklist in the PR body.

## Reporting security issues

See `SECURITY.md` — private advisories only, never a public issue.
