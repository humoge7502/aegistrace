"""Tests for the optional zero-dependency OpenTelemetry OTLP/HTTP JSON exporter (card 004).

Deterministic and fast: a local ``http.server`` thread acts as the collector stub, the
export interval is clamped to 50 ms, poll helpers have short deadlines and the stub is
always shut down in fixture teardown.
"""

from __future__ import annotations

import asyncio
import json
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

COLLECTOR_TOKEN = "at_test_collector_token"
ORG_HEADER = "tenant-a"
EXPORT_INTERVAL = "0.05"


# --- stub collector -------------------------------------------------------------------


class CollectorState:
    """Thread-safe record of the requests received by the stub OTLP collector."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self._requests: list[dict[str, Any]] = []
        self._status = 200
        self.endpoint = ""

    def record(self, item: dict[str, Any]) -> None:
        with self.lock:
            self._requests.append(item)

    def snapshot(self) -> list[dict[str, Any]]:
        with self.lock:
            return list(self._requests)

    def response_status(self) -> int:
        with self.lock:
            return self._status

    def set_status(self, status: int) -> None:
        with self.lock:
            self._status = status

    def paths(self) -> list[str]:
        return [r["path"] for r in self.snapshot()]


@pytest.fixture()
def collector():
    """Local OTLP/HTTP collector stub (127.0.0.1, ephemeral port, daemon thread)."""
    state = CollectorState()

    class _Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802 - http.server naming
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length > 0 else b""
            status = state.response_status()
            state.record({
                "path": self.path,
                "content_type": self.headers.get("Content-Type", ""),
                "headers": {k.lower(): v for k, v in self.headers.items()},
                "body": raw,
                "status_sent": status,
            })
            payload = b"{}"
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, fmt: str, *args: Any) -> None:  # silence stderr noise
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    server.daemon_threads = True
    port = int(server.server_address[1])
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.02},
        daemon=True, name="otel-stub-collector",
    )
    thread.start()
    state.endpoint = f"http://127.0.0.1:{port}"
    try:
        yield state
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3.0)


# --- helpers --------------------------------------------------------------------------


def _attr_value(attributes: list[dict[str, Any]], key: str) -> Any:
    for attribute in attributes:
        if attribute["key"] == key:
            return next(iter(attribute["value"].values()))
    raise AssertionError(f"attribute {key!r} not found in {[a['key'] for a in attributes]}")


def _span_attrs(span: dict[str, Any]) -> dict[str, Any]:
    return {a["key"]: next(iter(a["value"].values())) for a in span["attributes"]}


def _new_ids() -> tuple[str, str]:
    return uuid.uuid4().hex, uuid.uuid4().hex[:16]


def _wait_until(predicate, timeout: float = 10.0, interval: float = 0.02) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(interval)
    raise AssertionError(f"condition not met within {timeout}s")


def _json_bodies(collector: CollectorState, path: str) -> list[dict[str, Any]]:
    return [json.loads(r["body"]) for r in collector.snapshot() if r["path"] == path]


def _latest_requests_total(collector: CollectorState) -> float:
    """aegistrace_http_requests_total from the most recent /v1/metrics export (0.0 if absent)."""
    bodies = _json_bodies(collector, "/v1/metrics")
    if not bodies:
        return 0.0
    by_name = {item["name"]: item for item in bodies[-1]["resourceMetrics"][0]
               ["scopeMetrics"][0]["metrics"]}
    point = by_name.get("aegistrace_http_requests_total", {}).get("sum", {}) \
        .get("dataPoints") or [{}]
    return float(point[0].get("asDouble", 0.0))


def _provision_admin(app) -> str:
    """Fresh tenant + admin key, created straight through the app's session factory."""
    from backend.app.core.security import generate_api_key, hash_api_key, key_prefix
    from backend.app.domain import models

    admin_key = generate_api_key()
    with app.state.session_factory() as db:
        tenant = models.Tenant(name=f"otel-{uuid.uuid4().hex[:8]}")
        db.add(tenant)
        db.flush()
        db.add(models.ApiKey(
            tenant_id=tenant.id, name="admin", key_hash=hash_api_key(admin_key),
            prefix=key_prefix(admin_key), role=models.Role.ADMIN,
        ))
        db.add(models.Policy(tenant_id=tenant.id, name="default", rules={}, is_default=True))
        db.commit()
        app.state.tenant_names[tenant.id] = tenant.name
    return admin_key


@pytest.fixture()
def otel_app(test_env, monkeypatch, collector):
    """TestClient whose app exports OTLP/HTTP JSON to the stub collector."""
    monkeypatch.setenv("AEGISTRACE_OTEL_ENDPOINT", collector.endpoint)
    monkeypatch.setenv("AEGISTRACE_OTEL_EXPORT_INTERVAL_SECONDS", EXPORT_INTERVAL)
    monkeypatch.setenv("AEGISTRACE_OTEL_MAX_BUFFER", "25")
    monkeypatch.setenv("AEGISTRACE_OTEL_HEADERS", json.dumps({
        "X-OTel-Token": COLLECTOR_TOKEN,
        "X-Scope-OrgID": ORG_HEADER,
    }))
    from fastapi.testclient import TestClient

    from backend.app.core.config import get_settings
    get_settings.cache_clear()
    from backend.app.main import create_app

    app = create_app()
    with TestClient(app) as client:
        yield client, app


# --- payload builders -----------------------------------------------------------------


def test_metrics_payload_shape_and_values():
    from backend.app.core.metrics import Metrics
    from backend.app.observability.otel import build_metrics_payload

    metrics = Metrics()
    metrics.bump("http_requests_total", 3)
    metrics.bump("http_requests_errors_total", 1)
    for duration in (10.0, 20.0, 40.0):
        metrics.observe_duration(200, duration)

    payload = build_metrics_payload(
        metrics.snapshot(),
        service_name="aegistrace-test",
        service_version="9.9.9",
        start_ns=1_000_000_000,
        now_ns=2_000_000_000,
    )

    resource_metrics = payload["resourceMetrics"][0]
    assert _attr_value(resource_metrics["resource"]["attributes"], "service.name") == "aegistrace-test"
    assert _attr_value(resource_metrics["resource"]["attributes"], "service.version") == "9.9.9"
    scope_metrics = resource_metrics["scopeMetrics"][0]
    assert scope_metrics["scope"] == {"name": "aegistrace", "version": "9.9.9"}
    by_name = {item["name"]: item for item in scope_metrics["metrics"]}

    total = by_name["aegistrace_http_requests_total"]
    assert total["sum"]["aggregationTemporality"] == 2  # CUMULATIVE
    assert total["sum"]["isMonotonic"] is True
    assert total["sum"]["dataPoints"] == [{
        "startTimeUnixNano": "1000000000",
        "timeUnixNano": "2000000000",
        "asDouble": 3.0,
    }]
    errors = by_name["aegistrace_http_requests_errors_total"]
    assert errors["sum"]["dataPoints"][0]["asDouble"] == 1.0

    p50 = by_name["aegistrace_http_duration_ms_2xx_p50_ms"]
    assert p50["unit"] == "ms"
    assert p50["gauge"]["dataPoints"] == [{"timeUnixNano": "2000000000", "asDouble": 20.0}]
    p95 = by_name["aegistrace_http_duration_ms_2xx_p95_ms"]
    assert p95["gauge"]["dataPoints"][0]["asDouble"] == 40.0
    # no samples for the 5xx class yet -> no gauge for it
    assert "aegistrace_http_duration_ms_5xx_p50_ms" not in by_name
    assert all(name.startswith("aegistrace_") for name in by_name)


def test_metrics_payload_always_includes_http_counters():
    from backend.app.core.metrics import Metrics
    from backend.app.observability.otel import build_metrics_payload

    payload = build_metrics_payload(
        Metrics().snapshot(),  # nothing observed yet
        service_name="aegistrace",
        service_version="1.0.0",
        start_ns=5,
        now_ns=6,
    )
    by_name = {m["name"]: m for m in payload["resourceMetrics"][0]["scopeMetrics"][0]["metrics"]}
    assert set(by_name) == {"aegistrace_http_requests_total", "aegistrace_http_requests_errors_total"}
    for item in by_name.values():
        point = item["sum"]["dataPoints"][0]
        assert point == {"startTimeUnixNano": "5", "timeUnixNano": "6", "asDouble": 0.0}
        assert item["sum"]["isMonotonic"] is True


def test_metrics_snapshot_is_a_read_only_copy():
    from backend.app.core.metrics import Metrics

    metrics = Metrics()
    metrics.bump("http_requests_total", 2)
    metrics.observe_duration(200, 10.0)
    metrics.observe_duration(200, 30.0)
    metrics.observe_duration(503, 5.0)

    snapshot = metrics.snapshot()
    assert snapshot["counters"]["http_requests_total"] == 2.0
    assert snapshot["durations"]["http_duration_ms_2xx"] == {"count": 2.0, "p50_ms": 30.0, "p95_ms": 30.0}
    assert snapshot["durations"]["http_duration_ms_5xx"] == {"count": 1.0, "p50_ms": 5.0, "p95_ms": 5.0}

    metrics.bump("http_requests_total", 1)
    metrics.observe_duration(200, 999.0)
    assert snapshot["counters"]["http_requests_total"] == 2.0
    assert snapshot["durations"]["http_duration_ms_2xx"]["count"] == 2.0
    assert metrics.snapshot()["counters"]["http_requests_total"] == 3.0


def test_build_http_span_fields_and_status_mapping():
    from backend.app.observability.otel import build_http_span

    trace_id = "0af7651916cd43dd8448eb211c80319c"
    span_id = "b7ad6b7169203331"
    span = build_http_span(
        trace_id=trace_id,
        span_id=span_id,
        parent_span_id="00f067aa0ba902b7",
        method="get",
        path="/api/v1/executions/abc",
        route="/api/v1/executions/{ident}",
        status_code=404,
        start_ns=100,
        end_ns=250,
    )
    assert span["traceId"] == trace_id
    assert span["spanId"] == span_id
    assert span["parentSpanId"] == "00f067aa0ba902b7"
    assert span["name"] == "HTTP GET"
    assert span["kind"] == 2  # SPAN_KIND_SERVER
    assert span["startTimeUnixNano"] == "100"
    assert span["endTimeUnixNano"] == "250"
    assert _span_attrs(span) == {
        "http.request.method": "GET",
        "http.route": "/api/v1/executions/{ident}",
        "url.path": "/api/v1/executions/abc",
        "http.response.status_code": "404",
    }
    assert span["status"] == {"code": 1}  # 4xx is a client error: OK, not ERROR

    ok = build_http_span(trace_id=trace_id, span_id=span_id, method="GET", path="/x",
                         status_code=200, start_ns=1, end_ns=2)
    assert ok["status"] == {"code": 1}
    assert "parentSpanId" not in ok
    assert "http.route" not in _span_attrs(ok)
    assert _span_attrs(ok)["url.path"] == "/x"
    for server_error in (500, 503):
        failed = build_http_span(trace_id=trace_id, span_id=span_id, method="POST", path="/x",
                                 status_code=server_error, start_ns=1, end_ns=2)
        assert failed["status"] == {"code": 2}  # ERROR
        assert failed["name"] == "HTTP POST"


def test_build_traces_payload_wraps_spans_with_resource():
    from backend.app.observability.otel import build_http_span, build_traces_payload

    trace_id, span_id = _new_ids()
    span = build_http_span(trace_id=trace_id, span_id=span_id, method="GET",
                           path="/api/v1/executions", route="/api/v1/executions",
                           status_code=200, start_ns=10, end_ns=20)
    payload = build_traces_payload([span], service_name="svc", service_version="1.2.3")

    resource_spans = payload["resourceSpans"][0]
    attrs = resource_spans["resource"]["attributes"]
    assert _attr_value(attrs, "service.name") == "svc"
    assert _attr_value(attrs, "service.version") == "1.2.3"
    scope_spans = resource_spans["scopeSpans"][0]
    assert scope_spans["scope"] == {"name": "aegistrace", "version": "1.2.3"}
    assert scope_spans["spans"] == [span]


def test_record_http_span_skips_probe_paths_and_invalid_ids(collector):
    from backend.app.observability.otel import OTelExporter, should_skip_path

    exporter = OTelExporter(endpoint=collector.endpoint)
    trace_id, span_id = _new_ids()
    for path in ("/healthz", "/readyz", "/metrics", "/healthz/"):
        assert exporter.record_http_span(trace_id=trace_id, span_id=span_id, method="GET",
                                         path=path, status_code=200, start_ns=1, end_ns=2) is False
    assert exporter.record_http_span(trace_id="not-hex", span_id=span_id, method="GET",
                                     path="/api/v1/executions", status_code=200,
                                     start_ns=1, end_ns=2) is False
    assert exporter.record_http_span(trace_id=trace_id, span_id="short", method="GET",
                                     path="/api/v1/executions", status_code=200,
                                     start_ns=1, end_ns=2) is False
    assert exporter.record_http_span(trace_id="0" * 32, span_id=span_id, method="GET",
                                     path="/api/v1/executions", status_code=200,
                                     start_ns=1, end_ns=2) is False
    assert exporter.buffered_span_count == 0

    assert exporter.record_http_span(trace_id=trace_id, span_id=span_id, method="GET",
                                     path="/api/v1/executions", status_code=200,
                                     start_ns=1, end_ns=2) is True
    assert exporter.buffered_span_count == 1

    assert should_skip_path("/healthz") is True
    assert should_skip_path("/readyz") is True
    assert should_skip_path("/metrics") is True
    assert should_skip_path("/metrics/") is True
    assert should_skip_path("/api/v1/metrics") is False


def test_export_interval_is_clamped():
    from backend.app.observability.otel import OTelExporter

    def interval(value: float) -> float:
        return OTelExporter(endpoint="http://127.0.0.1:1", export_interval_seconds=value).interval_seconds

    assert interval(0.0) == 0.05
    assert interval(0.001) == 0.05
    assert interval(-5.0) == 0.05
    assert interval(0.05) == 0.05
    assert interval(42.0) == 42.0
    assert interval(1e9) == 3600.0


def test_buffer_is_bounded_and_drops_oldest(collector):
    from backend.app.observability.otel import OTelExporter

    exporter = OTelExporter(
        endpoint=collector.endpoint,
        max_buffer=2,
        export_interval_seconds=0.05,
        service_version="test",
    )
    for path in ("/first", "/second", "/third"):
        trace_id, span_id = _new_ids()
        assert exporter.record_http_span(trace_id=trace_id, span_id=span_id, method="GET",
                                         path=path, status_code=200, start_ns=1, end_ns=2) is True
    assert exporter.buffered_span_count == 2
    assert exporter.dropped_spans == 1

    async def _run() -> None:
        await exporter.start()
        try:
            await exporter.flush()
        finally:
            await exporter.stop()

    asyncio.run(_run())

    traces = _json_bodies(collector, "/v1/traces")
    assert len(traces) == 1
    spans = traces[0]["resourceSpans"][0]["scopeSpans"][0]["spans"]
    assert [_span_attrs(span)["url.path"] for span in spans] == ["/second", "/third"]
    # metrics were not configured on this exporter -> nothing posted to /v1/metrics
    assert collector.paths() == ["/v1/traces"]


# --- application wiring ---------------------------------------------------------------


def test_noop_when_endpoint_unset(test_env, monkeypatch):
    monkeypatch.delenv("AEGISTRACE_OTEL_ENDPOINT", raising=False)
    from fastapi.testclient import TestClient

    from backend.app.core.config import get_settings
    get_settings.cache_clear()
    from backend.app.main import create_app

    app = create_app()
    assert app.state.otel_exporter is None
    with TestClient(app) as client:
        assert app.state.otel_exporter is None
        health = client.get("/healthz")
        assert health.status_code == 200
        assert health.json()["status"] == "ok"
        assert client.get("/metrics").status_code == 401  # unchanged auth behaviour
        # no exporter means nothing was scheduled
        assert getattr(app.state, "otel_exporter", None) is None


def test_otel_app_starts_exporter_task(otel_app):
    client, app = otel_app
    exporter = app.state.otel_exporter
    assert exporter is not None
    assert exporter.running is True
    assert exporter.interval_seconds == 0.05
    assert exporter.max_buffer == 25
    assert exporter.endpoint


def test_end_to_end_metrics_and_traces_export(otel_app, collector):
    from backend.app.main import VERSION

    client, app = otel_app
    admin_key = _provision_admin(app)

    assert client.get("/healthz").status_code == 200
    response = client.get("/api/v1/executions", headers={"X-API-Key": admin_key})
    assert response.status_code == 200
    _version, trace_id, span_id, _flags = response.headers["traceparent"].split("-")

    # Wait for a flush that includes the post-request state: traces present AND the latest
    # metrics export already reflecting both requests. Waiting only for the paths can race
    # with the post-request metrics POST (the startup flush's 0.0 metrics body may still be
    # the latest one observed) — reproduced on a loaded PostgreSQL run.
    _wait_until(
        lambda: {"/v1/metrics", "/v1/traces"} <= set(collector.paths())
        and _latest_requests_total(collector) >= 2.0
    )
    requests = collector.snapshot()

    # every export is OTLP/HTTP JSON with the configured collector headers
    for item in requests:
        assert item["content_type"] == "application/json"
        assert item["headers"]["x-otel-token"] == COLLECTOR_TOKEN
        assert item["headers"]["x-scope-orgid"] == ORG_HEADER
    assert set(collector.paths()) <= {"/v1/metrics", "/v1/traces"}

    # --- traces ---
    spans: list[dict[str, Any]] = []
    for body in _json_bodies(collector, "/v1/traces"):
        resource_spans = body["resourceSpans"][0]
        assert _attr_value(resource_spans["resource"]["attributes"], "service.name") == "aegistrace"
        assert resource_spans["scopeSpans"][0]["scope"] == {"name": "aegistrace", "version": VERSION}
        spans.extend(resource_spans["scopeSpans"][0]["spans"])

    exported_paths = [_span_attrs(span)["url.path"] for span in spans]
    assert "/api/v1/executions" in exported_paths
    assert not {"/healthz", "/readyz", "/metrics"} & set(exported_paths)

    api_span = next(s for s in spans if _span_attrs(s)["url.path"] == "/api/v1/executions")
    assert api_span["name"] == "HTTP GET"
    assert api_span["kind"] == 2
    assert api_span["traceId"] == trace_id  # W3C trace id from the response traceparent
    assert api_span["spanId"] == span_id
    assert int(api_span["endTimeUnixNano"]) >= int(api_span["startTimeUnixNano"]) > 0
    assert api_span["status"] == {"code": 1}
    assert _span_attrs(api_span) == {
        "http.request.method": "GET",
        "http.route": "/api/v1/executions",
        "url.path": "/api/v1/executions",
        "http.response.status_code": "200",
    }

    # --- metrics ---
    metric_bodies = _json_bodies(collector, "/v1/metrics")
    assert metric_bodies
    latest = metric_bodies[-1]["resourceMetrics"][0]
    assert _attr_value(latest["resource"]["attributes"], "service.name") == "aegistrace"
    assert latest["scopeMetrics"][0]["scope"] == {"name": "aegistrace", "version": VERSION}
    by_name = {item["name"]: item for item in latest["scopeMetrics"][0]["metrics"]}

    total_point = by_name["aegistrace_http_requests_total"]["sum"]["dataPoints"][0]
    assert total_point["asDouble"] >= 2.0  # /healthz + /api/v1/executions
    assert total_point["startTimeUnixNano"].isdigit()
    assert total_point["timeUnixNano"].isdigit()
    assert "aegistrace_http_requests_errors_total" in by_name
    p50 = by_name["aegistrace_http_duration_ms_2xx_p50_ms"]["gauge"]["dataPoints"][0]
    assert p50["asDouble"] >= 0.0
    assert "aegistrace_http_duration_ms_2xx_p95_ms" in by_name


def test_collector_errors_are_swallowed(otel_app, collector):
    client, app = otel_app
    collector.set_status(500)
    admin_key = _provision_admin(app)

    assert client.get("/healthz").status_code == 200
    assert client.get("/api/v1/executions", headers={"X-API-Key": admin_key}).status_code == 200

    # wait until the background task actually attempted an export that received a 500
    # (a request recorded before set_status(500) got a 200 — only count the 500 responses)
    _wait_until(lambda: any(r.get("status_sent") == 500 for r in collector.snapshot()))
    assert any(r.get("status_sent") == 500 for r in collector.snapshot())
    assert all(item["path"] in ("/v1/metrics", "/v1/traces") for item in collector.snapshot())

    # requests keep working after failed exports; the exporter task is still alive
    assert client.get("/api/v1/executions", headers={"X-API-Key": admin_key}).status_code == 200
    assert app.state.otel_exporter is not None
    assert app.state.otel_exporter.running is True
    # exiting the TestClient context triggers the final flush against the 500 collector
    # without raising -> verified by this test completing


# --- audit hardening (v0.10.1): log sanitisation + span path cap ----------------------


def test_sanitize_endpoint_strips_userinfo_and_query() -> None:
    from backend.app.observability.otel import sanitize_endpoint

    assert (
        sanitize_endpoint("https://user:secret@collector.example:4318/otlp?token=abc#frag")
        == "https://collector.example:4318/otlp"
    )
    assert sanitize_endpoint("http://collector:4318") == "http://collector:4318"
    assert sanitize_endpoint("https://[::1]:4318") == "https://[::1]:4318"
    assert "@" not in sanitize_endpoint("http://u:p@h:1")


def test_http_span_truncates_oversized_path() -> None:
    from backend.app.observability.otel import MAX_SPAN_PATH_CHARS, build_http_span

    long_path = "/" + "a" * 10_000
    span = build_http_span(
        trace_id="a" * 32, span_id="b" * 16, method="GET", path=long_path,
        status_code=404, start_ns=1, end_ns=2,
    )
    attrs = {a["key"]: a["value"] for a in span["attributes"]}
    assert len(attrs["url.path"]["stringValue"]) == MAX_SPAN_PATH_CHARS
    assert attrs["http.response.status_code"]["intValue"] == "404"


def test_exporter_error_logging_does_not_include_endpoint_userinfo(caplog) -> None:
    """Failure logs must not print credentials embedded in the configured endpoint."""
    import asyncio
    import logging as _logging

    from backend.app.observability.otel import OTelExporter

    exporter = OTelExporter(endpoint="http://user:supersecret@127.0.0.1:1/otlp", max_buffer=10)

    async def _run() -> bool:
        return await exporter._post("/v1/metrics", {"resourceMetrics": []})

    with caplog.at_level(_logging.DEBUG, logger="aegistrace.otel"):
        ok = asyncio.run(_run())
    assert ok is False
    text = "\n".join(rec.getMessage() for rec in caplog.records)
    assert "supersecret" not in text and "user:" not in text
