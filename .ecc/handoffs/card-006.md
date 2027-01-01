# Card 006 — PostgreSQL PITR / WAL-archive restore drill

Owner: `pg-pitr-work` (subagent) · State: running · Branch: `team/v0.10-orchestration` · Integrator: coordinator

## Context
Repo `C:\Users\shubh\Aegistrace` (Windows, git-bash). Docker is installed and working (`docker` on PATH; PostgreSQL image `postgres:16-alpine` is already pulled locally). Python venv at `.venv` has `psycopg[binary]` (psycopg v3), SQLAlchemy, alembic. Backend code:
- `backend/app/core/db.py`: `make_engine(url)` normalises `postgresql://` → `postgresql+psycopg://`, `make_session_factory(engine)`.
- Migrations: `cd backend && AEGISTRACE_DATABASE_URL=... python -m alembic -c alembic.ini upgrade head` (or `alembic upgrade head` from `backend/`).
- Hash-chained data: `backend/app/evidence/chain.py` has `append_raw_event(...)`, `append_audit(...)`, `verify_all_chains(session, tenant_id)`; `backend/app/collect/ingest.py` has `process_event(session, tenant_id, event)` with `backend/app/collect/schemas.py::EventIn`. Tables needed: `models.Tenant`, `models.ApiKey`, `models.Policy` (see `backend/tests/conftest.py::provisioned` for a minimal tenant setup pattern; copy the pattern into your script using `backend.app.domain.models` + `backend.app.core.security.hash_api_key`).
- Existing logical-backup drill for reference: `scripts/pg_restore_drill.py` (v0.8). `DISASTER_RECOVERY.md` currently says PITR/WAL archiving is operator responsibility.

**Do not touch other Docker containers.** Existing containers belonging to other work (`pg16-4284`, `qtrust-*`, `livingfrontier-*`, `redact-*`, `medi`, etc.) must never be stopped/removed/inspected destructively. Use your own prefix `aegis-pitr-` and only manage containers/networks/volumes you created. Use host port **55440** (and 55441 for the restored instance inside the container if needed) and pick non-conflicting names. Never print or commit real credentials beyond throwaway local ones (use `POSTGRES_PASSWORD=<throwaway>`; docs must use placeholders).

## Files you own (only these)
- NEW `scripts/pg_pitr_drill.py` (repeatable drill script, `python scripts/pg_pitr_drill.py --help` works)
- `DISASTER_RECOVERY.md` — replace the "PITR is operator responsibility / not drilled" wording with a concrete PITR procedure + drill usage + recorded result + production caveats.
- NEW `docs/reports/pg-pitr-drill/<manifest>.json` — manifest from the **actual** run (do not hand-write results).
- `.ecc/handoffs/card-006-result.md` (result handoff).
Do NOT touch backend/app code, tests, other docs, docker-compose, versions, CHANGELOG/README, `.ecc` board files. Never run `git commit/checkout/stash/reset`.

## What the drill must actually do (against PG 16 in Docker)
1. Start a PostgreSQL 16 container (prefix `aegis-pitr-…`) with WAL archiving enabled, e.g. command args `-c wal_level=replica -c archive_mode=on -c archive_command='test ! -f /archive/%f && cp %p /archive/%f' -c max_wal_senders=3 -c wal_keep_size=64MB`, with an archive directory (container path `/archive` backed by a docker volume or host bind) and a superuser password. Wait until `pg_isready`.
2. Run `alembic upgrade head` against it (from `backend/`, env `AEGISTRACE_DATABASE_URL=postgresql+psycopg://postgres:<pw>@127.0.0.1:55440/<db>`).
3. Seed hash-chained data via the app's own helpers: create tenant + policy (+ optional API key), then ingest/append **phase-1** events (e.g. 2 executions, ~8 raw events + 1-2 audit rows via `append_audit`), commit. Verify `verify_all_chains` valid. Remember the chain counts.
4. Force a WAL switch (`SELECT pg_switch_wal()`), record a **target time** `T` (select `now()` on the primary) strictly between phase-1 and phase-2, sleep ~1s, then insert **phase-2** events (e.g. another execution, ≥4 raw events) and `pg_switch_wal()` again. Phase-2 rows must be *after* T.
5. Take a base backup (`pg_basebackup -D /restore-base -X stream -c fast`) while phase-2 data exists.
6. Stop the primary container (or stop postgres inside it). Prepare the restored data dir from the base backup (copy to e.g. `/pgdata-restore`, chown postgres) and configure recovery: create `recovery.signal`, append to `postgresql.auto.conf`:
   `restore_command = 'cp /archive/%f %p'`, `recovery_target_time = '<T with timezone>'`, `recovery_target_action = 'promote'`, and a distinct port (e.g. `port = 55441`) plus `unix_socket_directories` as needed.
7. Start a second postgres server from that data dir inside the container (e.g. `docker exec -u postgres <c> pg_ctl -D /pgdata-restore -l /tmp/restore.log start`), wait for promotion/recovery end (`pg_isready -p 55441`, poll `SELECT pg_is_in_recovery()` false / check log).
8. Verify restored state **through the app code**: connect via SQLAlchemy (`postgresql+psycopg://postgres:<pw>@127.0.0.1:<mapped or docker-exec port>`) — if port 55441 is not published to the host, easiest is to publish both 55440 and 55441 when creating the container (`-p 55440:55440 -p 55441:55441` and set `port` in postgres config accordingly for the restored node). Assertions:
   - `verify_all_chains(session, tenant_id)` → `valid` true;
   - restored raw-event/audit counts equal the **phase-1** counts (pre-target state), i.e. phase-2 rows are **absent**;
   - tenant row exists.
9. Write a manifest JSON to `docs/reports/pg-pitr-drill/` (e.g. `aegistrace-pg-pitr-<UTC stamp>.json`) with format `aegistrace-pg-pitr-drill-v1`: created_at, postgres image/version, target_time, phase1_counts, phase2_counts, restored_counts, chains_valid, wal_segments_archived, recovered_in_recovery_false, ok (true only if all assertions passed), notes. The script should print the manifest and exit 0 only when ok.
10. Cleanup your container + any volumes/networks you created at the end (script flag `--keep-container` optional for debugging); the manifest stays.

Make the script robust: `subprocess.run(..., check=True)` with captured stderr surfaced on failure; unique container name per run (`aegis-pitr-<hex>`); clear error messages; `--out` default `docs/reports/pg-pitr-drill`; `--docker-image postgres:16-alpine`. It's fine if runtime is 1–4 minutes. Time-box total work to ~25 minutes; if the environment blocks a full PITR (e.g. Docker volume/perm issues you cannot resolve), do NOT fake a manifest: write the handoff with status **blocked**, the exact failing command + stderr, and what partial evidence exists (e.g. WAL archiving proven).

## DISASTER_RECOVERY.md
Add/replace a "PostgreSQL PITR" section: what WAL archiving needs in production (durable archive storage, `archive_timeout`, monitoring `pg_stat_archiver`), step-by-step restore-to-time procedure (`pg_basebackup` + `restore_command` + `recovery_target_time` + promote), how to run `scripts/pg_pitr_drill.py`, what the local drill proved (counts + chains, cite manifest file), and explicit caveats: single-node local Docker drill; archive to durable storage and PITR on managed PG remain operator responsibilities; the drill does not cover cross-region failover.

## How to run / test
```bash
cd /c/Users/shubh/Aegistrace && source .venv/Scripts/activate
python scripts/pg_pitr_drill.py --help
python scripts/pg_pitr_drill.py            # the real drill; inspect output manifest
python -c "import ast; ast.parse(open('scripts/pg_pitr_drill.py', encoding='utf-8').read())"
docker ps -a --format '{{.Names}}' | grep aegis-pitr || echo "cleaned up"
```
(Docker pulls need no network — `postgres:16-alpine` is present locally; use `docker image inspect postgres:16-alpine` to confirm.)

## Result handoff `.ecc/handoffs/card-006-result.md` must contain
- Status (done/blocked), exact commands run, the manifest path + key fields (target_time, phase1/phase2/restored counts, chains_valid, wal_segments_archived, ok), cleanup confirmation (no `aegis-pitr-` containers left), what DISASTER_RECOVERY now says, caveats. Final chat summary ≤10 lines.
