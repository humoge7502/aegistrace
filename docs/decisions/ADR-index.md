# ADR Index — AegisTrace

Status legend: accepted | proposed | superseded

## ADR-001: Modular monolith first; SQLite for dev/test, PostgreSQL for prod; no event bus yet — ACCEPTED

Context: we need causal graph ingestion, deviation detection, and trust propagation with
strong consistency for the core thesis; operational sprawl (Kafka, many services) would
delay validation of the thesis itself.

Decision: single FastAPI service; SQLAlchemy 2.0; SQLite for local dev/tests,
PostgreSQL in deployment via `DATABASE_URL`; synchronous ingestion path with in-process
batching. Kafka/Redpanda deferred until measured ingest volume justifies it.

Consequences: simplest reproducible path; vertical-scale ceiling documented; interfaces
(`collect.ingest`, `graph.service`) keep ingestion side-effect-free from storage details
so an async worker can be extracted later.

## ADR-002: Relational causal graph (edges table + recursive CTEs), not a graph database — ACCEPTED

Context: the graph is dominated by per-execution linear step chains plus component usage
edges; queries needed are ancestry (what influenced this output), descendants (what
depends on this component), and time-windowed traversal.

Decision: store nodes as typed references to existing entities (components, executions,
outputs) and edges in a single `edges` table; impact queries via recursive CTEs (supported
by SQLite ≥3.8.3 and PostgreSQL). Revisit Neo4j only if measured query latency at realistic
volume (>10M edges) fails targets.

## ADR-003: Expected-state contract = "Execution Baseline" with sequence + allowed-set modes — ACCEPTED

Context: AI executions are probabilistic; an exact single-path expectation produces false
positives.

Decision: a Baseline declares (a) an expected ordered `steps` list used in `sequence`
mode, (b) `allowed` component sets (tools, MCP, retrieval, model) used in `allowed_set`
mode, (c) `component_digests` verified for every attested component, (d) optional
`prompt_hashes` for prompt pinning. Deviations classify as: digest_mismatch (critical),
unexpected_component (critical), path_deviation (high), missing_step (medium),
stale_evidence (medium). Trust defaults: any critical → UNTRUSTED; high → DEGRADED;
no baseline under strict policy → UNKNOWN (never silently trusted).

## ADR-004: AI Trust Certificates are Ed25519-signed in-toto Statement v1 documents with a custom predicate — ACCEPTED

Context: verifiability and standards interoperability are requirements; do not invent a
crypto envelope.

Decision: certificate payload is an in-toto Statement v1 JSON:
`_type = "https://in-toto.io/Statement/v1"`, `subject = [{name: execution:<id>, digest:
{sha256: <fingerprint>}}]`, `predicateType =
"https://aegistrace.dev/attestations/execution-trust/v1"`, `predicate = {trust_state,
checks, evidence, baseline_ref, issued_at, issuer}`. Signing: Ed25519 over canonical
(UTF-8, sort_keys) JSON. Revocation: certificate row → REVOKED with reason; verification
endpoint checks signature + revocation + subject digest match. Sigstore/keyless signing
is designed (OID-token backed) but not implemented — tracked as future work.

## ADR-005: Privacy — hash-by-default collection with explicit content opt-in — ACCEPTED

Context: collectors see prompts, retrieved documents, tool arguments.

Decision: SDK hashes all content (SHA-256) by default; raw content leaves the process
only when a step explicitly opts in (`capture_content=True`) or the operator enables
`AEGISTRACE_ALLOW_CONTENT=true` on the backend; per-tenant retention policy stored;
secrets patterns (env-var values, anything matching common key formats) are redacted
before serialization.

## ADR-006: AuthN = per-tenant API keys (roles admin/operator/agent/viewer), AuthZ enforced server-side — ACCEPTED

Context: enterprise SSO/OIDC is required eventually but not to validate the thesis.

Decision: API keys (hashed with SHA-256, prefix shown for identification) with roles;
tenant scoping enforced in every query; agent-role keys can only ingest events and read
their own execution status; all mutating calls audit-logged. OAuth/OIDC designed for P2.
Bootstrap dev key is printed once at first startup and must be rotated (`AEGISTRACE_BOOTSTRAP_KEY`).

## ADR-007: OpenTelemetry export is an opt-in, zero-dependency OTLP/HTTP JSON exporter (not the OTel SDK) — ACCEPTED

Context: operators need traces/metrics in their existing OTel stack, but adding the OTel SDK +
gRPC/protobuf dependencies to the backend contradicts the project's minimal-dependency posture
(supply-chain risk, install weight, version coupling), and the exporter must never threaten
request handling or default behaviour.

Decision: `backend/app/observability/otel.py` implements the OTLP/HTTP JSON wire format directly on
the existing `httpx` dependency. Metrics → `{endpoint}/v1/metrics` (names mirror `/metrics` with an
`aegistrace_` prefix; `aegistrace_http_requests_total`/`_errors_total` always present; p50/p95
gauges from `Metrics.snapshot()`); HTTP server spans → `{endpoint}/v1/traces` (W3C trace/span ids
from the request `traceparent`, method/route/path/status, health probes skipped). Export is disabled
unless `AEGISTRACE_OTEL_ENDPOINT` is set (no task, no network, `app.state.otel_exporter is None`).
Bounded buffer (`otel_max_buffer`, drop-oldest), background asyncio flush (interval clamped
0.05–3600 s), final flush awaited on shutdown; collector errors swallowed at debug and never
propagate. 4xx responses map to span status OK (contract vocabulary; strict semconv UNSET is a
possible follow-up).

Consequences: no gRPC, no OTel SDK interop, no sampling, no retry queue (a failed batch is
dropped), per-instance in-process metrics. Exported signals are documented in `OPERATIONS.md` §8;
a future opt-in SDK bridge can be added without changing the default path.

## ADR-008: PostgreSQL PITR drill verifies restore-to-time through the app's own chain verifier; base backup must predate the target — ACCEPTED

Context: logical `pg_dump` restore (`scripts/pg_restore_drill.py`, v0.8) proves backup integrity but
not point-in-time recovery. We need a repeatable rehearsal that also proves the hash chains still
verify after recovery and that writes after the target disappear.

Decision: `scripts/pg_pitr_drill.py` runs a throwaway PostgreSQL 16 Docker container with
`wal_level=replica`, `archive_mode=on`, `archive_command='test ! -f /archive/%f && cp %p /archive/%f'`;
migrates with Alembic; seeds phase-1 hash-chained data via `append_raw_event`/`append_audit`;
switches WAL; takes `pg_basebackup`; records target time `T`; writes phase-2 rows strictly after `T`;
restores the base backup into a second data dir with `recovery.signal` + `restore_command` +
`recovery_target_time=T` + `recovery_target_action=promote`; verifies `pg_is_in_recovery()=false`,
`verify_all_chains` valid and restored counts == phase-1 counts (phase-2 rows absent); writes an
`aegistrace-pg-pitr-drill-v1` manifest and removes its own container/volume. The base backup is
taken **before** `T`/phase-2: a backup taken after phase-2 cannot be recovered to a time preceding
its own redo start (PG 16.16 fails with `FATAL: recovery ended before configured recovery target
was reached`).

Consequences: the drill is a single-node local rehearsal with throwaway credentials and
container-internal `/tmp` paths (bandit B108, benign); production WAL archiving to durable off-host
storage, `archive_timeout`, `pg_stat_archiver` monitoring, managed-PG PITR, streaming standbys and
cross-region failover remain operator responsibilities (documented in `DISASTER_RECOVERY.md`).
Recorded manifests: `docs/reports/pg-pitr-drill/` (agent run + independent re-run, both `ok: true`).

## ADR-009: Performance evidence is published as probes with explicit classification — a co-located Docker probe is not a capacity benchmark — ACCEPTED

Context: earlier PostgreSQL numbers (88 ev/s round-trip-bound v0.8; 325 ev/s async 8-worker Compose
v0.9.1; 83–86 ev/s co-located v0.10) risk being read as capacity claims although all were taken on
one Docker Desktop VM with a single uvicorn worker while chain appends serialise per tenant.

Decision: `benchmarks/pg_colocated_bench.py` + `docs/benchmarks/pg-colocated-2027-01-01.json`
record environment, pool settings and per-run results, and `BENCHMARK_METHODOLOGY.md` §5c
classifies them explicitly as concurrency-correctness/regression signals, not capacity
benchmarks. The gate for this family of runs is "0 errors, raw + audit chains valid" across pool
configurations (default 10/20 → 83.0 ev/s; tuned 16/32 → 86.3 ev/s; pool tuning within noise). A
capacity-grade benchmark (bare-metal or co-located Linux, multiple API workers, realistic event
mix) remains explicitly open in `ROADMAP.md`.

Consequences: throughput numbers are never quoted without their environment and caveats; the
serialising tenant advisory lock is recognised as the dominant constraint on append parallelism,
so pool tuning alone cannot scale throughput.
