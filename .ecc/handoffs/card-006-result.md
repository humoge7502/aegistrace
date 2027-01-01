# Card 006 result — PostgreSQL PITR / WAL-archive restore drill

Status: **done** · Owner: `pg-pitr-work` (subagent) · Branch: `team/v0.10-orchestration` · Date: 2027-01-01 (UTC)

## Deliverables

| File | What |
|---|---|
| `scripts/pg_pitr_drill.py` (new) | Repeatable PITR drill: PG 16 Docker container `aegis-pitr-<hex>` + named archive volume, `alembic upgrade head`, phase-1 hash-chained seed, `pg_switch_wal`, `pg_basebackup`, target time `T`, phase-2 seed, primary stop, restore into second data dir with `recovery.signal` + `restore_command` + `recovery_target_time` + `recovery_target_action=promote`, promote, verify through app code, manifest, cleanup. |
| `docs/reports/pg-pitr-drill/aegistrace-pg-pitr-20270101T142746Z.json` (new) | Manifest from the **actual** successful run of the final script (`ok: true`). |
| `DISASTER_RECOVERY.md` (edited) | PITR section added (see below); old "PITR is operator responsibility / not drilled" wording replaced; "What has been verified" updated. |
| `.ecc/handoffs/card-006-result.md` | This handoff. |

No other files touched (no backend/app, tests, CHANGELOG/README, `.ecc` board files; no git commit/checkout/stash/reset run).

## Commands run (git-bash, repo root `C:\Users\shubh\Aegistrace`)

```bash
source .venv/Scripts/activate
python scripts/pg_pitr_drill.py --help          # exit 0, usage printed
python scripts/pg_pitr_drill.py                 # exit 0, ~46 s, manifest written
python -c "import ast; ast.parse(open('scripts/pg_pitr_drill.py', encoding='utf-8').read())"   # OK
docker ps -a --format '{{.Names}}' | grep aegis-pitr || echo "cleaned up"   # -> cleaned up
docker volume ls --format '{{.Name}}' | grep aegis-pitr || echo "no volumes"  # -> no volumes
```

`--help` exits 0. The real run exits 0 only when every assertion passed (`ok: true`); exit 1 =
assertions failed (manifest still written with `ok: false`), exit 2 = setup error (no manifest
written, container/volume removed).

## Manifest — key fields

`docs/reports/pg-pitr-drill/aegistrace-pg-pitr-20270101T142746Z.json` (`format: aegistrace-pg-pitr-drill-v1`)

| field | value |
|---|---|
| `created_at` | `2027-01-01T14:27:43.942535+00:00` |
| `postgres_image` / `postgres_version` | `postgres:16-alpine` / `PostgreSQL 16.16 on x86_64-pc-linux-musl …` (server_version_num 160016) |
| `docker_server_version` | `29.10.2` |
| `container` / `archive_volume` | `aegis-pitr-…` / `aegis-pitr-…-archive` (removed at the end) |
| `target_time` | `2027-01-01 14:27:28.034061+00` |
| `phase1_counts` | tenants 1, api_keys 2, policies 1, executions **2**, raw_events **8**, audit_log **3**, certificates 0, trust_decisions 0, detections 0 |
| `phase2_counts` (committed after T) | executions **3**, raw_events **12**, audit_log **5** (same others) |
| `restored_counts` (recovered to T) | executions **2**, raw_events **8**, audit_log **3** — identical to phase 1; phase-2 rows absent |
| `chains_valid` | `true` — restored `verify_all_chains`: raw_events checked 8 / head seq 8, audit_log checked 3 / head seq 3, `errors: []` |
| `wal_segments_archived` | `3` (`pg_stat_archiver`: archived_count 4, failed_count 0, last_archived_wal `000000010000000000000003`) |
| `recovered_in_recovery_false` | `true` (restored `pg_is_in_recovery: false`, timeline 2, port 55441) |
| `ok` | `true` (12/12 assertions — list in manifest `assertions`) |
| `cleanup` | `container_removed: true`, `archive_volume_removed: true` |
| `duration_seconds` | 45.85 |

Recovery evidence in the manifest (`recovery_log_excerpt`): `starting point-in-time recovery to
2027-01-01 14:27:28.034061+00` → `restored log file "000000010000000000000002/…3/…4" from archive` →
`consistent recovery state reached at 0/2000100` → `recovery stopping before commit of transaction 735,
time 2027-01-01 14:27:29.326481+00` (phase 2's commit, after T) → `redo done at 0/30041A0` →
`archive recovery complete` → `database system is ready to accept connections`.

## What the drill actually did (final script, as run)

1. `docker run -d --name aegis-pitr-<hex> --entrypoint /bin/sh -v <vol>:/archive -p 127.0.0.1:55440:5432 -p 127.0.0.1:55441:55441 postgres:16-alpine -c "exec sleep 86400"` (control process, so the primary can be stopped inside the container and the restored server started from the same container), then `initdb` as postgres + `postgresql.auto.conf`: `wal_level=replica`, `archive_mode=on`, `archive_command='test ! -f /archive/%f && cp %p /archive/%f'`, `max_wal_senders=3`, `wal_keep_size=64MB`, `port=5432`, `unix_socket_directories='/tmp'`; SCRAM host auth + a `host all all all scram-sha-256` line for the Docker bridge gateway (initdb `--auth-host` only writes 127.0.0.1/::1).
2. `python -m alembic -c alembic.ini upgrade head` (cwd `backend/`, `AEGISTRACE_DATABASE_URL=postgresql+psycopg://postgres:<throwaway>@127.0.0.1:55440/aegistrace_pitr`) — upgrades through `c9f4a1d7b2e3` (v0.9.3).
3. Phase 1 via `backend.app.domain.models`, `make_engine`/`make_session_factory`, `append_raw_event`, `append_audit`: `Tenant` + 2 `ApiKey` + `Policy`, 2 `Execution`s, 8 raw events (`execution.started`, `step.started`, `step.ended`, `execution.finished` ×2), 3 audit rows; `verify_all_chains` valid; counts snapshot; `pg_switch_wal()`; waited for the segment in `/archive`.
4. `pg_basebackup -D /var/lib/postgresql/restore-base -X stream -c fast` (as postgres, unix socket).
5. `T` = `to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS.US') || '+00'`; sleep 1.2 s; phase 2 (1 `Execution`, 4 raw events, 2 audit rows) committed strictly after T; counts snapshot; `pg_switch_wal()`; waited for archive (`pg_stat_archiver` archived_count 4, failed_count 0).
6. `pg_ctl -D /var/lib/postgresql/data stop -m fast` (primary down); `cp -a restore-base pgdata-restore` + chown/chmod 700; `touch recovery.signal`; appended `restore_command='cp /archive/%f %p'`, `recovery_target_time='<T>'`, `recovery_target_action='promote'`, `recovery_target_timeline='latest'`, `port=55441`, `archive_mode=off`; `pg_ctl -D pgdata-restore -l restore.log -w -t 120 start` as postgres.
7. Polled `pg_is_in_recovery()` on 127.0.0.1:55441 → `false`; `snapshot()` on the restored instance via SQLAlchemy: `verify_all_chains` valid, counts == phase 1, tenant present, timeline 2.
8. Manifest written; container (`docker rm -f -v`) and archive volume (`docker volume rm`) removed; no `aegis-pitr-` containers or volumes remain (`docker ps -a` / `docker volume ls` checked).

## Deviation from the card text (deliberate, evidence-backed)

The card said "take a base backup while phase-2 data exists". The script instead takes the base
backup **after phase 1 and before the target time T / phase 2** (step 3→4→5 above). Reason: a base
backup taken after the target cannot be recovered to a time before the backup's own redo point.
Verified with a scratch variant of the same script (base backup moved after phase 2, `--out` to a
temp dir, container kept just long enough to read the log):

- restored instance refused to start: `pg_ctl: could not start server`
- restore log: `starting backup recovery with redo LSN 0/3000028 …` → `consistent recovery state
  reached at 0/3000100` → `redo done at 0/4000060` → **`FATAL: recovery ended before configured
  recovery target was reached`**

So the "backup after phase-2" order cannot produce an `ok: true` manifest on PostgreSQL 16.16; the
drill keeps the card's essence (phase-1 state survives, phase-2 rows after T are absent) with the
only ordering PostgreSQL accepts. The scratch variant wrote no manifest into the repo; its temp
container and volume were removed (`docker rm -f -v`, `docker volume rm`). This limitation is
documented in the script docstring, in the manifest notes, and in `DISASTER_RECOVERY.md`.

## Cleanup confirmation

- `docker ps -a --format '{{.Names}}' | grep aegis-pitr` → **no matches** ("cleaned up").
- `docker volume ls --format '{{.Name}}' | grep aegis-pitr` → **no matches**.
- Ports 55440/55441 free again. Only containers/volumes created by the drill (by exact name) were
  ever removed; existing containers (`pg16-4284`, `qtrust-*`, `livingfrontier-*`, `redact-*`,
  `medi`, …) were listed once read-only (`docker ps -a --format '{{.Names}}'`) and never touched.
- The manifest stays in `docs/reports/pg-pitr-drill/`; intermediate manifests from earlier script
  revisions were deleted so only the manifest from the final script remains.

## What DISASTER_RECOVERY.md now says

- Backup-tooling paragraph: keeps the logical-dump drill result, drops "PITR/WAL archiving is
  still the operator's responsibility; the drill covers logical dump/restore, not PITR" and points
  to the new PITR section.
- New section **"PostgreSQL PITR (WAL archiving → restore to a point in time)"**:
  - *What WAL archiving needs in production*: `wal_level=replica` + `archive_mode=on` +
    `archive_command` to durable off-host storage (idempotent, fails loudly), `archive_timeout`,
    `max_wal_senders` / `wal_keep_size` (or monitored slots), monitoring
    `pg_stat_archiver.failed_count` / `last_archived_wal` / `last_failed_wal` and `pg_wal` growth,
    scheduled base backups kept with their WAL, keys/env as separate backups.
  - *Restore-to-time procedure* (10 steps): choose T → pick a base backup that predates T →
    fresh instance → unpack → `recovery.signal` → `postgresql.auto.conf` with `restore_command`,
    `recovery_target_time`, `recovery_target_action='promote'`, `recovery_target_timeline`,
    distinct `port`, `archive_mode=off` → start and read the log for the expected sequence →
    confirm `pg_is_in_recovery()=false` + new timeline → `alembic upgrade head` + chain verify →
    keep the old primary offline.
  - *Running the drill*: commands, what each step does, exit codes (0/1/2), options, cleanup
    behaviour, `aegis-pitr-` namespace only.
  - *Recorded drill result*: table of the manifest fields (target_time, phase1/phase2/restored
    counts, chains_valid, wal_segments_archived, recovered_in_recovery_false) + the
    "recovery stopping before commit of transaction 735" log line, citing
    `docs/reports/pg-pitr-drill/aegistrace-pg-pitr-20270101T142746Z.json`.
  - *Production caveats*: single-node local Docker drill; archive to durable storage +
    `archive_timeout` + `pg_stat_archiver` alerts; base backup must predate the target (with the
    observed FATAL message); managed-PG PITR is the provider's feature; not covered: cross-region
    failover / streaming standbys / key backup / archive retention; PITR rewinds retention floors
    and `erasure_log`.
- "Restore procedure" step 1 now mentions the PITR path; "What has been verified" adds the PITR
  drill result and keeps production restore marked PENDING until run on real infrastructure.
- Objectives heading changed to "recommended; the PITR path is drilled locally — see below".

## Caveats

- Local single-node Docker drill on a throwaway container with a throwaway password and a Docker
  volume as `/archive`; it proves the procedure and that hash chains verify after PITR, not that a
  production archive is durable/off-host/monitored.
- Drill runs `initdb` itself under a `sleep` control process instead of the image's entrypoint
  (so `pg_ctl stop` on the primary does not exit the container and the restored instance can be
  started inside it); `archive_command` and recovery settings live in `postgresql.auto.conf`.
- The restored instance has `archive_mode=off` so it never tries to re-archive the old timeline.
- Drill runtime ~40–50 s locally (needs Docker + local `postgres:16-alpine`; no network needed).
- One script-revision issue worth knowing: the first passing run (`…141413Z`) predated two small
  hardening edits (`wait_for_archive` now checks the archive file because `pg_basebackup` also
  archives a `.backup` history file that can be reported as `last_archived_wal`; timeline read via
  `pg_control_checkpoint().timeline_id` since PG 16 has no `timeline_id()` function). The committed
  manifest `…142746Z` is from the final script.
