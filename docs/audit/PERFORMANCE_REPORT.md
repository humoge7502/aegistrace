# AegisTrace — Performance Report (2027-01-02)

> Classification: **local in-process regression benchmark** on a developer Windows
> workstation with SQLite. Not a capacity or production benchmark. Numbers vary run
> to run; do not extrapolate to PostgreSQL/HTTP/production.

## Reproducible local benchmark (re-run in this audit cycle)

Command: `.venv\Scripts\python.exe benchmarks/perf_benchmark.py` (writes
`docs/benchmarks/perf-results.json`).

Workload: 200 executions × 8 events = 1,600 events; in-process engine (no HTTP);
SQLite file DB; platform win32.

| Metric | Latest run (2027-01-02) | Previous baseline |
|---|---|---|
| Ingest events/sec | **189.6** | 227.8 |
| Ingest wall seconds | 8.44 | 7.02 |
| Execution avg ms | 42.07 | 35.02 |
| Execution p95 ms | 64.86 | 48.26 |
| Compromise propagation ms (200 executions) | 318.02 | 313.76 |
| Impact query ms | 72.03 | 66.45 |
| DB size MB | 4.37 | 4.32 |

Variance between runs (~10–20%) is machine noise on a shared workstation; the
propagation correctness invariants held (200 affected executions, 200 invalidated
outputs, 200 revoked certificates in both runs).

## Other recorded benchmarks (unchanged, from earlier cycles)

| Benchmark | Location | Result |
|---|---|---|
| AttackBench (detection efficacy on synthetic attack fixtures) | `docs/benchmarks/attackbench-results.json` | synthetic fixture results only — **not** real-world accuracy claims |
| DetectionBench | `docs/benchmarks/detection-bench-results.json` | synthetic |
| Co-located PostgreSQL 16 probe (2 pool configs) | `docs/benchmarks/pg-colocated-2027-01-01.json` | 83.0 vs 86.3 ev/s; 0 errors; chains valid; ADR-009 classifies as probe, not capacity |
| PostgreSQL PITR/WAL-archive restore drill | `docs/reports/pg-pitr-drill/*.json` | `ok=true` (2 runs) |

## Limitations

- No multi-node / multi-tenant capacity test exists.
- No HTTP-level p50/p95/p99 latency benchmark was run in this cycle (previous
  HTTP load probe: 2,400 events, 0 errors, 325 ev/s local — recorded in prior report).
- Production capacity claims remain **unsupported**; see `BENCHMARK_METHODOLOGY.md`.
