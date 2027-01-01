# Card 009 — Result handoff

Status: **completed** (all gates green: 2 x 2,400-event runs, 0 errors, both chains valid)

## What ran
- Harness: `benchmarks/pg_colocated_bench.py` (new) — creates network `aegis-bench-net-<id>`, PG16 container `aegis-bench-db-<id>-<cfg>`, Alembic migration one-shot, API container `aegis-bench-api-<id>-<cfg>` from `aegis-bench-api:v0.9.3` (built from `deploy/Dockerfile.backend`), probe client `aegistrace-backend:local` running `benchmarks/load_test.py` on the same network. Fresh database per run (drop/recreate + remigrate).
- Pool configs on fresh DBs:
  - default: pool_size=10 / max_overflow=20 (env unset)
  - tuned: pool_size=16 / max_overflow=32

## Per-config results (2,400 events each; 8 workers x 15 batches x 20)

| config | pool | duration | ev/s | p50 / p95 / p99 latency | errors | chains valid |
|---|---|---|---|---|---|---|
| default | 10 / 20 | 28.92 s | 83.0 | 1.62 s / 2.45 s / 7.22 s | 0 | raw + audit true (2,400 rows) |
| tuned | 16 / 32 | 27.82 s | 86.3 | 1.67 s / 2.45 s / 5.41 s | 0 | raw + audit true (2,400 rows) |

vs v0.8 round-trip-bound baseline: 88 ev/s, p50 ~1.0 s. Co-location did not materially change throughput; pool tuning within noise (single-worker uvicorn, tenant row-lock serialises chain writers).

## Files owned (only these)
- NEW `benchmarks/pg_colocated_bench.py` (repeatable harness; `--help` works)
- NEW `docs/benchmarks/pg-colocated-2027-01-01.json` (all configs + metadata)
- Appended subsection `5c. Co-located PostgreSQL probe (v0.10)` to `BENCHMARK_METHODOLOGY.md`
- NEW `.ecc/handoffs/card-009-result.md` (this file)

No backend/app code, tests, other docs, CHANGELOG/README, or `.ecc` board files touched. Image `aegistrace-backend:local` reuses notes: it reports version 0.9.0 at `/healthz` (not 0.9.3), so `aegis-bench-api:v0.9.3` was built from `deploy/Dockerfile.backend` per card rules.

## Commands
```
export MSYS_NO_PATHCONV=1
python benchmarks/pg_colocated_bench.py \
  --api-image aegis-bench-api:v0.9.3 \
  --api-key at_bench_admin_key_pgcoloc \
  --out docs/benchmarks/pg-colocated-2027-01-01.json
```

## Cleanup
All `aegis-bench-*` containers and `aegis-bench-net-*` networks removed via harness `finally` blocks after each run. Confirmed none remain (`docker ps -a | grep aegis-bench` empty). Other containers/images untouched.

## Caveats / open questions
- Same Docker Desktop VM hosts PG + API + client (not bare metal); numbers are regression signals, not capacity guarantees.
- uvicorn single worker; tenant row lock serialises chain writers, so pool size affects connection wait, not append parallelism.
- Co-located Linux run (~83 ev/s) is essentially on par with / slightly below v0.8 Windows-host round-trip run (88 ev/s); treat as consistency signal, not a performance win.
- Prebuilt `aegistrace-backend:local` reports 0.9.0; run used rebuilt 0.9.3 image — note if reused elsewhere.
