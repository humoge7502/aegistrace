# Dashboards & Alerts — AegisTrace v0.9.2

Grounded in the metrics actually emitted by `backend/app/core/metrics.py` and
`backend/app/main.py`; no metric name below is aspirational unless marked roadmap.

## 1. `/metrics` contract

`GET /metrics` requires an **admin API key** (`X-API-Key: at_...`; 401 without, 403 for
non-admin). Output is Prometheus text exposition (no labels, no histogram buckets — the
in-process `Metrics` class keeps a bounded ring of the last 512 latency samples per status
class).

### Counters (emitted via `app.state.metrics.bump`)

| Metric | Bumped in | Meaning |
|---|---|---|
| `http_requests_total` | `main.py` request middleware | Every HTTP request |
| `http_requests_errors_total` | `main.py` middleware exception path | Unhandled exceptions producing 500 |
| `events_ingested` | `api/v1.py` (sync and `on_error=continue` paths) | Events accepted by the synchronous handler |
| `events_queued` | `api/v1.py` async path | Events accepted into `ingest_jobs` (202) |
| `components_compromised` | `api/v1.py` `POST /components/{id}/trust` | Component marked COMPROMISED |
| `api_keys_rotated` | `api/admin.py` key rotate | API key rotations |
| `detection_feedback` | `api/security.py` feedback | Operator feedback submissions |
| `executions_erased` | `api/admin.py` erasure | Executions erased (GDPR/DPDP) |

### Gauges

| Metric | Source | Notes |
|---|---|---|
| `http_duration_ms_2xx_p50_ms`, `http_duration_ms_2xx_p95_ms` | `main.py` + `metrics.py` | Same for `4xx` and `5xx` (`http_duration_ms_<class>_p50_ms` / `_p95_ms`). Computed on the last ≤512 samples per class; reset on process restart. |
| `aegistrace_ingest_queue_depth` | `main.py` (`queue.queue_depth`) | Count of `ingest_jobs` with status `queued` across all tenants |
| `aegistrace_pending_approvals` | `main.py` | Pending `pending_actions` rows for the querying admin's tenant |

All metrics are **single-process, in-memory** except the two DB-backed gauges. With multiple
API instances, scrape each instance (add a per-instance target label in Prometheus, or sum
where appropriate and note that counters reset on restart).

## 2. Scrape configuration (example)

```yaml
scrape_configs:
  - job_name: aegistrace
    metrics_path: /metrics
    scheme: http
    static_configs:
      - targets: ["aegistrace-backend:8420"]
    # /metrics requires an admin key; pass it via header (keep out of VCS)
    # Prometheus supports http_headers only over HTTPS in newer versions;
    # common pattern: a small reverse proxy / exporter that injects X-API-Key.
```

Because `/metrics` authenticates with `X-API-Key`, the standard approach for self-hosted
deployments is a tiny sidecar/proxy (e.g. nginx adding the header, or a Prometheus exporter
shim) that exposes `/metrics` on an internal listener, or a scrape interval that tolerates
the admin-key requirement. Do not place the admin key in a world-readable Prometheus config.

## 3. Recommended alerts

Thresholds are starting points; tune against your traffic. All alerts should evaluate over a
short window (e.g. `for: 5m`) to avoid paging on a single restart.

### Availability & errors

```promql
# Readiness is served by /readyz; probe it with your monitoring agent (DB + signing key).
# Recommended probe: GET /readyz every 15s; alert on 2 consecutive non-200 or status != "ready".
# `/readyz` returns 503 with {"status":"not-ready","reason":"database"|"signing"}; it is not
# a Prometheus metric, so use blackbox_exporter or the orchestrator liveness/readiness probe.

# Unhandled 500 rate (errors counter is bumped only on middleware exceptions)
rate(http_requests_errors_total[5m]) > 0
```

### Latency (bounded, per status class)

```promql
# 5xx tail latency above 2s for 10 minutes
http_duration_ms_5xx_p95_ms > 2000

# 2xx p95 above 1s (investigate DB lock contention or queue depth)
http_duration_ms_2xx_p95_ms > 1000
```

### Ingestion backlog

Default queue cap is `AEGISTRACE_INGEST_QUEUE_MAX=5000` in `config.py`. Alert at 80% of your
configured cap (4000 default) — `POST /api/v1/events/batch` returns **503 + Retry-After: 5**
once depth reaches the cap.

```promql
aegistrace_ingest_queue_depth > 4000
aegistrace_ingest_queue_depth > 1000
```

Also alert on **stalled ingestion**: `events_queued` rising while `events_ingested` stays flat
when async mode is on (worker down). Because counters are unlabeled per-route, compare
`rate(events_queued[10m])` against `rate(events_ingested[10m])` plus queue depth:

```promql
# async mode: queue growing and no synchronous completions
increase(events_queued[10m]) > 0
and on() aegistrace_ingest_queue_depth > 100
```

### Governance backlog

```promql
# Pending two-person approvals piling up (default: investigate >5 for 1 hour)
aegistrace_pending_approvals > 5
```

Pending approvals never expire automatically (documented open item Q-7); a sustained non-zero
gauge is a process signal, not a fault. Escalate stale requests manually via
`GET /api/v1/approvals?status=pending`.

### Security events

```promql
# Component compromise actions (each one opens an incident)
increase(components_compromised[15m]) > 0

# Execution erasures (privacy requests / admin action; verify against approved requests)
increase(executions_erased[1h]) > 3

# API key rotations (expected only during planned rotation)
increase(api_keys_rotated[1h]) > 0
```

`components_compromised` and `executions_erased` firing should be correlated with the audit
chain (`GET /api/v1/audit`, actions `component.compromised`, `execution.erased`) and the
incidents list.

### Detection feedback

```promql
# Sudden burst of feedback (triage/tuning spike or abuse)
rate(detection_feedback[10m]) > 1
```

`detection_feedback` counts status changes (`acknowledged | false_positive | resolved |
open`), not new detections. New detections are visible via `GET /api/v1/detections/summary`
and the compliance report; if you need a metric for them, sample `/api/v1/security/summary`
through a blackbox-style exporter or add an OpenTelemetry counter (see §5).

## 4. Scheduled checks that are not Prometheus metrics

| Check | Endpoint / command | Cadence | Alert condition |
|---|---|---|---|
| Chain integrity | `GET /api/v1/evidence/chain/verify` (read role) | hourly / daily | `valid=false`; inspect `errors` for `entry_hash mismatch` or unauthorised `sequence gap` |
| Full chain + keys | `GET /api/v1/evidence/chain/verify-full` | daily | `valid=false` or unexpected key status |
| Audit chain | `GET /api/v1/audit/verify` (admin) | daily | `valid=false` |
| Signing-key readiness | `GET /readyz` | 15s | non-200 / `status != "ready"` |
| External anchoring | `python scripts/anchor_checkpoints.py capture ... --out anchors.jsonl` + offline `verify --public-key` | hourly/daily | verify exit code ≠ 0, or non-monotonic sequence |
| Compliance report | `python scripts/compliance_report.py --api-url ... --api-key ... --format markdown` | weekly/monthly | inability to generate, or `chain_verification.valid=false` |
| Backup / restore drill | `python scripts/pg_restore_drill.py ...` (PG) or `scripts/backup_restore.py` (SQLite) | monthly | `ok: false` |

See `OPERATIONS.md` §1–§5 for the full runbooks.

## 5. Dashboard layout (suggested panels)

1. **Service health** — `/readyz` probe status, `rate(http_requests_total[5m])`,
   `rate(http_requests_errors_total[5m])`.
2. **Latency by class** — `http_duration_ms_{2xx,4xx,5xx}_{p50,p95}_ms` (six gauges, one row).
3. **Ingestion throughput & backlog** — `rate(events_ingested[5m])`,
   `rate(events_queued[5m])`, `aegistrace_ingest_queue_depth` against the cap line (5000).
4. **Governance** — `aegistrace_pending_approvals` (gauge) and audit action counts from
   `GET /api/v1/audit` (sampled).
5. **Trust & security** — `increase(components_compromised[1h])`,
   `increase(executions_erased[1h])`, open detections/incidents from
   `GET /api/v1/security/summary`.

Example instance annotation: add a Prometheus external label `instance="{{target}}"` and
`job="aegistrace"`; the exposition format itself carries no labels, so panels should use
per-target recording rules if you run more than one API instance.

## 6. OpenTelemetry roadmap

Current telemetry is intentionally minimal: in-process Prometheus counters/gauges, W3C
`traceparent` parsing/generation and `X-Request-ID` propagation in `core/logging.py`, and
structured logs (`AEGISTRACE_LOG_JSON=true` adds `request_id`, `trace_id`, `span_id`). There
is **no OpenTelemetry SDK/exporter, no OTLP endpoint configuration, no span instrumentation
and no histograms** in v0.9.2 — the metrics ring buffer drops samples older than 512 per class
and resets on restart, so p50/p95 gauges are approximate.

Planned (see `ROADMAP.md` when present / `SECURITY_ROADMAP.md` item 13): OTLP trace + metric
export behind an optional extra, real histograms for request duration and batch sizes,
per-endpoint labels, and shipping the existing trace context to a collector. Until then,
aggregate the in-process counters across instances and use the scheduled API checks above for
integrity signals.
