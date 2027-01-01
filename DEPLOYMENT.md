# AegisTrace Deployment Guide (v0.9.0)

## 1. Local development (no external services)

```bash
python -m venv .venv && source .venv/Scripts/activate     # Windows Git Bash (Linux: .venv/bin/activate)
pip install -e ./backend -e ./sdk pytest pytest-timeout ruff cryptography bandit
uvicorn backend.app.main:app --port 8420                    # SQLite by default
python demo/killer_demo.py                                  # end-to-end demo (starts its own server)
```

The first startup creates tenant `local` and prints a bootstrap admin API key once (or uses
`AEGISTRACE_BOOTSTRAP_KEY`). Copy it, sign in to the console with it, then create
role-specific keys and revoke the bootstrap key.

Console:
```bash
cd frontend && npm ci && AEGISTRACE_API_URL=http://127.0.0.1:8420 npm run build && npm start
# http://localhost:3000/login → paste the API key
```

## 2. Docker Compose (PostgreSQL)

```bash
cd deploy
POSTGRES_PASSWORD='<strong-password>' AEGISTRACE_BOOTSTRAP_KEY='at_<random>' docker compose up --build
```
Services: `postgres:16-alpine` (health-checked), `backend` (Python 3.13 slim, non-root user,
`/keys` volume for signing keys, async ingestion with DB rate limiting + JSON logs, healthcheck),
`worker` (`python -m backend.app.collect.worker` for queued ingestion), `frontend` (Next.js
standalone, healthcheck). The frontend Dockerfile now sets `STANDALONE=1` for its build stage
so `.next/standalone` is produced as expected by the runtime stage.

**Verification status:** compose files are maintained and covered by the same Dockerfiles CI
builds, but the stack has **not been run in this build environment** (no Docker daemon was
available). Treat a first compose run as unverified until executed. If you hit an issue,
run the backend directly against Postgres:

```bash
export AEGISTRACE_DATABASE_URL='postgresql+psycopg://aegistrace:...@host:5432/aegistrace'
pip install './backend[postgres]'
alembic -c backend/alembic.ini upgrade head     # run from backend/: alembic -c alembic.ini upgrade head
uvicorn backend.app.main:app --host 0.0.0.0 --port 8420
```

## 3. Configuration reference

All settings are environment variables prefixed `AEGISTRACE_`; see `.env.example`.

| Variable | Default | Notes |
|---|---|---|
| `DATABASE_URL` | SQLite `backend/data/aegistrace.db` | Use PostgreSQL in production: `postgresql://…` (or `postgres://…`) is routed through psycopg v3 automatically; install with `pip install -e "./backend[postgres]"`. Validated against PostgreSQL 16 (full test suite + load probe + restore drill, see `docs/reports/V0.8-REPORT.md`) |
| `DB_POOL_SIZE` | `10` | PostgreSQL connection pool size (ignored for SQLite) |
| `DB_MAX_OVERFLOW` | `20` | PostgreSQL max overflow connections |
| `DB_POOL_TIMEOUT` | `30` | Pool checkout timeout (seconds) |
| `DB_POOL_RECYCLE` | `1800` | Recycle connections after N seconds |
| `DB_STATEMENT_TIMEOUT_MS` | `30000` | PostgreSQL `statement_timeout` per session (0 = off) |
| `SIGNING_KEY_PATH` | `backend/keys/at_ed25519.pem` | Mount a persistent volume; never in VCS |
| `KEY_ID` | `aegistrace-dev-1` | Registry id of the initial key |
| `BOOTSTRAP_KEY` | random, printed once | Set explicitly in non-interactive deploys |
| `ALLOW_CONTENT` | `false` | Per-tenant override via `PUT /api/v1/org` |
| `INGEST_ASYNC` | `false` | `true` → `POST /events/batch` returns 202 + job id |
| `INGEST_WORKER_ENABLED` | `true` | Disable on API nodes when running external workers |
| `INGEST_ASYNC_POLL_SECONDS` | `0.5` | Worker poll interval |
| `INGEST_QUEUE_MAX` | `5000` | 503 backpressure threshold |
| `EVENT_TIMESTAMP_SKEW_SECONDS` | `300` | Future timestamp rejection |
| `DETECTIONS_ENABLED` | `true` | Global switch for the detection engine |
| `RATE_LIMIT_PER_MINUTE` | `600` | In-process per-key token bucket |
| `CORS_ORIGINS` | localhost:3000 | JSON list |
| `RETENTION_DAYS` | `365` | Global default; tenant override via org settings |
| `DEFAULT_PLAN` | `community` | Plan for newly bootstrapped tenant |

Settings are validated by pydantic-settings at startup; a bad value fails fast.

## 4. Scaling ingestion

Single instance is the default. For multiple API instances:

1. Set `AEGISTRACE_INGEST_ASYNC=true` and `AEGISTRACE_INGEST_WORKER_ENABLED=false` on every
   API instance.
2. Run N workers: `python -m backend.app.collect.worker` (each host has the same env).
   Workers claim jobs atomically (`UPDATE ... WHERE status='queued'`), safe on PostgreSQL.
3. Put a shared rate limiter / gateway in front (the built-in limiter is per instance).

`python -m backend.app.collect.worker --once` drains the queue once (useful for cron or
tests).

## 5. Database migrations

```bash
cd backend
alembic -c alembic.ini upgrade head
```
`python scripts/check_migrations.py` (from repo root) upgrades a fresh DB, upgrades a
simulated v0.1 DB with a legacy row, and asserts zero autogenerate drift. Run it in CI
(already wired). Back up the database before upgrading production, and test restores.

## 6. Production checklist

- [ ] PostgreSQL with TLS, dedicated DB role, automated backups (`DISASTER_RECOVERY.md`).
- [ ] `AEGISTRACE_BOOTSTRAP_KEY` set from a secret manager; bootstrap key rotated + revoked.
- [ ] Signing key volume backed up separately from the DB (see key recovery notes).
- [ ] TLS terminated in front of API + console; CORS origins set to the console origin.
- [ ] `AEGISTRACE_INGEST_ASYNC=true` + external workers for multi-instance deployments.
- [ ] Retention configured per tenant (`PUT /api/v1/org`); scheduled
      `POST /api/v1/admin/retention/run` or `python -c "from backend.app.maintenance.retention import run_retention_job; print(run_retention_job())"`.
- [ ] `/healthz` and `/readyz` wired to load balancer probes; `/metrics` scraped with an
      admin key.
- [ ] Alerting on: queue depth (`aegistrace_ingest_queue_depth`), 5xx rate, detection
      failures, chain-verification failures.
- [ ] Key-rotation runbook practised (`OPERATIONS.md`).

## 7. Container images

- `deploy/Dockerfile.backend`: python:3.13-slim, installs `backend` + `sdk`, non-root
  `aegis` user, healthcheck on `/healthz`.
- `deploy/Dockerfile.frontend`: multi-stage node:22-alpine, Next.js standalone output,
  non-root `node` user.

Build locally with `docker build -f deploy/Dockerfile.backend .` from the repo root.
