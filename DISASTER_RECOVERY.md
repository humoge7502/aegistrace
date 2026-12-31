# Disaster Recovery

## State inventory (what must be recoverable)

| State | Location | Backup approach |
|---|---|---|
| Database (tenants, keys, graph, events, detections, certificates, audit, usage, jobs) | PostgreSQL (prod) / SQLite file (dev) | `pg_dump` + WAL archiving / PITR; SQLite: copy file while idle or `.backup` |
| Signing private keys | `AEGISTRACE_SIGNING_KEY_PATH` + sibling `<key_id>.pem` files | Separate encrypted backup/secret manager; restrict access |
| Environment configuration | `.env`/secret manager | Version in secret manager (never in git) |
| Evidence exports | Customer-side (bundles) | Customer's responsibility; self-contained and offline-verifiable |
| Console assets | built from `frontend/` | rebuild from tagged source |

## Objectives (recommended, not yet exercised here)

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
`docs/reports/pg-drill/` and `docs/reports/V0.8-REPORT.md`). PITR/WAL archiving is still
the operator's responsibility; the drill covers logical dump/restore, not PITR.

## Restore procedure

1. Provision the database: `createdb aegistrace`; restore dump/PITR to the target time.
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
- A full restore drill against production-like data has **not** been executed in this
  environment — mark it PENDING until run on your infrastructure.
