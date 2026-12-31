"""Blast-radius / lineage / investigation workspace tests."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

H = lambda s: "sha256:" + __import__("hashlib").sha256(s.encode()).hexdigest()


def emit(client, key, events):
    r = client.post("/api/v1/events/batch", headers={"X-API-Key": key}, json={"events": events})
    assert r.status_code == 200, r.text
    return r.json()


def finish(client, key, run_id, steps, agent="impact-agent", started_payload=None):
    events = [{"kind": "execution.started", "execution_external_id": run_id,
               "payload": {"agent_ref": agent, **(started_payload or {})}}]
    for i, s in enumerate(steps, 1):
        events.append({"kind": "step.ended", "execution_external_id": run_id,
                       "payload": {"seq": i, **s}})
    events.append({"kind": "output.produced", "execution_external_id": run_id,
                   "payload": {"digest": H(f"out-{run_id}")}})
    events.append({"kind": "execution.finished", "execution_external_id": run_id,
                   "payload": {"status": "completed"}})
    return emit(client, key, events)["results"][-1]


def setup_impact(client, provisioned):
    """exec1 uses mcp + email tool; exec2 uses only email tool; email depends on mcp;
    mcp then compromised."""
    r1 = finish(client, provisioned["agent_key"], "imp-1", [
        {"kind": "model", "target": "m1", "digest": H("m1")},
        {"kind": "mcp", "target": "mcp://crm", "digest": H("crm")},
        {"kind": "tool", "target": "tool:send_email", "digest": H("email")},
    ], started_payload={"user_ref": "user-hash-123"})
    r2 = finish(client, provisioned["agent_key"], "imp-2", [
        {"kind": "model", "target": "m1", "digest": H("m1")},
        {"kind": "tool", "target": "tool:send_email", "digest": H("email")},
    ], started_payload={"user_ref": "user-hash-456"})
    dep = emit(client, provisioned["agent_key"], [{
        "kind": "component.dependency",
        "payload": {"source": {"kind": "tool", "name": "tool:send_email"},
                    "target": {"kind": "mcp_server", "name": "mcp://crm"},
                    "relation": "invokes"}}])
    assert dep["accepted"] == 1
    comps = {c["name"]: c for c in client.get("/api/v1/components",
                                              headers={"X-API-Key": provisioned["admin_key"]}).json()}
    mcp = comps["mcp://crm"]
    comp = client.post(f"/api/v1/components/{mcp['id']}/trust",
                       headers={"X-API-Key": provisioned["admin_key"]},
                       json={"state": "COMPROMISED", "reason": "suspected server tampering"})
    assert comp.status_code == 200, comp.text
    return r1, r2, mcp


def test_blast_radius_confirmed_and_possible(client, provisioned):
    r1, r2, mcp = setup_impact(client, provisioned)
    r = client.get(f"/api/v1/impact/components/{mcp['id']}",
                   headers={"X-API-Key": provisioned["viewer_key"]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["component"]["trust_state"] == "COMPROMISED"
    assert body["confirmed_executions"] >= 1
    assert body["possible_executions"] >= 1
    exposures = {e["external_id"]: e for e in body["executions"]}
    assert exposures["imp-1"]["exposure"] == "confirmed"
    assert exposures["imp-1"]["confidence"] == 1.0
    assert exposures["imp-2"]["exposure"] == "possible"
    assert 0 < exposures["imp-2"]["confidence"] < 1.0
    assert "tool:send_email" in exposures["imp-2"]["basis"]
    assert len(body["dependent_components"]) >= 1
    assert body["dependent_components"][0]["name"] == "tool:send_email"
    assert len(body["outputs"]) >= 2
    assert any(o["quarantined"] for o in body["outputs"])
    assert "user-hash-123" in body["affected_users"]
    assert body["exposure_window"]["first_exposure"]
    assert body["remediation"] and body["report"] and body["limitations"]
    # temporal filter excluding everything
    r = client.get(f"/api/v1/impact/components/{mcp['id']}?since=2999-01-01T00:00:00Z",
                   headers={"X-API-Key": provisioned["admin_key"]})
    assert r.status_code == 200
    assert r.json()["executions"] == []
    # viewer cannot mutate component trust
    assert client.post(f"/api/v1/components/{mcp['id']}/trust",
                       headers={"X-API-Key": provisioned["viewer_key"]},
                       json={"state": "COMPROMISED", "reason": "x"}).status_code == 403


def test_execution_lineage(client, provisioned):
    r1 = finish(client, provisioned["agent_key"], "lin-1", [
        {"kind": "model", "target": "m1", "digest": H("m1")},
        {"kind": "retrieval", "target": "kb://docs"},
    ])
    r = client.get(f"/api/v1/executions/{r1['execution_id']}/lineage",
                   headers={"X-API-Key": provisioned["viewer_key"]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["execution"]["external_id"] == "lin-1"
    assert len(body["components"]) == 2
    assert body["components"][0]["target"] == "m1"
    assert len(body["outputs"]) == 1


def test_graph_traverse_from_execution_and_output(client, provisioned):
    r1 = finish(client, provisioned["agent_key"], "trav-1", [
        {"kind": "model", "target": "m1", "digest": H("m1")},
    ])
    ex_id = r1["execution_id"]
    # forward from execution reaches its components and output
    r = client.get(f"/api/v1/graph/traverse?node_kind=execution&node_id={ex_id}&direction=forward",
                   headers={"X-API-Key": provisioned["admin_key"]})
    assert r.status_code == 200, r.text
    kinds = {n["kind"] for n in r.json()["nodes"]}
    assert {"component", "output"} <= kinds
    # backward from the execution has no parents (roots)
    r = client.get(f"/api/v1/graph/traverse?node_kind=execution&node_id={ex_id}&direction=backward",
                   headers={"X-API-Key": provisioned["admin_key"]})
    assert len(r.json()["nodes"]) == 1
    # invalid inputs
    assert client.get("/api/v1/graph/traverse?node_kind=banana&node_id=x",
                      headers={"X-API-Key": provisioned["admin_key"]}).status_code == 422
    assert client.get("/api/v1/graph/traverse?node_kind=component&node_id=not-a-uuid",
                      headers={"X-API-Key": provisioned["admin_key"]}).status_code == 400


def test_investigation_workspace_workflow(client, provisioned):
    r1, r2, mcp = setup_impact(client, provisioned)
    r = client.post("/api/v1/investigations", headers={"X-API-Key": provisioned["admin_key"]},
                    json={"title": "Suspected MCP compromise", "description": "triage",
                          "severity": "high", "root_component_id": mcp["id"]})
    assert r.status_code == 200, r.text
    inv = r.json()
    inv_id = inv["id"]
    assert inv["status"] == "open" and inv["root_component_id"] == mcp["id"]

    # viewer cannot create or add notes
    assert client.post("/api/v1/investigations", headers={"X-API-Key": provisioned["viewer_key"]},
                       json={"title": "x"}).status_code == 403
    assert client.post(f"/api/v1/investigations/{inv_id}/notes",
                       headers={"X-API-Key": provisioned["viewer_key"]},
                       json={"body": "x"}).status_code == 403

    r = client.post(f"/api/v1/investigations/{inv_id}/notes",
                    headers={"X-API-Key": provisioned["admin_key"]},
                    json={"body": "Confirmed digest mismatch on MCP server"})
    assert r.status_code == 200 and r.json()["author"] == "admin"

    r = client.get(f"/api/v1/investigations/{inv_id}/timeline",
                   headers={"X-API-Key": provisioned["admin_key"]})
    types = {e["type"] for e in r.json()["timeline"]}
    assert "note" in types and "exposure" in types

    r = client.post(f"/api/v1/investigations/{inv_id}/report",
                    headers={"X-API-Key": provisioned["admin_key"]})
    assert r.status_code == 200, r.text
    report = r.json()
    assert report["summary"]["confirmed_executions"] >= 1
    assert report["blast_radius"]["component"]["name"] == "mcp://crm"
    assert report["remediation"]
    assert report["timeline"]

    r = client.get(f"/api/v1/investigations/{inv_id}", headers={"X-API-Key": provisioned["admin_key"]})
    assert r.json()["report"]["summary"] == report["summary"]

    r = client.patch(f"/api/v1/investigations/{inv_id}", headers={"X-API-Key": provisioned["admin_key"]},
                     json={"status": "resolved"})
    assert r.status_code == 200 and r.json()["status"] == "resolved" and r.json()["resolved_at"]
    listed = client.get("/api/v1/investigations", headers={"X-API-Key": provisioned["viewer_key"]}).json()
    assert any(i["id"] == inv_id for i in listed)


def test_investigation_cross_tenant_isolated(client, provisioned):
    r = client.post("/api/v1/investigations", headers={"X-API-Key": provisioned["admin_key"]},
                    json={"title": "tenant A case"})
    inv_id = r.json()["id"]
    from backend.app.core.security import generate_api_key, hash_api_key, key_prefix
    from backend.app.domain import models
    other = generate_api_key()
    with client.app.state.session_factory() as db:
        t = models.Tenant(name="other-inv-tenant")
        db.add(t)
        db.flush()
        db.add(models.ApiKey(tenant_id=t.id, name="a", key_hash=hash_api_key(other),
                             prefix=key_prefix(other), role=models.Role.ADMIN))
        db.commit()
    assert client.get(f"/api/v1/investigations/{inv_id}",
                      headers={"X-API-Key": other}).status_code == 404
    assert client.post(f"/api/v1/investigations/{inv_id}/notes", headers={"X-API-Key": other},
                       json={"body": "x"}).status_code == 404
    assert client.get("/api/v1/investigations", headers={"X-API-Key": other}).json() == []
