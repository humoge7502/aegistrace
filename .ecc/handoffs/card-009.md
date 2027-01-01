# Card 009 — Tuned co-located PostgreSQL benchmark + pool sizing validation

Owner: `pg-perf-work` (subagent) · State: running · Branch: `team/v0.10-orchestration` · Integrator: coordinator

## Context
Repo `C:\Users\shubh\Aegistrace` (Windows, git-bash). Docker works; `postgres:16-alpine` is present locally; prebuilt images `aegistrace-backend:local` and `aegistrace-test-backend:latest` exist (built from `deploy/Dockerfile.backend`, python 3.13-slim, workdir `/app`, `pip install -e ./backend[postgres]` + `./sdk`, uvicorn `backend.app.main:app` on 8420, non-root user aegis, `/data`, `/keys`).

Existing pieces:
- `benchmarks/load_test.py` — async httpx probe: 8 workers × 15 batches × 20 events = 2,400 events, then `GET /api/v1/evidence/chain/verify`; writes JSON with `--out`. Needs `--url`, `--api-key`.
- v0.8 result `docs/benchmarks/load-results-postgres.json` was **round-trip bound** (API on Windows host → PostgreSQL in Docker via Docker Desktop port forward): 88 ev/s, p50 ~1.0s, chains valid.
- Pool knobs already exist (`backend/app/core/config.py`, consumed in `backend/app/core/db.py` for PostgreSQL): `AEGISTRACE_DB_POOL_SIZE` (default 10), `AEGISTRACE_DB_MAX_OVERFLOW` (20), `AEGISTRACE_DB_POOL_TIMEOUT` (30), `AEGISTRACE_DB_POOL_RECYCLE` (1800), `AEGISTRACE_DB_STATEMENT_TIMEOUT_MS` (30000). Also `AEGISTRACE_INGEST_ASYNC` (default false), `AEGISTRACE_INGEST_WORKER_ENABLED`.
- The card's gate: "2,400-event probe 0 errors, chains valid, latency recorded" for a **co-located Linux run** (API + PostgreSQL + load client on one Docker network; not Windows-host → port-forward), with tuned pool/batching compared against defaults, documented honestly in `BENCHMARK_METHODOLOGY.md` + results JSON.

**Do not touch other Docker containers/networks/images.** Other work owns `pg16-4284`, `qtrust-*`, `livingfrontier-*`, `redact-*`, etc. Create your own network `aegis-bench-net-<id>`, containers `aegis-bench-db-<id>` and `aegis-bench-api-<id>`, image tag `aegis-bench-api:v0.9.3` (or reuse `aegistrace-backend:local` if it reports version 0.9.3 at `/healthz`). Clean up everything you created at the end (containers, network; image optional). Use throwaway local credentials only; never commit real secrets.

## Files you own (only these)
- NEW `benchmarks/pg_colocated_bench.py` — repeatable harness (subcommands or flags; `--help` works). Orchestrates Docker via `subprocess`, runs pool configs, drives load, collects results JSON, cleans up.
- NEW `benchmarks/pg_colocated_compose.yml` only if a compose file is genuinely useful (optional).
- NEW `docs/benchmarks/pg-colocated-<UTC date>.json` — actual results from your run (one file containing all configs + metadata is fine).
- `BENCHMARK_METHODOLOGY.md` — append ONE subsection "5c. Co-located PostgreSQL probe (v0.10)" with numbers + caveats (do not rewrite existing sections).
- `.ecc/handoffs/card-009-result.md` — result handoff.
Do NOT touch backend/app code, config, tests, other docs, versions, CHANGELOG/README, `.ecc` board files. Never run `git commit/checkout/stash/reset`.

## What to build and run
1. **Harness flow** (all inside one Docker network so API↔DB traffic is container-to-container):
   - `docker network create aegis-bench-net-<id>`
   - `docker run -d --name aegis-bench-db-<id> --network <net> -e POSTGRES_USER=postgres -e POSTGRES_PASSWORD=<throwaway> -e POSTGRES_DB=aegistrace postgres:16-alpine` (no host port needed)
   - Build image if needed: `docker build -f deploy/Dockerfile.backend -t aegis-bench-api:v0.9.3 .` (context = repo root, env `DOCKER_BUILDKIT=1`; if build is slow > ~4 min, check `docker image inspect aegistrace-backend:local` and confirm `/healthz` version is 0.9.3 — it was built by the v0.9 stack — and reuse it, noting this in the handoff).
   - Run migrations in a one-shot container on the network: `docker run --rm --network <net> aegis-bench-api:v0.9.3 python -m alembic -c backend/alembic.ini upgrade head` with `AEGISTRACE_DATABASE_URL=postgresql+psycopg://postgres:<pw>@aegis-bench-db-<id>:5432/aegistrace` (working dir `/app`, so `backend/alembic.ini`; verify the path/config works — the image's `WORKDIR /app` has `backend/`). If alembic env needs cwd `backend/`, use `sh -c "cd backend && python -m alembic -c alembic.ini upgrade head"`.
   - Run the API: `docker run -d --name aegis-bench-api-<id> --network <net> -e AEGISTRACE_DATABASE_URL=... -e AEGISTRACE_SIGNING_KEY_PATH=/keys/k.pem -e AEGISTRACE_BOOTSTRAP_KEY=at_bench_admin_key_<id> -e AEGISTRACE_DB_POOL_SIZE=<p> -e AEGISTRACE_DB_MAX_OVERFLOW=<o> ... aegis-bench-api:v0.9.3`; wait for `docker exec <api> python -c "urllib.request.urlopen('http://127.0.0.1:8420/readyz')"`.
   - Run the load probe **from a container on the same network** (client co-located too): `docker run --rm --network <net> -v "C:/Users/shubh/Aegistrace/benchmarks:/bench:ro" aegis-bench-api:v0.9.3 python /bench/load_test.py --url http://aegis-bench-api-<id>:8420 --api-key at_bench_admin_key_<id> --workers 8 --batches-per-worker 15 --batch-size 20 --out /tmp/result.json` then copy `/tmp/result.json` out (e.g. run with `-v <host_tmp>:/out` and `--out /out/result.json`, or `docker cp`). Note: `load_test.py` imports only stdlib + httpx, both present in the image.
2. **Pool configurations**: run at least two on fresh DBs (drop/recreate `aegistrace` DB or truncate? simplest: drop+recreate the database via `docker exec <db> psql -U postgres -c "DROP DATABASE ... WITH (FORCE)" -c "CREATE DATABASE ..."`, then re-run migrations):
   - `default`: pool_size=10, max_overflow=20 (deliberately unset env → defaults)
   - `tuned`: choose e.g. pool_size=20, max_overflow=20 or 16/32 (justify briefly; 8 concurrent clients → pool ≥ 8; the tenant row lock serialises chain writers so the pool mainly affects connection waits, not parallelism). Optionally a third config (e.g. batch-size or async ingest variant) if quick and informative — not required.
   Each run: fresh DB, 2,400 events, expect 0 errors + chains valid; record everything.
3. **Results JSON** `docs/benchmarks/pg-colocated-<date>.json`:
   `{ "format": "aegistrace-pg-colocated-bench-v1", "generated_at": ..., "environment": {host OS, docker version, postgres image, api image (+how obtained), network}, "probe": {"workers":8,"batches_per_worker":15,"batch_size":20,"events":2400}, "runs": [ {"name": "default", "pool": {"size":10,"max_overflow":20}, "result": <full load_test JSON>, "db_counts": {...}? }, {"name":"tuned", ...} ], "summary": {...}, "caveats": [...] }`
   If any run has errors or invalid chain, keep it in the JSON (honesty) and mark overall `ok:false`.
4. **BENCHMARK_METHODOLOGY.md §5c** (≈35–50 lines): setup (co-located network, image, migration, fresh DB per run), pool configs, numbers table (throughput, duration, p50/p95/p99, errors, chain valid) for each config, comparison vs the v0.8 round-trip-bound run (88 ev/s / p50 1.0 s), interpretation (why pool tuning has limited effect when chain appends serialise per tenant; remaining gap: Windows-host Docker Desktop VM ≈ Linux VM, not bare-metal; API workers=1 uvicorn), reproduction command (`python benchmarks/pg_colocated_bench.py ...`), caveats.

## Time/robustness
- Time-box ≈ 25 minutes. Start the image build early. If Docker build is impractically slow, reuse `aegistrace-backend:local` after verifying its version. If Docker fails entirely, do not invent numbers: set status **blocked** in the handoff with the failing command/stderr.
- Use `docker run --rm` / explicit cleanup in a `finally` block; confirm `docker ps -a | grep aegis-bench` is empty before finishing.
- Windows git-bash path quirks: pass Docker bind mounts as `C:/Users/shubh/...` (forward slashes) and set `MSYS_NO_PATHCONV=1` for `docker run -v` if paths get mangled.

## Result handoff `.ecc/handoffs/card-009-result.md`
Status; exact commands; image used (built vs reused); per-config numbers (ev/s, p50/p95, errors, chain valid); results JSON path; methodology section added; cleanup confirmation; caveats/open questions. Final chat summary ≤10 lines.
