# Benchmark Methodology

AegisTrace ships three benchmark families. All are reproducible with one command and write
result JSON to `docs/benchmarks/`. **Read the threats to validity before citing numbers.**

## 1. AttackBench — expected-vs-observed deviation engine

File: `benchmarks/attackbench/run_attackbench.py` → `docs/benchmarks/attackbench-results.json`.

- **Fixtures**: 14 attack scenarios + 3 benign controls. All are harmless local
  simulations: components are metadata records; "tampering" = emitting events whose
  observed digest/step/prompt differs from the registered baseline.
- **Detection definition**: an attack is detected when the finished execution is NOT
  `TRUSTED` (integrity event fired, certificate rejected, or post-hoc invalidation/revocation
  for the historical-compromise scenario).
- **Isolation**: each scenario runs against a fresh in-process engine + SQLite database.
- **Metrics**: TP/FN/FP/TN, precision, recall, accuracy.
- **Latest committed result**: 14/14 attacks, 3/3 benign, P=R=Accuracy=1.0.

## 2. DetectionBench — runtime threat-detection engine

File: `benchmarks/attackbench/run_detection_bench.py` → `docs/benchmarks/detection-bench-results.json`.

- **Fixtures**: 12 attack scenarios, each mapped to the expected rule id(s); 4 benign
  controls (clean expected run, first run of a new agent, ordinary tool call, deterministic
  repeat of 2 runs).
- **Detection definition**: attack = the expected rule id fires on the target execution;
  benign false positive = *any* rule fires.
- **Also recorded**: wall time to ingest+process the detection-triggering execution
  (`detection_processing_ms_median/max`; median ~27 ms, max ~60 ms on the dev machine).
- **Latest committed result**: 14/14 attacks, 4/4 benign, P=R=Accuracy=1.0.

## 3. Baseline comparison (capability-level ablation)

File: `benchmarks/baseline_comparison.py` → `comparison-results.json`, `comparison.md`.

Compares simplified strategies on the same 17 AttackBench fixtures: SBOM-only,
digest-attestation-only, provenance-without-expectations, and the full AegisTrace pipeline.
Earlier milestone result: recall 0.36 / 0.64 / 0.0 / 1.0 respectively. These are *our own*
simplified baselines, not competitors' products; do not cite as competitor benchmarks.

## 4. Performance harness

File: `benchmarks/perf_benchmark.py` → `docs/benchmarks/perf-results.json`.

- Single machine, single process, SQLite, in-process engine (no HTTP overhead).
- Workload: 200 complete executions (model/retrieval/mcp/tool steps + prompt + output),
  then compromise one component and measure propagation over 200 executions/outputs/certs,
  then impact query.
- Typical numbers observed across runs on the dev machine (they vary run to run):
  ingestion ~180–250 events/s, per-execution avg ~32–44 ms, p95 ~42–60 ms, compromise
  propagation ~170–420 ms, impact query ~60–102 ms, DB ~4.2 MB. Read the committed JSON for
  the latest recorded run.
- Ingestion throughput dropped from v0.1 (~490 ev/s) because v0.2 adds per-event hash
  chaining, detection evaluation and prior-execution queries per finish. That trade-off is
  deliberate and measured here.

## 5. Concurrent ingest probe

`benchmarks/load_test.py` drives N async workers posting event batches (one execution per
batch: started, step.ended×17, output.produced, finished for a 20-event batch) against a
running backend, then calls `/api/v1/evidence/chain/verify`. It reports throughput, latency
percentiles, error count and chain validity after the run. The API key must have ingest
rights. Results from the recorded run are in `docs/benchmarks/load-results.json`.

Recorded run (2026-12-31, local SQLite with WAL + 30 s busy timeout, 8 workers × 15 batches
× 20 events):

| metric | value |
|---|---|
| requests / events accepted / errors | 120 / 2,400 / 0 |
| duration | 6.38 s |
| throughput | 376 events/s |
| latency p50 / p95 / p99 / max | 53 ms / 2.12 s / 3.19 s / 4.65 s |
| raw chain valid after (rows checked) | true (2,400) |
| audit chain valid after | true |

**Reading the numbers:** SQLite serialises writers through a single database write lock, so
concurrent requests queue (the long p95/p99 tail is lock queueing, and the aggregate
throughput is close to the single-writer rate). This is a correctness/consistency probe for
the default local configuration, **not** a PostgreSQL benchmark. It exposed a real
concurrency defect before v0.6: with 8 parallel clients all 120 requests returned 200 but
the chain verify failed (raw head seq 300 for 2,400 events — duplicate sequence numbers and
broken `prev_hash` links) because writers read the chain head before acquiring a write lock.
The fix (`_locked_tenant` flushes and takes the tenant write lock before reading) made the
probe pass with chains valid; `backend/tests/test_concurrency.py` is the regression test.

### 5b. PostgreSQL probe (v0.8)

Same harness (`benchmarks/load_test.py`) against PostgreSQL 16 (`postgres:16-alpine` in
Docker Desktop on the Windows build host, port-forwarded to 127.0.0.1; Alembic-migrated
database; API in uvicorn on the host). Results: `docs/benchmarks/load-results-postgres.json`.

| metric | PostgreSQL 16 | (SQLite reference) |
|---|---|---|
| requests / events / errors | 120 / 2,400 / 0 | 120 / 2,400 / 0 |
| duration | 27.2 s | 6.4 s |
| throughput | 88 events/s | 376 events/s |
| latency p50 / p95 / p99 / max | 1.02 s / 4.50 s / 7.12 s / 9.50 s | 53 ms / 2.1 s / 3.2 s / 4.7 s |
| raw chain valid after (rows) | true (2,400) | true (2,400) |
| audit chain valid after | true | true |

**Interpretation:** what this establishes is **correctness** — with 8 concurrent writers the
tenant row-lock serialisation holds on PostgreSQL (no errors, no duplicate sequence
numbers, both chains verify; the SQLite-only concurrency regression test also passes on PG).
Throughput is not comparable to the SQLite number: every ORM statement is a round trip
through Docker Desktop's port forward on Windows, and chain appends deliberately serialise
per tenant. No pool sizing, batching or co-located deployment was tuned. Treat this as a
smoke-level consistency probe for PostgreSQL, not a performance benchmark.

### 5c. Co-located PostgreSQL probe (v0.10)

Same harness (`benchmarks/load_test.py`) against PostgreSQL 16 (`postgres:16-alpine`) with the API and load client co-located on one user-defined Docker network (no Windows host → Docker Desktop port forward), Alembic-migrated database, one-shot migration container, fresh database per run. Image: `aegis-bench-api:v0.9.3` built from `deploy/Dockerfile.backend` (the prebuilt `aegistrace-backend:local` reports version 0.9.0 at `/healthz`, so it was rebuilt rather than reused). Pool knobs set only via env (`AEGISTRACE_DB_POOL_SIZE`, `AEGISTRACE_DB_MAX_OVERFLOW`) — no backend/app code touched.

| config | pool_size / max_overflow | duration | throughput | latency p50 / p95 / p99 | errors | chains valid |
|---|---|---|---|---|---|---|
| default | 10 / 20 | 28.92 s | 83.0 ev/s | 1.62 s / 2.45 s / 7.22 s | 0 | raw + audit valid (2,400 rows) |
| tuned | 16 / 32 | 27.82 s | 86.3 ev/s | 1.67 s / 2.45 s / 5.41 s | 0 | raw + audit valid (2,400 rows) |

vs v0.8 round-trip-bound (host → Docker PG via port forward): 88 ev/s, p50 ~1.0 s — co-location did not materially change throughput.

**Interpretation:** both configs produce 0 errors and valid hash chains, confirming the tenant row-lock serialisation holds under concurrency on co-located PG16. Pool tuning (10/20 → 16/32) is within noise: 8 concurrent clients already fit the pool, and chain appends serialise per tenant, so the pool mainly affects connection wait, not append parallelism. Single-worker uvicorn and the Docker Desktop Linux VM (not bare metal) dominate; treat numbers as regression signals, not capacity guarantees.

Results: `docs/benchmarks/pg-colocated-2027-01-01.json`. Reproduce:

```bash
export MSYS_NO_PATHCONV=1
python benchmarks/pg_colocated_bench.py --api-image aegis-bench-api:v0.9.3 --api-key at_bench_admin_key_pgcoloc

## Threats to validity (apply to all three)

1. **Fixture/detector co-authorship.** The same authors wrote scenarios and detectors; an
   independent red team would likely find false positives/negatives our fixtures miss.
   External review is required before any external performance claim.
2. **Small benign set.** 3 (AttackBench) / 4 (DetectionBench) benign controls cannot
   estimate real-world false-positive rates. Treat 1.0 precision as "no FP on these
   fixtures", nothing more.
3. **Synthetic local environment.** SQLite, one process, no network latency, no PostgreSQL,
   no concurrent writers. Numbers are regression signals, not capacity guarantees.
4. **Metadata self-report.** Detection rules see only what the instrumented app supplies.
   Real-world coverage depends on integration metadata quality.
5. **No statistical uncertainty.** Counts are deterministic fixtures; no confidence
   intervals or significance tests are meaningful at n=12–17. Do not over-interpret.

## Reproduce

```bash
python benchmarks/attackbench/run_attackbench.py
python benchmarks/attackbench/run_detection_bench.py
python benchmarks/baseline_comparison.py
python benchmarks/perf_benchmark.py
```
All four run in CI as regression gates.
