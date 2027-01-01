# Disaster Recovery

## State inventory (what must be recoverable)

| State | Location | Backup approach |
|---|---|---|
| Database (tenants, keys, graph, events, detections, certificates, audit, usage, jobs) | PostgreSQL (prod) / SQLite file (dev) | `pg_dump` + WAL archiving / PITR; SQLite: copy file while idle or `.backup` |
| Signing private keys | `AEGISTRACE_SIGNING_KEY_PATH` + sibling `<key_id>.pem` files | Separate encrypted backup/secret manager; restrict access |
| Environment configuration | `.env`/secret manager | Version in secret manager (never in git) |
| Evidence exports | Customer-side (bundles) | Customer's responsibility; self-contained and offline-verifiable |
| Console assets | built from `frontend/` | rebuild from tagged source |

## Objectives (recommended; the PITR path is drilled locally — see below)

- **RPO**: ≤ 15 min with Postgres WAL/PITR (or last dump for SQLite).
- **RTO**: ≤ 2 h for a single-region restore (rebuild containers, restore DB + keys, run
  migrations, verify chains).
- **Verification**: restore to a staging host and run `GET /api/v1/evidence/chain/verify`,
  `pytest backend/tests -q`, and a clean `python demo/killer_demo.py` against the restored DB copy.

## Backup tooling (SQLite path, v0.3)

```bash
# hot backup + manifest + optional key directory copy
python scripts/backup_restore.py backup --db backend/data/aegistrace.db --out backups/ --keys-dir backend/keys
# verify integrity, manifest digest and hash chains from the backup file
python scripts/backup_restore.py verify --backup backups/aegistrace-<ts>.db --manifest backups/aegistrace-<ts>.manifest.json --verify-chains
# restore into a new location (refuses on digest mismatch; --force to overwrite)
python scripts/backup_restore.py restore --manifest backups/aegistrace-<ts>.manifest.json --target restored.db
```
The automated drill (`backend/tests/test_backup_restore.py`) covers: backup → erase execution
→ verify chains from the backup → restore → erased row present → tamper detection → CLI.
PostgreSQL: `scripts/pg_restore_drill.py` drills `pg_dump --format=custom` → restore into a
sibling database → row-count comparison + hash-chain verification, writing an
`aegistrace-pg-restore-drill-v1` manifest. Verified locally against PostgreSQL 16 (3
executions, 12 raw events, 4 audit rows restored; counts match, chains valid — see
`docs/reports/pg-drill/` and `docs/reports/V0.8-REPORT.md`). That covers the logical
dump/restore path only; point-in-time recovery (WAL archiving + base backup + replay to a
target time) is covered by the section below.

## PostgreSQL PITR (WAL archiving → restore to a point in time)

The logical dump drill above restores the state at dump time. To recover to an arbitrary
point — just before a bad migration, a wrong `DELETE`, or writes made with a compromised
key — PostgreSQL needs **continuous WAL archiving plus a base backup**: the base backup
supplies the data files, the archived WAL segments replay forward, and `recovery_target_time`
stops the replay at the chosen instant and promotes the instance.

### What WAL archiving needs in production

- `wal_level = replica` (or `logical`) and `archive_mode = on`, with an `archive_command`
  (or `archive_library`) that ships **every** completed segment to durable storage that is
  independent of the database host — an object store with versioning/immutability, or a
  dedicated backup host. Local disk on the database host (or a Docker volume on the same
  machine) is a staging area, not a backup.
- The archive command must be idempotent and fail loudly: `test ! -f <dest>/%f && cp %p
  <dest>/%f` (or an object-store PUT that tolerates "already exists"). A non-zero exit makes
  PostgreSQL retry and records the failure in `pg_stat_archiver`.
- `archive_timeout` (e.g. `60s`) bounds the RPO in quiet periods: a segment is only archived
  when it fills up or is switched, so a low-traffic database can sit on unarchived WAL.
- `max_wal_senders ≥ 1` for `pg_basebackup` (and streaming standbys); `wal_keep_size` (or a
  replication slot, which must be monitored) must cover the duration of a base backup so the
  segments it needs are not recycled before it finishes.
- Monitor `pg_stat_archiver`: `failed_count` must stay at 0, `last_archived_wal` /
  `last_archived_time` must keep moving, `last_failed_wal` must be empty. Alert on `pg_wal`
  growth (archiving stuck → the primary eventually stops accepting writes).
- Schedule base backups (`pg_basebackup -X stream -c fast`, or a tool such as pgBackRest /
  WAL-G that adds retention and verification) and keep each base backup together with the
  WAL from its start LSN onward. Pruning the archive invalidates every older base backup.
- Signing keys and environment configuration are separate backups (see the state inventory) —
  PITR recovers the database only.

### Restore-to-time procedure

1. **Choose the target time `T`** (UTC) — normally just before the incident (e.g. before the
   first commit of a bad statement). Confirm the archive holds WAL beyond `T`.
2. **Pick a base backup taken *before* `T`** — the latest such backup; an older one is fine,
   replay from the archive bridges the gap. A base backup taken *after* `T` cannot be
   recovered to `T` (see the caveat below).
3. Provision a **fresh** PostgreSQL 16 instance / data directory. Never restore over the
   original `PGDATA`; if the old primary survived, keep it isolated.
4. Copy/unpack the base backup into the new data directory (`chown` to `postgres`, mode `0700`).
5. Create the recovery signal file: `touch <new PGDATA>/recovery.signal`.
6. Configure recovery in `<new PGDATA>/postgresql.auto.conf` (or a conf include):

   ```conf
   restore_command = 'cp /archive/%f %p'      # production: fetch from the durable archive, e.g. wal-g wal-fetch %f %p
   recovery_target_time = '2026-12-31 14:27:28.034061+00'
   recovery_target_action = 'promote'
   recovery_target_timeline = 'latest'
   port = 55441                               # distinct from the failed primary
   archive_mode = off                         # the recovered node must not re-archive the old timeline
   ```

   `restore_command` must copy the requested WAL file to `%p` and exit non-zero when it is
   missing, so recovery retries / fails visibly instead of silently skipping WAL.
7. Start the server (`pg_ctl -D <new PGDATA> -l <log> start`, or the service manager) and read
   the log, in order: `starting point-in-time recovery to <T>`, `restored log file "..." from
   archive`, `consistent recovery state reached`, `recovery stopping before commit of
   transaction <xid>, time <ts>` (a commit **after** `T` — replay stops just before it),
   `selected new timeline ID: 2`, `archive recovery complete`, `database system is ready to
   accept connections`.
8. Confirm promotion: `SELECT pg_is_in_recovery()` → `false`; `SELECT timeline_id FROM
   pg_control_checkpoint()` shows the new timeline (2); the restored rows stop at `T`.
9. Point the application at the restored instance, run `alembic upgrade head` (idempotent at
   head) if the backup predates a migration, then verify: `/readyz`,
   `GET /api/v1/evidence/chain/verify` → `valid=true`, row counts and tenants as expected.
   Finish with the steps in "Restore procedure" below (signing keys, workers).
10. Keep the old primary offline. Do not start it on the same timeline; rebuild it from the
    restored instance (or reattach it with `pg_rewind`) after an explicit decision.

### Running the drill

```bash
cd /path/to/Aegistrace && source .venv/Scripts/activate   # .venv has psycopg v3, SQLAlchemy, alembic
python scripts/pg_pitr_drill.py --help
python scripts/pg_pitr_drill.py        # ~45 s; writes docs/reports/pg-pitr-drill/aegistrace-pg-pitr-<UTC>.json
```

The drill is self-contained: it creates one throwaway Docker container (`aegis-pitr-<hex>`,
from the locally present `postgres:16-alpine` image) with a named archive volume mounted at
`/archive` and host ports 55440 (primary) / 55441 (restored instance), and removes that
container and volume when it finishes (`--keep-container` leaves them for debugging). Only
containers/volumes in the `aegis-pitr-` namespace are touched. Steps:

1. `initdb` a primary data dir with `wal_level=replica`, `archive_mode=on`,
   `archive_command='test ! -f /archive/%f && cp %p /archive/%f'`, `max_wal_senders=3`,
   `wal_keep_size=64MB`; run `alembic upgrade head` against it.
2. Seed **phase 1** through the app's own code: `Tenant`/`ApiKey`/`Policy`, 2 `Execution`
   rows, 8 hash-chained `raw_events` (`append_raw_event`) and 3 chained `audit_log` rows
   (`append_audit`); verify with `verify_all_chains`.
3. `pg_switch_wal()`, wait for that segment in `/archive`, take the base backup (`pg_basebackup
   -D /var/lib/postgresql/restore-base -X stream -c fast`), record the target time `T`
   (`now()` in UTC), sleep ~1 s, commit **phase 2** (1 execution, 4 raw events, 2 audit rows —
   strictly after `T`), `pg_switch_wal()` again, wait for the archive.
4. Stop the primary (`pg_ctl stop -m fast`). Copy the base backup to a second data dir, add
   `recovery.signal` plus `restore_command` / `recovery_target_time = T` /
   `recovery_target_action = promote` / `port = 55441`, and start it with `pg_ctl`.
5. Poll until `pg_is_in_recovery()` is false, then verify **through the app code**:
   `verify_all_chains` valid on the restored instance, restored row counts equal the phase-1
   counts (phase-2 rows absent), tenant present.
6. Write the `aegistrace-pg-pitr-drill-v1` manifest to `--out` (default
   `docs/reports/pg-pitr-drill/`) and exit 0 only when every assertion passed (`ok: true`).
   Exit 1 = assertions failed (manifest written with `ok: false`), exit 2 = setup error (no
   manifest). Options: `--out`, `--docker-image`, `--primary-port`, `--restore-port`,
   `--container-name`, `--keep-container`.

### Recorded drill result

`docs/reports/pg-pitr-drill/aegistrace-pg-pitr-20270101T142746Z.json` — `ok: true`,
PostgreSQL 16.16 (`postgres:16-alpine`), Docker 29.10.2, run time 45.85 s:

| field | value |
|---|---|
| `target_time` | `2027-01-01 14:27:28.034061+00` |
| `phase1_counts` | 1 tenant, 2 API keys, 1 policy, 2 executions, **8 raw_events**, **3 audit_log** |
| `phase2_counts` (committed after T) | 3 executions, **12 raw_events**, **5 audit_log** |
| `restored_counts` (recovered to T) | 1 tenant, 2 API keys, 1 policy, 2 executions, **8 raw_events**, **3 audit_log** — equals phase 1, phase-2 rows absent |
| `chains_valid` | `true` (restored: 8 raw events checked, head seq 8; 3 audit rows checked, head seq 3) |
| `wal_segments_archived` | 3 (`pg_stat_archiver`: `archived_count` 4, `failed_count` 0) |
| `recovered_in_recovery_false` | `true` (restored timeline 2, port 55441) |

The recovery log captured in the manifest shows replay stopping at the target:
`recovery stopping before commit of transaction 735, time 2027-01-01 14:27:29.326481+00`
(phase 2's commit, ~1.3 s after `T`), then `archive recovery complete`. The drill container
and archive volume were removed at the end of the run (`cleanup.container_removed: true`,
`cleanup.archive_volume_removed: true`).

### Production caveats

- **Single-node local Docker drill.** The archive is a Docker volume on the same machine, the
  password is throwaway, and the run takes under a minute. It proves the procedure and that
  the application's hash chains verify after a PITR — not that your production archive is
  durable, off-host or monitored.
- **Archive to durable storage.** WAL archiving to local disk / a local volume is not a
  backup. Ship segments off-host (object store with versioning/immutability, or a backup
  host), set `archive_timeout`, and alert on `pg_stat_archiver.failed_count`,
  `last_failed_wal` and a stalled `last_archived_time`.
- **The base backup must predate the target.** A variant of the drill that ran `pg_basebackup`
  after phase 2 had committed could not be recovered to `T`: the restored instance failed to
  start with `FATAL: recovery ended before configured recovery target was reached`
  (PostgreSQL 16.16), and even a promotion would have carried the post-target heap tuples
  already present in the backup's pages. Keep base backups frequent enough that one always
  predates the point you might need to recover to, and keep the WAL that follows it.
- **Managed PostgreSQL** (RDS, Cloud SQL, Azure Database, …): PITR is the provider's
  continuous-backup + restore-to-timestamp feature; the steps above do not apply. Drill the
  provider's restore-to-new-instance flow and the verification in "Restore procedure".
- **Not covered by the drill**: cross-region failover, streaming standbys / automatic
  failover (none are built in — see failure-mode notes), backup of signing keys, and
  retention/pruning policy of the WAL archive. A PITR rewinds everything, including retention
  floors and `erasure_log` rows recorded after `T` — tell investigators about the rollback
  window.

## Restore procedure

1. Provision the database: `createdb aegistrace`; restore the dump, or PITR to the target
   time (see "PostgreSQL PITR" above).
2. Restore signing keys to `AEGISTRACE_SIGNING_KEY_PATH` directory (files `<key_id>.pem`,
   permissions 0600). The `signing_keys` table stores only public PEMs, so a DB-only restore
   can verify old certificates but cannot issue new ones with old keys — without the key
   files you must rotate to a new key (old certificates remain valid if you still hold the
   public key; the registry keeps public PEMs in the DB).
3. Deploy backend with the same env; run `alembic upgrade head` (idempotent at head).
4. Verify: `/readyz`; `GET /api/v1/evidence/chain/verify` (expect `valid=true`);
   check a known certificate via `POST /api/v1/certificates/{serial}/verify`.
5. Restart workers (`python -m backend.app.collect.worker`) if async ingestion is used;
   check `ingest_jobs` for stuck `processing` rows (a crashed worker leaves jobs in
   `processing` — reset them to `queued` manually by SQL after confirming no worker holds them).

## Key-loss scenarios

| Scenario | Effect | Response |
|---|---|---|
| DB restored, key files intact | full recovery | none |
| DB restored, key files lost | old certs still verify (public PEMs in registry) but cannot sign with old key | `POST /keys/rotate`; new certificates use the new key; old certificates stay valid |
| Key files leak | attacker can sign arbitrary certificates claiming to be AegisTrace | rotate, then revoke the leaked key; verification of that key's certificates fails; publish new key |
| DB lost, keys intact | restore DB from backup; current signing key continues | verify chains; accept that events after last backup are lost |

## Failure-mode notes

- **SQLite** is single-host: back up with `.backup`/file copy at quiescence; do not rely on
  copying while writes are active.
- **Ingestion queue**: if the worker dies mid-job the job stays `processing`; re-queue
  (`UPDATE ingest_jobs SET status='queued', attempts=attempts+1 WHERE status='processing' AND started_at < now() - interval '10 minutes'`).
  `event_id` idempotency makes re-processing safe if clients sent event ids.
- **Chain floor/erasure**: if a database restore rewinds past a retention run or erasure,
  chain verification against the restored state is still internally consistent with the
  restored tenant row. Communicate the rollback window to investigators.
- **No HA built in**: the modular monolith scales vertically; multi-instance requires
  PostgreSQL + external workers + shared rate limiting (see `DEPLOYMENT.md §4`).

## What has been verified in this repository

- Migration upgrade from a v0.1 database with a legacy row + zero drift (`scripts/check_migrations.py`).
- Retention/Erasure keep chain verification valid (tests in `backend/tests/test_evidence.py`).
- PostgreSQL logical restore drill: `pg_dump` → sibling database → counts match + chains valid
  (`docs/reports/pg-drill/`, `scripts/pg_restore_drill.py`).
- PostgreSQL PITR drill (`scripts/pg_pitr_drill.py`): WAL archiving → `pg_basebackup` →
  restore to `recovery_target_time` → promote, verified through `verify_all_chains` and row
  counts (`docs/reports/pg-pitr-drill/aegistrace-pg-pitr-20270101T142746Z.json`, `ok: true`).
  This is a local single-node Docker drill; a restore exercise on your production PostgreSQL
  (managed or self-hosted) against the real WAL archive is still PENDING until run on your
  infrastructure.
