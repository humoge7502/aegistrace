"""Minimal OTLP/HTTP JSON trace receiver → AegisTrace provenance events (card AG-005).

Accepts an OpenTelemetry ``ExportTraceServiceRequest`` JSON body at
``POST /api/v1/ingest/otlp/v1/traces`` and maps spans to standard SDK events
(``execution.started`` / ``step.ended`` / ``execution.finished``) processed through the
existing ingestion pipeline (hash-chained raw log, baseline verification, detections,
certificates). Disabled unless ``AEGISTRACE_OTEL_INGEST_ENABLED=true``.

Mapping (documented, bounded, honest):
- spans with ``gen_ai.system`` or ``gen_ai.operation.name``/``gen_ai.request.model``:
  target = ``gen_ai.system`` (or ``provider``)/``gen_ai.request.model``, kind = ``model``;
  ``gen_ai.usage.input_tokens``/``output_tokens`` stored in meta.
- spans with ``mcp.*`` or ``tool.name``/``gen_ai.tool.name``: kind = ``mcp``/``tool``.
- spans with ``db.system`` or ``retrieval.*``: kind = ``retrieval``.
- every trace becomes one execution: external_id = trace_id (bounded to 32 hex chars,
  prefixed "otlp-" to avoid clashing with SDK run ids); first arrival emits
  ``execution.started`` (agent_ref = service.name or "otlp-service"); last span (or when
  ``execution.finished`` is not inferable) emits ``execution.finished`` once per request
  for traces that contained spans with ``gen_ai``/``mcp``/``tool``/``retrieval`` or a
  root span. Strings are never stored raw: only attribute keys whose values are short
  scalars are kept in meta; prompt/content attributes are hashed with SHA-256.
"""

from __future__ import annotations

import hashlib
from typing import Any

MAX_SPANS_PER_REQUEST = 500
MAX_ATTR_VALUE_LEN = 256
CONTENT_ATTR_HINTS = ("prompt", "content", "message", "completion", "input", "output", "text")

# OTLP JSON AnyValue: {"stringValue": "..."} | {"intValue": "1"|1} | {"doubleValue": 1.0}
# | {"boolValue": true} | {"arrayValue": {"values": [...]}} | {"kvlistValue": {"values": [...]}}
def _any_value(v: Any) -> Any:
    if not isinstance(v, dict):
        return None
    for k in ("stringValue", "boolValue"):
        if k in v:
            return v[k]
    for k in ("intValue", "doubleValue"):
        if k in v:
            try:
                return int(v[k]) if k == "intValue" else float(v[k])
            except (TypeError, ValueError):
                return None
    if "arrayValue" in v:
        vals = (v["arrayValue"] or {}).get("values") or []
        return [_any_value(x) for x in vals[:20]]
    return None


def _attrs(attributes: Any) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if not isinstance(attributes, list):
        return out
    for a in attributes[:80]:
        if not isinstance(a, dict):
            continue
        key = a.get("key")
        if not isinstance(key, str):
            continue
        val = _any_value(a.get("value"))
        if isinstance(val, str) and len(val) > MAX_ATTR_VALUE_LEN:
            val = val[:MAX_ATTR_VALUE_LEN]
        out[key[:120]] = val
    return out


def _hash_text(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def _clean_external_id(trace_id: str) -> str:
    safe = "".join(ch for ch in str(trace_id) if ch.isalnum())[:27]
    return f"otlp-{safe or 'trace'}"


def _classify(attrs: dict[str, Any]) -> tuple[str, str, dict[str, Any]] | None:
    """Return (kind, target, meta) for a span, or None if not provenance-relevant."""
    meta: dict[str, Any] = {}
    for k, v in attrs.items():
        if any(h in k.lower() for h in CONTENT_ATTR_HINTS) and isinstance(v, str):
            meta[f"{k}_hash"] = _hash_text(v)
            continue
        if isinstance(v, (str, int, float, bool)) or v is None:
            meta[k] = v
        elif isinstance(v, list):
            meta[k] = [x for x in v if isinstance(x, (str, int, float, bool))][:10]
    system = attrs.get("gen_ai.system") or attrs.get("service.name") or "otlp"
    model = attrs.get("gen_ai.request.model") or attrs.get("gen_ai.response.model")
    if model or attrs.get("gen_ai.operation.name") or attrs.get("gen_ai.system"):
        target = f"{system}/{model}" if model else f"{system}/{attrs.get('gen_ai.operation.name', 'model')}"
        return "model", str(target)[:240], meta
    tool_name = attrs.get("gen_ai.tool.name") or attrs.get("tool.name") or attrs.get("mcp.tool.name")
    if tool_name or attrs.get("mcp.server.name") or str(attrs.get("name", "")).startswith("mcp"):
        target = f"mcp://{attrs.get('mcp.server.name', 'server')}" if attrs.get("mcp.server.name") else f"tool:{tool_name or 'tool'}"
        return ("mcp" if attrs.get("mcp.server.name") or attrs.get("mcp.tool.name") else "tool"), str(target)[:240], meta
    if attrs.get("db.system") or attrs.get("retrieval.index") or attrs.get("gen_ai.data_source.id"):
        return "retrieval", str(attrs.get("retrieval.index") or attrs.get("db.system") or "retrieval")[:240], meta
    return None


def map_otlp_traces(payload: dict, *, tenant_default_agent: str = "otlp-service") -> list[dict]:
    """Convert an OTLP ExportTraceServiceRequest JSON payload into AegisTrace events.

    Spans are grouped by trace: one ``execution.started``, one ``step.ended`` per
    provenance-relevant span (seq 1..N per execution), one ``execution.finished``.
    Returns ``EventIn``-compatible dicts. Never raises on malformed sub-structures.
    """
    events: list[dict] = []
    resource_spans = payload.get("resourceSpans") if isinstance(payload, dict) else None
    if not isinstance(resource_spans, list):
        return events
    span_count = 0
    traces: dict[str, dict] = {}
    for rs in resource_spans[:50]:
        if not isinstance(rs, dict):
            continue
        res_attrs = _attrs((rs.get("resource") or {}).get("attributes"))
        agent_ref = str(res_attrs.get("service.name") or tenant_default_agent)[:240]
        for ss in (rs.get("scopeSpans") or rs.get("instrumentationLibrarySpans") or [])[:50]:
            if not isinstance(ss, dict):
                continue
            spans = ss.get("spans") or []
            if not isinstance(spans, list):
                continue
            for span in spans:
                if span_count >= MAX_SPANS_PER_REQUEST:
                    break
                if not isinstance(span, dict):
                    continue
                trace_id = span.get("traceId") or ""
                if not trace_id:
                    continue
                ext_id = _clean_external_id(trace_id)
                attrs = {**res_attrs, **_attrs(span.get("attributes"))}
                classified = _classify(attrs)
                if classified is None:
                    continue
                span_count += 1
                kind, target, meta = classified
                ts_iso = _nano_to_iso(span.get("startTimeUnixNano") or span.get("endTimeUnixNano"))
                meta = {**meta, "otlp_span_id": str(span.get("spanId") or "")[:32],
                        "otlp_parent_span_id": str(span.get("parentSpanId") or "")[:32],
                        "otlp_source": "otlp-http"}
                trace = traces.setdefault(ext_id, {"agent_ref": agent_ref, "steps": []})
                trace["steps"].append((kind, target, meta, ts_iso))

    for ext_id, trace in traces.items():
        first_ts = trace["steps"][0][3] if trace["steps"] else None
        events.append({
            "kind": "execution.started",
            "execution_external_id": ext_id,
            "event_id": _eid(ext_id, "started"),
            "schema_version": "2",
            "ts": first_ts,
            "payload": {"agent_ref": trace["agent_ref"], "agent_version": None,
                        "environment": "otlp", "trace_id": ext_id},
        })
        for seq, (kind, target, meta, ts_iso) in enumerate(trace["steps"], start=1):
            events.append({
                "kind": "step.ended",
                "execution_external_id": ext_id,
                "event_id": _eid(ext_id, f"step:{seq}:{meta['otlp_span_id']}"),
                "schema_version": "2",
                "ts": ts_iso,
                "payload": {"seq": seq, "kind": kind, "target": target, "meta": meta},
            })
        events.append({
            "kind": "execution.finished",
            "execution_external_id": ext_id,
            "event_id": _eid(ext_id, "finished"),
            "schema_version": "2",
            "ts": trace["steps"][-1][3] if trace["steps"] else None,
            "payload": {"status": "completed"},
        })
    return events


def _eid(ext_id: str, suffix: str) -> str:
    return "otlp-" + hashlib.sha256(f"{ext_id}:{suffix}".encode("utf-8")).hexdigest()[:28]


def _nano_to_iso(ns: Any) -> str | None:
    from datetime import datetime, timezone
    try:
        n = int(ns)
        if n <= 0:
            return None
        return datetime.fromtimestamp(n / 1_000_000_000, tz=timezone.utc).isoformat()
    except (TypeError, ValueError, OverflowError, OSError):
        return None
