# Card 004 — OpenTelemetry OTLP export (traces + metrics)

Owner: `otel-work` (subagent) · State: running · Branch: `team/v0.10-orchestration` · Integrator: coordinator

## Context
Repo `C:\Users\shubh\Aegistrace` (Windows, git-bash). AegisTrace backend = FastAPI + SQLAlchemy 2 + pydantic v2 (Python 3.12 in `.venv`). Current release v0.9.3. The app already has:
- `backend/app/core/metrics.py`: in-process `Metrics` (counters `bump`, `observe_duration`, `render()` Prometheus text) exposed at `/metrics` in `main.py`.
- `backend/app/core/logging.py`: contextvars `trace_id_var`, `span_id_var`, `request_id_var`; `format_traceparent` / `parse_traceparent` (W3C).
- `backend/app/main.py`: `lifespan` (DB engine, bootstrap, optional `IngestWorker`), `request_context` middleware that sets trace/span ids, calls `call_next`, logs one line, sets `X-Request-ID` + `traceparent` headers.
- Config fields were **pre-added by the integrator** in `backend/app/core/config.py` (do NOT edit config.py):
  `otel_endpoint: str | None = None`, `otel_service_name: str = "aegistrace"`, `otel_export_interval_seconds: float = 15.0`, `otel_headers: dict[str, str] = {}`, `otel_max_buffer: int = 2000`.

## Files you own (only these)
- NEW `backend/app/observability/__init__.py`, NEW `backend/app/observability/otel.py`
- `backend/app/core/metrics.py` — only add a thread-safe read-only `snapshot()` accessor (counters + duration summaries) if needed; don't change existing behaviour.
- `backend/app/main.py` — lifespan start/stop of the exporter and span recording inside the existing `request_context` middleware.
- NEW `backend/tests/test_otel.py`
- `OPERATIONS.md` — append one "OpenTelemetry export" section.
- `.ecc/handoffs/card-004-result.md` (your result handoff).
Do NOT touch anything else: no other backend files, no config.py, models, alembic, frontend, sdk, README, CHANGELOG, version numbers, `.ecc/` board files. Other agents are editing unrelated files concurrently — never revert/reformat their changes; never run `git commit/checkout/stash/reset`.

## Acceptance criteria
1. **Zero-dependency OTLP/HTTP JSON exporter**: implement payload building + HTTP push with `httpx` (already a dependency). Enabled only when `settings.otel_endpoint` is set; when unset the app must behave exactly as before (no background task, no network calls, `app.state.otel_exporter` absent/None).
2. **OTLP JSON shapes** (per OTLP/HTTP JSON spec, content-type `application/json`):
   - Metrics → `POST {endpoint}/v1/metrics`: `resourceMetrics[0].resource.attributes` (service.name = `otel_service_name`), `scopeMetrics[0].scope` {name: "aegistrace", version: app VERSION}, `metrics[]` — export `aegistrace_http_requests_total`, `aegistrace_http_requests_errors_total` as sums (numberDataPoints with startTimeUnixNano, timeUnixNano, asDouble) and duration p50/p95 gauges (`gauge.dataPoints`). Metric names documented in OPERATIONS.md.
   - Traces → `POST {endpoint}/v1/traces`: `resourceSpans[0].scopeSpans[0].spans[]` with `traceId` (32 hex from the request's W3C trace id), `spanId` (16 hex), `name` (e.g. `HTTP {method}`), `kind: 2` (server), `startTimeUnixNano`, `endTimeUnixNano`, `attributes` (http.request.method, http.route or url.path, http.response.status_code), `status` {code: OK/ERROR}. Skip spans for `/healthz`, `/readyz`, `/metrics`.
3. **Non-blocking, bounded**: middleware only appends spans to a bounded in-memory buffer (drop oldest beyond `otel_max_buffer`); a background asyncio task (started in lifespan when enabled, cancelled + final flush on shutdown) flushes spans and current metrics every `otel_export_interval_seconds` (clamp to sane min like 0.05s). Collector errors are swallowed/logged at warning/debug; they never propagate to requests. Use `otel_headers` on the HTTP requests and a short timeout.
4. **Tests** (`backend/tests/test_otel.py`, pytest fixtures `client`, `provisioned` in `backend/tests/conftest.py` and `test_env` monkeypatch env + `get_settings.cache_clear()` — read conftest):
   - payload builder unit tests (resource attrs, metric names/values from a `Metrics` instance, span fields/traceId hex/status mapping);
   - no-op when `AEGISTRACE_OTEL_ENDPOINT` unset (app starts; no exporter task; `/healthz` still fine);
   - end-to-end: monkeypatch env `AEGISTRACE_OTEL_ENDPOINT=http://127.0.0.1:<port>` + tiny interval, start a local `http.server` stub in a thread collecting requests, use `TestClient(create_app())` to hit `/healthz` + an API endpoint (e.g. `GET /api/v1/executions` with the admin key) → assert the stub received POST `/v1/metrics` and `/v1/traces` with JSON content-type, configured custom headers, a span for the API request (skip rules respected);
   - failure tolerance: stub returns 500 — requests still succeed; no crash.
   Tests must not hang (short timeouts, stop stub, tolerate empty flush races by giving the background task a little time or flushing directly).
5. `OPERATIONS.md` section: env vars (incl. example `AEGISTRACE_OTEL_ENDPOINT=http://collector:4318`, headers JSON), what is exported, limitations (OTLP/HTTP JSON only, not gRPC; single-instance in-process metrics; not a full OTel SDK; best-effort delivery).
6. Style: project uses `from __future__ import annotations`, typed code, no new deps, no secret-looking literals in tests (use placeholders like `at_test_...` only where needed), hash-by-default mindset. Ruff gate: `ruff check backend sdk --select E9,F63,F7,F82,F401,F811,F841 --ignore E402`.

## How to run
```bash
cd /c/Users/shubh/Aegistrace && source .venv/Scripts/activate
pytest backend/tests/test_otel.py -q
pytest backend/tests/test_platform.py backend/tests/test_security.py -q   # regression sanity if they exist
ruff check backend/app/observability backend/app/core/metrics.py backend/app/main.py backend/tests/test_otel.py --select E9,F63,F7,F82,F401,F811,F841 --ignore E402
```
Full suite is the integrator's job — don't run the whole suite (time).

## Result handoff `.ecc/handoffs/card-004-result.md` must contain
- Status: done / partial / blocked
- Files changed (paths + one line each)
- Test evidence: exact commands + pass counts (paste the pytest summary line)
- Design notes: how the exporter is wired into lifespan/middleware, how mapping/metric names were chosen
- Deviations from contract / risks / follow-ups (e.g. sampled traces, gRPC, multi-worker)
Final chat summary: ≤10 lines, same facts.
