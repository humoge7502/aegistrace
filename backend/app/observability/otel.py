"""Zero-dependency OpenTelemetry OTLP/HTTP JSON exporter (metrics + HTTP server spans).

This is a deliberately small, best-effort exporter — it does **not** use the OpenTelemetry
SDK (no new dependencies; ``httpx`` is already required by the backend). When
``settings.otel_endpoint`` is configured the FastAPI app records one server span per
HTTP request into a bounded in-memory buffer, and a background asyncio task periodically
pushes OTLP/HTTP JSON (``Content-Type: application/json``) to the collector:

* ``POST {endpoint}/v1/metrics`` — cumulative sums for the in-process counters
  (``aegistrace_<counter>``) and gauges for the HTTP latency percentiles
  (``aegistrace_http_duration_ms_<2xx|4xx|5xx>_p50_ms`` / ``_p95_ms``);
* ``POST {endpoint}/v1/traces`` — buffered HTTP server spans (``HTTP <METHOD>``).

When the endpoint is unset nothing is started and nothing is sent. Every collector
interaction is best-effort: errors are logged at debug level and never propagate into
request handling. See OPERATIONS.md ("OpenTelemetry export") for env vars, metric names
and limitations.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import math
import re
import threading
import time
from collections import deque
from collections.abc import Iterable, Mapping
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx

from backend.app.core.metrics import Metrics, MetricsSnapshot

logger = logging.getLogger("aegistrace.otel")

SCOPE_NAME = "aegistrace"
SKIP_PATHS: frozenset[str] = frozenset({"/healthz", "/readyz", "/metrics"})
# Counters exported as cumulative sums even before their first observation (value 0.0).
ALWAYS_EXPORTED_COUNTERS: tuple[str, ...] = ("http_requests_total", "http_requests_errors_total")
MIN_EXPORT_INTERVAL_SECONDS = 0.05
MAX_EXPORT_INTERVAL_SECONDS = 3600.0
DEFAULT_TIMEOUT_SECONDS = 3.0
# url.path is attacker-controlled (unauthenticated requests are recorded too): cap what we
# store in the bounded span buffer so long paths cannot amplify memory or evict real spans.
MAX_SPAN_PATH_CHARS = 1024

_TRACE_ID_RE = re.compile(r"^[0-9a-f]{32}$")
_SPAN_ID_RE = re.compile(r"^[0-9a-f]{16}$")

# OTLP proto enum values (JSON maps enums to their integer value)
_SPAN_KIND_SERVER = 2
_STATUS_CODE_OK = 1
_STATUS_CODE_ERROR = 2
_AGGREGATION_TEMPORALITY_CUMULATIVE = 2


def sanitize_endpoint(endpoint: str) -> str:
    """Log-safe form of an OTLP endpoint: strips userinfo and query/fragment.

    `httpx` turns URL userinfo into a Basic Authorization header, so credentials embedded in
    ``AEGISTRACE_OTEL_ENDPOINT`` must never reach logs. Query strings may carry tokens too.
    """
    try:
        parts = urlsplit(endpoint or "")
    except ValueError:
        return "<invalid-url>"
    host = parts.hostname or ""
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    netloc = host + (f":{parts.port}" if parts.port else "")
    return urlunsplit((parts.scheme, netloc, parts.path, "", ""))


# --- payload builders -----------------------------------------------------------------


def should_skip_path(path: str) -> bool:
    """Probe/scrape endpoints never produce spans."""
    normalized = (path or "/").rstrip("/") or "/"
    return normalized in SKIP_PATHS


def _clamp_interval(seconds: float) -> float:
    try:
        value = float(seconds)
    except (TypeError, ValueError):
        return 15.0
    if not math.isfinite(value):
        return 15.0
    return min(MAX_EXPORT_INTERVAL_SECONDS, max(MIN_EXPORT_INTERVAL_SECONDS, value))


def _request_headers(headers: Mapping[str, str] | None) -> dict[str, str]:
    """Collector request headers: configured extras + a fixed JSON content type."""
    merged = {
        str(k): str(v)
        for k, v in (headers or {}).items()
        if str(k).lower() != "content-type"
    }
    merged["Content-Type"] = "application/json"
    return merged


def _scope(service_version: str) -> dict[str, str]:
    return {"name": SCOPE_NAME, "version": service_version}


def build_resource_attributes(service_name: str, service_version: str = "") -> list[dict[str, Any]]:
    """OTLP resource attributes shared by the metrics and traces payloads."""
    attributes: list[dict[str, Any]] = [
        {"key": "service.name", "value": {"stringValue": service_name or SCOPE_NAME}},
    ]
    if service_version:
        attributes.append({"key": "service.version", "value": {"stringValue": service_version}})
    attributes.append({"key": "telemetry.sdk.name", "value": {"stringValue": "aegistrace-otel"}})
    attributes.append({"key": "telemetry.sdk.language", "value": {"stringValue": "python"}})
    return attributes


def _trace_status_code(http_status: int) -> int:
    """OTLP StatusCode: ERROR (2) for server failures (5xx), OK (1) otherwise."""
    return _STATUS_CODE_ERROR if int(http_status) >= 500 else _STATUS_CODE_OK


def build_http_span(
    *,
    trace_id: str,
    span_id: str,
    method: str,
    path: str,
    status_code: int,
    start_ns: int,
    end_ns: int,
    route: str | None = None,
    parent_span_id: str | None = None,
) -> dict[str, Any]:
    """Build one OTLP JSON span for an HTTP server request."""
    verb = method.upper()
    attributes: list[dict[str, Any]] = [
        {"key": "http.request.method", "value": {"stringValue": verb}},
    ]
    if route:
        attributes.append({"key": "http.route", "value": {"stringValue": route}})
    attributes.append({"key": "url.path", "value": {"stringValue": (path or "")[:MAX_SPAN_PATH_CHARS]}})
    attributes.append({"key": "http.response.status_code", "value": {"intValue": str(int(status_code))}})
    span: dict[str, Any] = {
        "traceId": trace_id,
        "spanId": span_id,
        "name": f"HTTP {verb}",
        "kind": _SPAN_KIND_SERVER,
        "startTimeUnixNano": str(int(start_ns)),
        "endTimeUnixNano": str(int(end_ns)),
        "attributes": attributes,
        "status": {"code": _trace_status_code(status_code)},
    }
    if parent_span_id:
        span["parentSpanId"] = parent_span_id
    return span


def build_traces_payload(
    spans: Iterable[dict[str, Any]],
    *,
    service_name: str,
    service_version: str = "",
) -> dict[str, Any]:
    """Wrap span dicts in an OTLP ``resourceSpans`` envelope."""
    return {
        "resourceSpans": [
            {
                "resource": {"attributes": build_resource_attributes(service_name, service_version)},
                "scopeSpans": [
                    {
                        "scope": _scope(service_version),
                        "spans": [dict(span) for span in spans],
                    }
                ],
            }
        ]
    }


def _metric_name(name: str) -> str:
    return name if name.startswith("aegistrace_") else f"aegistrace_{name}"


def build_metrics_payload(
    snapshot: Mapping[str, Any],
    *,
    service_name: str,
    service_version: str = "",
    start_ns: int,
    now_ns: int | None = None,
) -> dict[str, Any]:
    """Build an OTLP ``resourceMetrics`` payload from a :meth:`Metrics.snapshot`."""
    start = str(int(start_ns))
    now = str(int(now_ns if now_ns is not None else time.time_ns()))
    counters: Mapping[str, float] = snapshot.get("counters") or {}
    durations: Mapping[str, Mapping[str, float]] = snapshot.get("durations") or {}

    # The two HTTP counters are always exported (0.0 until the first observation) so that
    # collector-side alert rules on ``aegistrace_http_requests_errors_total`` always have a
    # series to evaluate, even before the first error.
    counter_values: dict[str, float] = {name: 0.0 for name in ALWAYS_EXPORTED_COUNTERS}
    for name, value in counters.items():
        counter_values[str(name)] = float(value)

    metrics: list[dict[str, Any]] = []
    for name in sorted(counter_values):
        metrics.append({
            "name": _metric_name(name),
            "unit": "1",
            "sum": {
                "dataPoints": [
                    {
                        "startTimeUnixNano": start,
                        "timeUnixNano": now,
                        "asDouble": float(counter_values[name]),
                    }
                ],
                "aggregationTemporality": _AGGREGATION_TEMPORALITY_CUMULATIVE,
                "isMonotonic": True,
            },
        })
    for bucket in sorted(durations):
        summary = durations[bucket]
        for stat in ("p50_ms", "p95_ms"):
            if stat not in summary:
                continue
            metrics.append({
                "name": _metric_name(f"{bucket}_{stat}"),
                "unit": "ms",
                "gauge": {
                    "dataPoints": [
                        {
                            "timeUnixNano": now,
                            "asDouble": float(summary[stat]),
                        }
                    ]
                },
            })

    return {
        "resourceMetrics": [
            {
                "resource": {"attributes": build_resource_attributes(service_name, service_version)},
                "scopeMetrics": [
                    {
                        "scope": _scope(service_version),
                        "metrics": metrics,
                    }
                ],
            }
        ]
    }


# --- exporter -------------------------------------------------------------------------


class OTelExporter:
    """Bounded, non-blocking, best-effort OTLP/HTTP JSON exporter.

    The request path only appends span dicts to a bounded deque (oldest dropped);
    network I/O happens in :meth:`flush`, driven by a background asyncio task started
    with :meth:`start` and stopped (with a final flush) by :meth:`stop`.
    """

    def __init__(
        self,
        *,
        endpoint: str,
        service_name: str = SCOPE_NAME,
        service_version: str = "",
        headers: Mapping[str, str] | None = None,
        export_interval_seconds: float = 15.0,
        max_buffer: int = 2000,
        metrics: Metrics | None = None,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        if not endpoint:
            raise ValueError("otel endpoint must be a non-empty URL")
        self._endpoint = endpoint.rstrip("/")
        self._service_name = service_name or SCOPE_NAME
        self._service_version = service_version
        self._headers = _request_headers(headers)
        self._interval = _clamp_interval(export_interval_seconds)
        self._max_buffer = max(1, int(max_buffer))
        self._spans: deque[dict[str, Any]] = deque(maxlen=self._max_buffer)
        self._lock = threading.Lock()
        self._dropped_spans = 0
        self._metrics = metrics
        self._timeout = timeout_seconds
        self._client: httpx.AsyncClient | None = None
        self._task: asyncio.Task[None] | None = None
        self._start_ns = time.time_ns()

    # -- read-only introspection ---------------------------------------------------
    @property
    def endpoint(self) -> str:
        return self._endpoint

    @property
    def service_name(self) -> str:
        return self._service_name

    @property
    def interval_seconds(self) -> float:
        return self._interval

    @property
    def max_buffer(self) -> int:
        return self._max_buffer

    @property
    def dropped_spans(self) -> int:
        with self._lock:
            return self._dropped_spans

    @property
    def buffered_span_count(self) -> int:
        with self._lock:
            return len(self._spans)

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    # -- request-path recording (non-blocking) -------------------------------------
    def record_span(self, span: Mapping[str, Any]) -> None:
        """Append an OTLP span to the bounded buffer; oldest spans are dropped."""
        with self._lock:
            if len(self._spans) >= self._max_buffer:
                self._dropped_spans += 1
            self._spans.append(dict(span))

    def record_http_span(
        self,
        *,
        trace_id: str,
        span_id: str,
        method: str,
        path: str,
        status_code: int,
        start_ns: int,
        end_ns: int,
        route: str | None = None,
        parent_span_id: str | None = None,
    ) -> bool:
        """Record one HTTP server span. Returns False when the span was not recorded
        (probe path or malformed W3C ids)."""
        if should_skip_path(path):
            return False
        trace = (trace_id or "").lower()
        span = (span_id or "").lower()
        if not _TRACE_ID_RE.match(trace) or set(trace) == {"0"}:
            return False
        if not _SPAN_ID_RE.match(span) or set(span) == {"0"}:
            return False
        parent = (parent_span_id or "").lower()
        parent = parent if _SPAN_ID_RE.match(parent) and set(parent) != {"0"} else None
        self.record_span(build_http_span(
            trace_id=trace,
            span_id=span,
            parent_span_id=parent,
            method=method,
            path=path,
            route=route,
            status_code=status_code,
            start_ns=start_ns,
            end_ns=end_ns,
        ))
        return True

    # -- lifecycle ------------------------------------------------------------------
    async def start(self) -> None:
        """Start the background flush task (idempotent)."""
        if self._task is not None and not self._task.done():
            return
        self._ensure_client()
        self._task = asyncio.create_task(self._flush_loop(), name="aegistrace-otel-flush")

    async def stop(self) -> None:
        """Cancel the background task, push a final batch and close the HTTP client."""
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        try:
            await self.flush()
        except Exception:  # pragma: no cover - flush() is already defensive
            logger.debug("otel final flush failed", exc_info=True)
        client, self._client = self._client, None
        if client is not None:
            with contextlib.suppress(Exception):
                await client.aclose()

    # -- flushing -------------------------------------------------------------------
    async def flush(self) -> None:
        """Drain the span buffer and push spans plus current metrics (best effort)."""
        spans = self._drain_spans()
        if spans:
            await self._post("/v1/traces", build_traces_payload(
                spans,
                service_name=self._service_name,
                service_version=self._service_version,
            ))
        if self._metrics is not None:
            try:
                snapshot: MetricsSnapshot = self._metrics.snapshot()
            except Exception:  # pragma: no cover - defensive
                logger.debug("otel metrics snapshot failed", exc_info=True)
                return
            payload = build_metrics_payload(
                snapshot,
                service_name=self._service_name,
                service_version=self._service_version,
                start_ns=self._start_ns,
                now_ns=time.time_ns(),
            )
            if payload["resourceMetrics"][0]["scopeMetrics"][0]["metrics"]:
                await self._post("/v1/metrics", payload)

    async def _flush_loop(self) -> None:
        while True:
            await asyncio.sleep(self._interval)
            try:
                await self.flush()
            except Exception:  # pragma: no cover - flush() is already defensive
                logger.debug("otel periodic flush failed", exc_info=True)

    def _drain_spans(self) -> list[dict[str, Any]]:
        with self._lock:
            spans = list(self._spans)
            self._spans.clear()
        return spans

    def _ensure_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(timeout=self._timeout)
        return self._client

    async def _post(self, path: str, payload: dict[str, Any]) -> bool:
        """POST one OTLP JSON payload; collector errors are swallowed (debug logged)."""
        url = f"{self._endpoint}{path}"
        log_url = f"{sanitize_endpoint(self._endpoint)}{path}"
        try:
            body = json.dumps(payload, separators=(",", ":"), default=str).encode("utf-8")
            response = await self._ensure_client().post(url, content=body, headers=self._headers)
        except Exception as exc:  # asyncio.CancelledError is a BaseException: it propagates
            logger.debug("otel export failed url=%s error=%s", log_url, exc)
            return False
        if response.status_code >= 400:
            logger.debug("otel collector rejected export url=%s status=%s", log_url, response.status_code)
            return False
        return True
