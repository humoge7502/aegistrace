"""Input-handling and abuse-resistance hardening tests (safe, local, negative cases)."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def _batch(client, provisioned, events, raw: bytes | None = None, content_type="application/json"):
    headers = {"X-API-Key": provisioned["agent_key"], "Content-Type": content_type}
    if raw is not None:
        return client.post("/api/v1/events/batch", headers=headers, content=raw)
    return client.post("/api/v1/events/batch", headers=headers, json={"events": events})


def test_malformed_json_and_content_type(client, provisioned):
    r = client.post("/api/v1/events/batch", headers={"X-API-Key": provisioned["agent_key"],
                                                     "Content-Type": "application/json"},
                    content=b"{not json")
    assert r.status_code == 422
    r = _batch(client, provisioned, None, raw=b"events=1", content_type="text/plain")
    assert r.status_code == 422
    r = client.post("/api/v1/auth/keys", headers={"X-API-Key": provisioned["admin_key"]},
                    content=b"[]", )
    assert r.status_code == 422


def test_unknown_kinds_and_oversized_inputs_rejected(client, provisioned):
    r = _batch(client, provisioned, [{"kind": "execution.explode", "payload": {}}])
    assert r.status_code == 422
    r = _batch(client, provisioned, [{"kind": "execution.started", "execution_external_id": "x" * 81,
                                      "payload": {"agent_ref": "a"}}])
    assert r.status_code == 422
    too_many = [{"kind": "execution.started", "execution_external_id": f"e{i}",
                 "payload": {"agent_ref": "a"}} for i in range(1001)]
    assert _batch(client, provisioned, too_many).status_code == 422
    # null byte / control characters in ids do not crash the server
    r = _batch(client, provisioned, [{"kind": "execution.started", "execution_external_id": "bad\x00id",
                                      "payload": {"agent_ref": "a"}}])
    assert r.status_code in (200, 422)


def test_id_parameters_do_not_allow_traversal_or_injection(client, provisioned):
    admin = {"X-API-Key": provisioned["admin_key"]}
    for path in (
        "/api/v1/executions/..%2F..%2Fetc%2Fpasswd",
        "/api/v1/executions/not-a-uuid",
        "/api/v1/components/not-a-uuid",
        "/api/v1/certificates/ATC-'; DROP TABLE certificates;--",
        "/api/v1/investigations/not-a-uuid",
        "/api/v1/iterations",
    ):
        r = client.get(path, headers=admin)
        assert r.status_code in (400, 404, 422), (path, r.status_code, r.text)
        assert r.headers["content-type"].startswith("application/json") or r.status_code == 404


def test_query_parameters_are_parameterised(client, provisioned):
    admin = {"X-API-Key": provisioned["admin_key"]}
    for path in (
        "/api/v1/executions?agent_ref=%27%20OR%20%271%27%3D%271",
        "/api/v1/detections?severity=critical%27%20OR%201%3D1--",
        "/api/v1/audit?limit=1%3B%20DROP%20TABLE%20api_keys",
        "/api/v1/executions?trust_state=NOPE",
        "/api/v1/executions?limit=999999&offset=-1",
    ):
        r = client.get(path, headers=admin)
        assert r.status_code in (200, 422), (path, r.status_code, r.text)
    # tables intact after injection attempts
    assert client.get("/api/v1/auth/keys", headers=admin).status_code == 200
    assert client.get("/api/v1/executions", headers=admin).status_code == 200


def test_script_markup_is_returned_as_json_never_html(client, provisioned):
    admin = {"X-API-Key": provisioned["admin_key"]}
    payload = "<script>alert(1)</script>"
    r = _batch(client, provisioned, [
        {"kind": "execution.started", "execution_external_id": "xss-run",
         "payload": {"agent_ref": payload}},
        {"kind": "step.ended", "execution_external_id": "xss-run",
         "payload": {"seq": 1, "kind": "tool", "target": payload}},
        {"kind": "output.produced", "execution_external_id": "xss-run",
         "payload": {"digest": "sha256:" + "0" * 64}},
        {"kind": "execution.finished", "execution_external_id": "xss-run",
         "payload": {"status": "completed"}},
    ])
    assert r.status_code == 200, r.text
    ex = client.get("/api/v1/executions/xss-run", headers=admin)
    assert ex.status_code == 200
    assert ex.headers["content-type"].startswith("application/json")
    assert ex.headers["x-content-type-options"] == "nosniff"
    assert ex.json()["agent_ref"] == payload  # stored as data, served as JSON


def test_auth_header_edge_cases(client, provisioned):
    assert client.get("/api/v1/org").status_code == 401
    assert client.get("/api/v1/org", headers={"X-API-Key": ""}).status_code == 401
    assert client.get("/api/v1/org", headers={"X-API-Key": "at_wrong"}).status_code == 401
    assert client.get("/api/v1/org", headers={"Authorization": "Bearer"}).status_code == 401
    assert client.get("/api/v1/org", headers={"Authorization": "Basic abc"}).status_code == 401
    assert client.get("/api/v1/org", headers={"Authorization": f"Bearer {provisioned['admin_key']}"}).status_code == 200


def test_unsupported_methods_and_missing_routes(client):
    assert client.put("/healthz").status_code == 405
    r = client.get("/api/v1/does-not-exist")
    assert r.status_code == 404
    assert "traceback" not in r.text.lower()


def test_agent_role_cannot_use_admin_surfaces(client, provisioned):
    agent = {"X-API-Key": provisioned["agent_key"]}
    checks = [
        ("get", "/api/v1/auth/keys", None),
        ("get", "/api/v1/audit", None),
        ("get", "/api/v1/reports/compliance", None),
        ("get", "/api/v1/approvals", None),
        ("post", "/api/v1/admin/plan", {"plan": "enterprise"}),
        ("post", "/api/v1/admin/retention/run", None),
        ("put", "/api/v1/org", {"name": "hijack"}),
        ("delete", "/api/v1/executions/anything", None),
    ]
    for method, path, body in checks:
        fn = getattr(client, method)
        r = fn(path, headers=agent, json=body) if body is not None else fn(path, headers=agent)
        assert r.status_code == 403, (method, path, r.status_code, r.text)
