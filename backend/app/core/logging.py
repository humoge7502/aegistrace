"""Structured logging + W3C trace-context helpers.

Log lines carry `request_id`, `trace_id` and `span_id` (contextvars populated by
the request middleware in main.py). `AEGISTRACE_LOG_JSON=true` switches the root
handler to JSON output. No external dependency is required; an OTel exporter is
still future work.
"""

from __future__ import annotations

import contextvars
import datetime
import json
import logging
import re
import uuid

request_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("aegistrace_request_id", default="-")
trace_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("aegistrace_trace_id", default="-")
span_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("aegistrace_span_id", default="-")

_TRACEPARENT_RE = re.compile(r"^00-([0-9a-f]{32})-([0-9a-f]{16})-([0-9a-f]{2})$")


def parse_traceparent(value: str | None) -> tuple[str, str] | None:
    """Parse a W3C traceparent header; returns (trace_id, parent_span_id) or None."""
    if not value:
        return None
    m = _TRACEPARENT_RE.match(value.strip().lower())
    if not m:
        return None
    trace_id, span_id, _flags = m.groups()
    if set(trace_id) == {"0"} or set(span_id) == {"0"}:
        return None
    return trace_id, span_id


def new_trace_context() -> tuple[str, str]:
    return uuid.uuid4().hex, uuid.uuid4().hex[:16]


def format_traceparent(trace_id: str, span_id: str) -> str:
    return f"00-{trace_id}-{span_id}-01"


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict = {
            "ts": datetime.datetime.fromtimestamp(record.created, datetime.timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
            "request_id": request_id_var.get(),
            "trace_id": trace_id_var.get(),
            "span_id": span_id_var.get(),
        }
        extra = getattr(record, "extra_fields", None)
        if isinstance(extra, dict):
            payload.update(extra)
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, default=str)


def configure_logging(log_json: bool, level: str = "INFO") -> None:
    """Idempotently install the JSON formatter on the root logger when requested."""
    root = logging.getLogger()
    numeric = getattr(logging, level.upper(), logging.INFO)
    root.setLevel(numeric)
    if not log_json:
        return
    for h in list(root.handlers):
        if getattr(h, "_aegistrace_json", False):
            return
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    handler._aegistrace_json = True  # type: ignore[attr-defined]
    root.addHandler(handler)
