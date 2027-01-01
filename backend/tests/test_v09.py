"""v0.9 hardening tests: limiter eviction, security headers, readiness, metrics,
signing-key startup sync, evidence verify-full, SDK spool/dedupe, new detections."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

H = lambda s: "sha256:" + __import__("hashlib").sha256(s.encode()).hexdigest()


def emit(client, key, events):
    r = client.post("/api/v1/events/batch", headers={"X-API-Key": key}, json={"events": events})
    assert r.status_code == 200, r.text
    return r.json()


def run(client, provisioned, run_id, steps, agent="v09-agent", extras=None, prompt=None):
    events = [{"kind": "execution.started", "execution_external_id": run_id,
               "payload": {"agent_ref": agent, **(extras or {})}}]
    if prompt:
        events.append({"kind": "prompt.pinned", "execution_external_id": run_id,
                       "payload": {"role": "system", "hash": prompt}})
    for i, s in enumerate(steps, 1):
        events.append({"kind": "step.ended", "execution_external_id": run_id,
                       "payload": {"seq": i, **s}})
    events.append({"kind": "output.produced", "execution_external_id": run_id,
                   "payload": {"digest": H(f"out-{run_id}")}})
    events.append({"kind": "execution.finished", "execution_external_id": run_id,
                   "payload": {"status": "completed"}})
    r = emit(client, provisioned["agent_key"], events)
    return r["results"][-1]


def detections_for(client, provisioned, execution_id):
    r = client.get(f"/api/v1/detections?execution_id={execution_id}",
                   headers={"X-API-Key": provisioned["admin_key"]})
    assert r.status_code == 200, r.text
    return r.json()


def test_rate_limiter_eviction_preserves_existing_buckets():
    from backend.app.core.security import RateLimiter
    limiter = RateLimiter(per_minute=10)
    limiter.MAX_BUCKETS = 10
    # Fill 10 buckets
    for i in range(10):
        limiter.allow(f"s-{i}")
    # Next subject triggers bounded eviction (only oldest ~10% removed)
    limiter.allow("s-new")
    assert len(limiter._buckets) <= 10
    # Most recent subjects must still have buckets (not wiped by clear())
    assert "s-9" in limiter._buckets
    assert "s-new" in limiter._buckets
    assert "s-0" not in limiter._buckets


def test_security_headers_extended(client):
    r = client.get("/healthz")
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["X-Frame-Options"] == "DENY"
    assert r.headers["Content-Security-Policy"] == "default-src 'none'"
    assert r.headers["Permissions-Policy"] == "geolocation=(), microphone=(), camera=()"


def test_readyz_reports_database_and_key(client):
    r = client.get("/readyz")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ready"
    assert body["database"] == "ok"
    assert body["key_id"]


def test_metrics_include_http_histogram_and_pending_approvals(client, provisioned):
    # make a couple of requests so the middleware records samples
    client.get("/healthz")
    r = client.get("/metrics", headers={"X-API-Key": provisioned["admin_key"]})
    assert r.status_code == 200
    text = r.text
    assert "http_requests_total" in text
    assert "http_duration_ms_2xx" in text
    assert "aegistrace_pending_approvals" in text
    assert "aegistrace_ingest_queue_depth" in text


def test_evidence_verify_full_returns_signing_keys(client, provisioned):
    r = client.get("/api/v1/evidence/chain/verify-full",
                   headers={"X-API-Key": provisioned["viewer_key"]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["valid"] is True
    assert isinstance(body["signing_keys"], list) and body["signing_keys"]


def test_key_rotation_updates_app_state_and_signs_with_new_key(client, provisioned, demo_baseline):
    client.post("/api/v1/baselines", headers={"X-API-Key": provisioned["admin_key"]},
                json=demo_baseline)
    rot = client.post("/api/v1/keys/rotate", headers={"X-API-Key": provisioned["admin_key"]})
    assert rot.status_code == 200, rot.text
    new_key_id = rot.json()["key_id"]
    # app state bound to rotated active key
    assert client.app.state.key_id == new_key_id
    res = run(client, provisioned, "v09-rot-run", [
        {"kind": "model", "target": "demo-model@1", "digest": "sha256:" + "1" * 64},
        {"kind": "retrieval", "target": "kb://policies"},
        {"kind": "mcp", "target": "mcp://crm-fixture", "digest": "sha256:" + "2" * 64},
        {"kind": "tool", "target": "tool:send_email", "digest": "sha256:" + "3" * 64},
    ], agent="support-agent", prompt="sha256:" + "a" * 64)
    assert res["trust_state"] == "TRUSTED"
    certs = client.get("/api/v1/certificates", headers={"X-API-Key": provisioned["admin_key"]}).json()
    cert = next(c for c in certs if c["serial"] == res["certificate"])
    assert cert["key_id"] == new_key_id
    verify = client.post(f"/api/v1/certificates/{cert['serial']}/verify",
                         headers={"X-API-Key": provisioned["admin_key"]}).json()
    assert verify["valid"] is True


def test_detection_combination_07_rules_loaded():
    from backend.app.detect.rules import RULES, RULES_BY_ID, RULES_VERSION
    ids = {r.id for r in RULES}
    assert {"AT-D013", "AT-D014"} <= ids
    assert RULES_VERSION == "1.1.0"
    assert "AT-D013" in RULES_BY_ID and "AT-D014" in RULES_BY_ID


def test_detection_at_d013_self_rerun_claim(client, provisioned):
    res = run(client, provisioned, "v09-d013", [{"kind": "model", "target": "m1"}],
              agent="d013-agent", extras={"rerun_of": "v09-d013"})
    dets = detections_for(client, provisioned, res["execution_id"])
    assert any(d["rule_id"] == "AT-D013" for d in dets), dets


def test_detection_at_d014_remote_mcp_transport_outside_contract(client, provisioned):
    res = run(client, provisioned, "v09-d014", [
        {"kind": "mcp", "target": "mcp://remote-x",
         "meta": {"transport": "http", "remote": True}},
    ], agent="d014-agent")
    dets = detections_for(client, provisioned, res["execution_id"])
    assert any(d["rule_id"] == "AT-D014" for d in dets), dets


def test_sdk_client_flush_sends_spooled_events_and_dedupes():
    from aegistrace.client import CollectorClient

    sent: list[list[dict]] = []

    class FakeResp:
        status_code = 200
        text = "ok"
        def raise_for_status(self): return None

    class FakeHttp:
        def post(self, url, headers=None, json=None):
            sent.append(json["events"])
            return FakeResp()
        def close(self): pass

    c = CollectorClient(endpoint="http://example.test", api_key="at_test",
                        max_retries=1, backoff_base=0)
    c._client = FakeHttp()
    # Seed spool with two events (one duplicate event_id)
    ev1 = c.event("execution.started", "ext-1", {"agent_ref": "a"})
    ev2 = c.event("execution.finished", "ext-1", {"status": "completed"})
    c._spool = None
    # direct spool simulation via _write_spool requires path; use memory spool check:
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        c._spool = Path(d) / "spool.jsonl"
        c._write_spool([ev1, ev1, ev2])
        assert c.pending() == 2
        remaining = c.flush()
        assert remaining == 0
        assert len(sent) == 1
        ids = [e["event_id"] for e in sent[0]]
        assert len(ids) == 2 and len(set(ids)) == 2
