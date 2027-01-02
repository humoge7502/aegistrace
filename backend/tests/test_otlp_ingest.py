"""AG-005: OTLP/HTTP JSON trace receiver → provenance events."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from backend.app.collect.otlp import map_otlp_traces  # noqa: E402


def _span(trace_id: str, span_id: str, attrs: dict, start_ns: int = 1_700_000_000_000_000_000) -> dict:
    return {
        "traceId": trace_id, "spanId": span_id,
        "startTimeUnixNano": start_ns,
        "attributes": [{"key": k, "value": v} for k, v in attrs.items()],
    }


def _val(v):
    if isinstance(v, bool):
        return {"boolValue": v}
    if isinstance(v, int):
        return {"intValue": str(v)}
    if isinstance(v, float):
        return {"doubleValue": v}
    return {"stringValue": v}


def _payload(spans: list[dict], service: str = "checkout-agent") -> dict:
    return {
        "resourceSpans": [{
            "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": service}}]},
            "scopeSpans": [{"spans": spans}],
        }],
    }


def _span_with(trace_id, span_id, **attrs):
    return _span(trace_id, span_id, {k: _val(v) for k, v in attrs.items()})


def test_maps_genai_mcp_tool_retrieval_spans_into_one_execution():
    payload = _payload([
        _span_with("a" * 32, "s1", **{"gen_ai.system": "openai", "gen_ai.request.model": "gpt-4o",
                                      "gen_ai.usage.input_tokens": 12}),
        _span_with("a" * 32, "s2", **{"mcp.server.name": "crm", "mcp.tool.name": "find_customer"}),
        _span_with("a" * 32, "s3", **{"gen_ai.tool.name": "send_email"}),
        _span_with("a" * 32, "s4", **{"retrieval.index": "kb://policies"}),
        _span_with("a" * 32, "s5", **{"http.method": "GET"}),  # irrelevant span is skipped
    ])
    events = map_otlp_traces(payload)
    kinds = [e["kind"] for e in events]
    assert kinds.count("execution.started") == 1
    assert kinds.count("execution.finished") == 1
    steps = [e for e in events if e["kind"] == "step.ended"]
    assert len(steps) == 4
    assert [s["payload"]["seq"] for s in steps] == [1, 2, 3, 4]
    targets = {s["payload"]["target"]: s["payload"]["kind"] for s in steps}
    assert targets["openai/gpt-4o"] == "model"
    assert targets["mcp://crm"] == "mcp"
    assert targets["tool:send_email"] == "tool"
    assert targets["kb://policies"] == "retrieval"
    started = next(e for e in events if e["kind"] == "execution.started")
    assert started["payload"]["agent_ref"] == "checkout-agent"
    assert started["execution_external_id"].startswith("otlp-")
    assert started["payload"]["environment"] == "otlp"
    model_step = next(s for s in steps if s["payload"]["kind"] == "model")
    assert model_step["payload"]["meta"]["gen_ai.usage.input_tokens"] == 12


def test_prompt_and_content_attributes_are_hashed_not_stored():
    payload = _payload([
        _span_with("b" * 32, "s1", **{"gen_ai.system": "openai", "gen_ai.request.model": "gpt-4o",
                                      "gen_ai.prompt": "SECRET-PROMPT-TEXT"}),
    ])
    events = map_otlp_traces(payload)
    step = next(e for e in events if e["kind"] == "step.ended")
    meta = step["payload"]["meta"]
    assert "SECRET-PROMPT-TEXT" not in str(meta)
    assert meta["gen_ai.prompt_hash"].startswith("sha256:")


def test_malformed_payloads_are_ignored_without_raising():
    assert map_otlp_traces({}) == []
    assert map_otlp_traces({"resourceSpans": "nope"}) == []
    assert map_otlp_traces({"resourceSpans": [{"scopeSpans": [{"spans": [{"traceId": ""}]}]}]}) == []
    assert map_otlp_traces({"resourceSpans": [{"scopeSpans": [{"spans": [{"traceId": "c" * 32}]}]}]}) == []


def test_otlp_endpoint_disabled_by_default_and_maps_when_enabled(client, provisioned):
    admin = {"X-API-Key": provisioned["admin_key"]}
    payload = _payload([
        _span_with("d" * 32, "s1", **{"gen_ai.system": "anthropic", "gen_ai.request.model": "claude"}),
    ])
    r = client.post("/api/v1/ingest/otlp/v1/traces", headers=admin, json=payload)
    assert r.status_code == 404

    settings = client.app.state.settings
    settings.otel_ingest_enabled = True
    try:
        r = client.post("/api/v1/ingest/otlp/v1/traces", headers=admin, json=payload)
        assert r.status_code == 200, r.text
        body = r.json()
        assert "partialSuccess" in body and body["accepted"] >= 3
        # execution is visible with the mapped model step
        exts = client.get("/api/v1/executions", headers=admin).json()
        ext = next(e for e in exts if e["external_id"].startswith("otlp-"))
        detail = client.get(f"/api/v1/executions/{ext['external_id']}", headers=admin).json()
        assert detail["agent_ref"] == "checkout-agent"
        assert any(s["target"] == "anthropic/claude" and s["kind"] == "model" for s in detail["steps"])
        # replaying the same trace is idempotent (deduplicated by event_id)
        r2 = client.post("/api/v1/ingest/otlp/v1/traces", headers=admin, json=payload)
        assert r2.status_code == 200
        exts2 = client.get("/api/v1/executions", headers=admin).json()
        assert sum(1 for e in exts2 if e["external_id"] == ext["external_id"]) == 1
        # viewer cannot ingest
        assert client.post("/api/v1/ingest/otlp/v1/traces",
                           headers={"X-API-Key": provisioned["viewer_key"]},
                           json=payload).status_code == 403
        # malformed JSON body -> 400
        assert client.post("/api/v1/ingest/otlp/v1/traces",
                           headers={**admin, "Content-Type": "application/json"},
                           content="not-json").status_code == 400
    finally:
        settings.otel_ingest_enabled = False
