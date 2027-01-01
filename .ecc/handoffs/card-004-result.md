# Card 004 — Result handoff (OpenTelemetry OTLP/HTTP JSON export)

Status: **done**
Owner: `otel-work` (subagent) · Branch: `team/v0.10-orchestration` · Not committed (coordinator commits)

## Files changed

- NEW `backend/app/observability/__init__.py` — package docstring + re-exports `OTelExporter`.
- NEW `backend/app/observability/otel.py` — zero-dependency OTLP/HTTP JSON exporter: payload
  builders (`build_resource_attributes`, `build_http_span`, `build_traces_payload`,
  `build_metrics_payload`, `should_skip_path`) and the `OTelExporter` class (bounded span
  buffer, background `asyncio` flush task, best-effort `httpx` POSTs to `/v1/metrics` +
  `/v1/traces`).
- `backend/app/core/metrics.py` — added `MetricsSnapshot` TypedDict + thread-safe read-only
  `Metrics.snapshot()` (counters copy + per-bucket duration `{count, p50_ms, p95_ms}` using the
  same percentile definitions as `render()`); `render()` / `bump()` / `observe_duration()`
  untouched.
- `backend/app/main.py` — `OTelExporter` import; lifespan starts the exporter only when
  `settings.otel_endpoint` is set (`app.state.otel_exporter`, log line) and in `finally`
  awaits `exporter.stop()` (cancel task + final flush + close client) before worker stop /
  engine dispose; `create_app()` sets `app.state.otel_exporter = None`; `request_context`
  middleware captures `start_ns` / `parent_span_id` (from an inbound `traceparent`) and, in its
  `finally`, appends one span via `exporter.record_http_span(...)` (wrapped in try/except,
  non-blocking).
- NEW `backend/tests/test_otel.py` — 12 tests: payload builders (metrics shape/values, always
  exported HTTP counters, span fields/status mapping, traces envelope), `Metrics.snapshot()`
  copy semantics, probe-path + invalid-id skipping, interval clamping, bounded buffer dropping
  oldest, no-op when endpoint unset, exporter task wired in lifespan, end-to-end export to a
  local `http.server` stub collector (headers, JSON content type, span with W3C trace/span id,
  skip rules, metrics values), collector-500 tolerance.
- `OPERATIONS.md` — appended "§ 8. OpenTelemetry export (OTLP/HTTP JSON, opt-in)" (env vars +
  example, what is exported incl. metric/span names, flush/shutdown model, limitations) and
  replaced the two stale "OTel export is still roadmap / future work" sentences in §1 with a
  pointer to §8.
- `.ecc/handoffs/card-004-result.md` — this file.

No other files touched; `config.py` not edited (uses the pre-added `otel_*` fields).

## Test evidence

```
$ source .venv/Scripts/activate && pytest backend/tests/test_otel.py -q
12 passed, 1 warning in 3.18s
```
(the 1 warning is the pre-existing `StarletteDeprecationWarning` from `fastapi.testclient`)

```
$ pytest backend/tests/test_platform.py backend/tests/test_security.py -q
16 passed, 1 warning in 2.98s
```

```
$ ruff check backend/app/observability backend/app/core/metrics.py backend/app/main.py backend/tests/test_otel.py --select E9,F63,F7,F82,F401,F811,F841 --ignore E402
All checks passed!

$ ruff check backend sdk --select E9,F63,F7,F82,F401,F811,F841 --ignore E402
All checks passed!
```
Full backend suite not run (integrator's job, per contract).

## Design notes

- **Wiring**: `create_app()` sets `app.state.otel_exporter = None`. `lifespan` builds
  `OTelExporter(endpoint=settings.otel_endpoint, service_name=settings.otel_service_name,
  service_version=VERSION, headers=settings.otel_headers,
  export_interval_seconds=settings.otel_export_interval_seconds,
  max_buffer=settings.otel_max_buffer, metrics=app.state.metrics)` only when
  `settings.otel_endpoint` is truthy, assigns it to `app.state.otel_exporter` and awaits
  `exporter.start()` (creates one `httpx.AsyncClient` + `asyncio.create_task` flush loop).
  `finally:` awaits `exporter.stop()` → cancels the task, performs one final `flush()`
  (spans + metrics), closes the client. Endpoint unset ⇒ no exporter object, no task, no
  network calls; request path unchanged (one extra `getattr` + `if None` check).
- **Middleware**: the existing `request_context` middleware keeps its metrics/log/traceparent
  behaviour; it now also records `started_ns = time.time_ns()`, keeps the inbound parent span
  id (`parent_span_id = incoming_span if parsed else None`) and in its `finally` calls
  `exporter.record_http_span(trace_id, span_id, parent_span_id, method, path=request.url.path,
  route=getattr(request.scope.get("route"), "path", None), status_code, start_ns, end_ns)`.
  That only validates ids/paths and appends the OTLP span dict to a `deque(maxlen=...)` under a
  `threading.Lock` — never awaits, never raises into the request (wrapped in try/except).
  `traceId`/`spanId` are exactly the values from the response `traceparent` header.
- **Metric naming**: exported names are the Prometheus `/metrics` names with an
  `aegistrace_` prefix (`_metric_name` adds it unless already present):
  `aegistrace_http_requests_total`, `aegistrace_http_requests_errors_total` (cumulative,
  `aggregationTemporality: 2`, `isMonotonic: true`, `startTimeUnixNano` = exporter start,
  `asDouble`), every other in-process counter present in the snapshot
  (`aegistrace_events_ingested`, ...), and latency gauges
  `aegistrace_http_duration_ms_<2xx|4xx|5xx>_p50_ms` / `_p95_ms` (unit `ms`,
  `gauge.dataPoints`, identical percentiles/window to `/metrics`). The two HTTP counters are
  always emitted (`0.0` until first observed) so collector alert rules always have a series.
- **Span mapping**: `name = "HTTP <METHOD>"`, `kind: 2` (server), attributes
  `http.request.method`, `http.route` (matched route template when resolvable, else omitted),
  `url.path`, `http.response.status_code` (`intValue` as string per OTLP JSON);
  `status.code` = `2` (ERROR) for HTTP ≥ 500 else `1` (OK); `parentSpanId` only when an inbound
  `traceparent` was present. `/healthz`, `/readyz`, `/metrics` (and trailing-slash variants)
  are skipped in `record_http_span`; malformed W3C ids are skipped too.
- **OTLP JSON details**: 64-bit fields (`*TimeUnixNano`, `intValue`) are JSON strings per the
  OTLP JSON protobuf mapping; `asDouble` is a JSON number; `scope = {name: "aegistrace",
  version: VERSION}`; resource attrs `service.name`, `service.version`,
  `telemetry.sdk.name=aegistrace-otel`, `telemetry.sdk.language=python`.
- **Flush loop**: `asyncio.sleep(interval)` → `flush()`; interval clamped to 0.05 s – 3600 s
  (default 15 s). `flush()` drains the buffer and POSTs `/v1/traces` (only if spans pending)
  and `/v1/metrics` (current snapshot; always non-empty now that the two HTTP counters are
  always present). Each POST: `json.dumps` body, `Content-Type: application/json` (forced,
  `otel_headers` merged, user headers win over everything except content-type), 3 s timeout,
  all exceptions swallowed and logged at `debug` (`aegistrace.otel`), HTTP ≥ 400 logged at
  `debug` and treated as dropped.
- **Tests**: local `ThreadingHTTPServer` on `127.0.0.1:0` in a daemon thread records path,
  headers, content type and raw body; `otel_app` fixture sets `AEGISTRACE_OTEL_ENDPOINT`,
  `AEGISTRACE_OTEL_EXPORT_INTERVAL_SECONDS=0.05`, `AEGISTRACE_OTEL_MAX_BUFFER=25`,
  `AEGISTRACE_OTEL_HEADERS` (JSON with a placeholder `at_test_collector_token`) and clears the
  `get_settings` cache before `create_app()`; polling helper `_wait_until` has a 5 s deadline
  and the server is shut down in fixture teardown (no hangs).

## Deviations / risks / follow-ups

- **Contract addition**: the two HTTP counters are *always* present in the metrics payload
  (`0.0` before first observation) rather than only after the first `bump` — otherwise
  `aegistrace_http_requests_errors_total` would be missing from a healthy process and alert
  rules would have no series. Documented in OPERATIONS.md §8.
- 4xx responses map to `OK (1)` (per the card's OK/ERROR vocabulary); strict OTel HTTP semconv
  would leave server-span status UNSET for 4xx — easy to change if desired.
- Best-effort only: no retry queue (spans drained for a failed POST are lost), no sampling, no
  gRPC/protobuf, no OTel SDK, no DB/client spans, no outbound trace-context propagation, no
  exemplars. In-process metrics are per instance (not cluster-wide).
- `flush()` is serialised only by construction (single background task + `stop()` awaits it
  first); if a second flush is ever triggered concurrently it is still safe (lock-protected
  drain) but batches interleave.
- Useful follow-ups: sampler / tail-drop counters exported as a metric, gRPC support, SDK
  interop, DB span instrumentation, per-tenant attributes.
- Environment note: the host was heavily loaded during this card (memory at ~97%, subprocess
  and `write_file` verification calls intermittently timing out); all writes were verified on
  disk afterwards and the final test/ruff runs above are from a clean, normal-speed run.
  `backend/app/.hermes-tmp.JiLHIr` (0-byte temp file from a timed-out write) was removed;
  `.ecc/handoffs/.hermes-tmp.scV0Jx` and `scripts/.hermes-tmp.5zvn48` belong to other cards'
  agents and were left untouched.
