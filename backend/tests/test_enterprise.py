"""Enterprise administration tests: API-key lifecycle, org settings, entitlements,
policy revisions/validation, usage metering, cross-tenant isolation of new endpoints."""

from __future__ import annotations

import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

H = lambda s: "sha256:" + __import__("hashlib").sha256(s.encode()).hexdigest()


def _new_tenant(client, role="admin", name=None):
    from backend.app.core.security import generate_api_key, hash_api_key, key_prefix
    from backend.app.domain import models
    key = generate_api_key()
    with client.app.state.session_factory() as db:
        t = models.Tenant(name=name or f"t-{uuid.uuid4().hex[:8]}")
        db.add(t)
        db.flush()
        db.add(models.ApiKey(tenant_id=t.id, name="admin", key_hash=hash_api_key(key),
                             prefix=key_prefix(key), role=models.Role(role)))
        db.add(models.Policy(tenant_id=t.id, name="default", rules={}, is_default=True))
        db.commit()
        return key, t.id


def _emit(client, key, events):
    return client.post("/api/v1/events/batch", headers={"X-API-Key": key}, json={"events": events})


def test_api_key_lifecycle_list_rotate_revoke(client, provisioned):
    admin = {"X-API-Key": provisioned["admin_key"]}
    keys = client.get("/api/v1/auth/keys", headers=admin).json()
    assert len(keys) == 3
    flat = str(keys)
    assert "key_hash" not in flat
    assert provisioned["admin_key"] not in flat
    agent_key_row = next(k for k in keys if k["role"] == "agent")
    viewer_key_row = next(k for k in keys if k["role"] == "viewer")
    admin_row = next(k for k in keys if k["role"] == "admin")

    # create a key through the API (also covers the create endpoint + audit)
    r = client.post("/api/v1/auth/keys", headers=admin,
                    json={"name": "ci-viewer", "role": "viewer", "description": "ci"})
    assert r.status_code == 200, r.text
    assert r.json()["key"].startswith("at_")

    # rotate the agent key
    rot = client.post(f"/api/v1/auth/keys/{agent_key_row['id']}/rotate", headers=admin)
    assert rot.status_code == 200, rot.text
    new_agent_key = rot.json()["key"]
    assert rot.json()["rotated_from"] == agent_key_row["id"]
    # old key is revoked
    r = client.post("/api/v1/auth/verify", headers={"X-API-Key": provisioned["agent_key"]})
    assert r.status_code == 401
    r = client.post("/api/v1/auth/verify", headers={"X-API-Key": new_agent_key})
    assert r.status_code == 200 and r.json()["role"] == "agent"

    # revoke viewer key
    r = client.post(f"/api/v1/auth/keys/{viewer_key_row['id']}/revoke?reason=left",
                    headers=admin)
    assert r.status_code == 200 and r.json()["active"] is False
    assert client.get("/api/v1/executions", headers={"X-API-Key": provisioned["viewer_key"]}).status_code == 401

    # cannot revoke the last active admin key
    r = client.post(f"/api/v1/auth/keys/{admin_row['id']}/revoke", headers=admin)
    assert r.status_code == 422
    # viewer (now revoked) and agent cannot manage keys
    assert client.get("/api/v1/auth/keys", headers={"X-API-Key": new_agent_key}).status_code == 403
    audit = client.get("/api/v1/audit", headers=admin).json()
    assert {"auth.key.create", "auth.key.rotate", "auth.key.revoke"} <= {a["action"] for a in audit}


def test_api_key_expiry_enforced(client, provisioned):
    admin = {"X-API-Key": provisioned["admin_key"]}
    r = client.post("/api/v1/auth/keys", headers=admin,
                    json={"name": "short-lived", "role": "viewer", "expires_in_days": 5})
    assert r.status_code == 200, r.text
    key = r.json()["key"]
    assert r.json()["expires_at"]
    assert client.get("/api/v1/executions", headers={"X-API-Key": key}).status_code == 200
    # backdate expiry for the test
    from sqlalchemy import select
    from backend.app.domain import models
    with client.app.state.session_factory() as db:
        row = db.execute(select(models.ApiKey).where(models.ApiKey.name == "short-lived")).scalar_one()
        row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.commit()
    r = client.get("/api/v1/executions", headers={"X-API-Key": key})
    assert r.status_code == 401 and "expired" in r.json()["detail"].lower()


def test_org_settings_entitlements_and_rbac(client, provisioned):
    admin = {"X-API-Key": provisioned["admin_key"]}
    viewer = {"X-API-Key": provisioned["viewer_key"]}
    org = client.get("/api/v1/org", headers=viewer).json()
    assert org["plan"] == "community"
    assert org["limits"]["retention_days_max"] == 365
    assert org["features"]["detections"] is True and org["features"]["sso"] is False

    r = client.put("/api/v1/org", headers=admin,
                   json={"retention_days": 30, "allow_content": True})
    assert r.status_code == 200, r.text
    assert r.json()["effective"]["retention_days"] == 30
    assert r.json()["effective"]["allow_content"] is True
    assert r.json()["settings"]["retention_days"] == 30

    # exceeds community entitlement -> 402
    r = client.put("/api/v1/org", headers=admin, json={"retention_days": 3000})
    assert r.status_code == 402
    # viewer cannot change org settings
    assert client.put("/api/v1/org", headers=viewer, json={"retention_days": 10}).status_code == 403
    assert client.get("/api/v1/entitlements", headers=viewer).json()["plan"] == "community"
    audit = client.get("/api/v1/audit", headers=admin).json()
    assert any(a["action"] == "org.update" for a in audit)


def test_policy_revision_history_and_validation(client, provisioned):
    admin = {"X-API-Key": provisioned["admin_key"]}
    viewer = {"X-API-Key": provisioned["viewer_key"]}
    pid = client.get("/api/v1/policies", headers=admin).json()[0]["id"]
    r = client.put(f"/api/v1/policies/{pid}", headers=admin,
                   json={"critical": "UNTRUSTED", "high": "UNTRUSTED"})
    assert r.status_code == 200, r.text
    assert r.json()["revision"] == 1
    r = client.put(f"/api/v1/policies/{pid}", headers=admin,
                   json={"critical": "UNTRUSTED", "enforce_detections": True,
                         "detection_min_confidence": 0.7})
    assert r.status_code == 200 and r.json()["revision"] == 2
    revs = client.get(f"/api/v1/policies/{pid}/revisions", headers=viewer).json()
    assert [x["revision"] for x in revs] == [2, 1]
    assert revs[0]["actor"] == "admin"

    for bad in ({"detection_min_confidence": 5}, {"enforce_detections": "yes"},
                {"unknown_rule": True}):
        assert client.put(f"/api/v1/policies/{pid}", headers=admin, json=bad).status_code == 422
    assert client.put(f"/api/v1/policies/{pid}", headers=viewer,
                      json={"critical": "UNTRUSTED"}).status_code == 403

    # simulate with enforcement
    r = client.post(f"/api/v1/policies/{pid}/test", headers=viewer, json={
        "deviations": [], "detections": [{"severity": "critical", "confidence": 0.9}],
        "has_baseline": True, "has_steps": True})
    assert r.status_code == 200
    assert r.json()["resulting_state"] == "UNTRUSTED"
    assert r.json()["enforced_detections"] == 1
    r = client.post(f"/api/v1/policies/{pid}/test", headers=viewer, json={
        "deviations": [], "detections": [{"severity": "critical", "confidence": 0.2}],
        "has_baseline": True, "has_steps": True})
    assert r.json()["resulting_state"] == "TRUSTED" and r.json()["enforced_detections"] == 0


def test_usage_metering(client, provisioned):
    admin = {"X-API-Key": provisioned["admin_key"]}
    _emit(client, provisioned["agent_key"], [
        {"kind": "execution.started", "execution_external_id": "use-1",
         "payload": {"agent_ref": "usage-agent"}},
        {"kind": "step.ended", "execution_external_id": "use-1",
         "payload": {"seq": 1, "kind": "model", "target": "m1"}},
        {"kind": "output.produced", "execution_external_id": "use-1",
         "payload": {"digest": H("o")}},
        {"kind": "execution.finished", "execution_external_id": "use-1",
         "payload": {"status": "completed"}},
    ])
    usage = client.get("/api/v1/usage?days=7", headers=admin).json()
    assert usage["totals"]["events_ingested"] >= 4
    assert usage["totals"]["executions_started"] >= 1
    assert usage["totals"]["outputs_produced"] >= 1
    assert usage["plan"] == "community"
    assert usage["daily"]


def test_new_endpoints_cross_tenant_isolated(client, provisioned):
    admin = {"X-API-Key": provisioned["admin_key"]}
    r = _emit(client, provisioned["agent_key"], [
        {"kind": "execution.started", "execution_external_id": "iso-1",
         "payload": {"agent_ref": "iso-agent"}},
        {"kind": "step.ended", "execution_external_id": "iso-1",
         "payload": {"seq": 1, "kind": "tool", "target": "tool:delete_record"}},
        {"kind": "output.produced", "execution_external_id": "iso-1", "payload": {"digest": H("o")}},
        {"kind": "execution.finished", "execution_external_id": "iso-1",
         "payload": {"status": "completed"}},
    ])
    assert r.status_code == 200
    exec_id = r.json()["results"][-1]["execution_id"]
    det = client.get("/api/v1/detections", headers=admin).json()[0]
    comp = client.get("/api/v1/components", headers=admin).json()[0]

    other_key, _ = _new_tenant(client)
    other = {"X-API-Key": other_key}
    assert client.get(f"/api/v1/detections/{det['id']}", headers=other).status_code == 404
    assert client.post(f"/api/v1/detections/{det['id']}/feedback", headers=other,
                       json={"status": "resolved"}).status_code == 404
    assert client.get(f"/api/v1/executions/{exec_id}/evidence", headers=other).status_code == 404
    assert client.get(f"/api/v1/executions/{exec_id}/lineage", headers=other).status_code == 404
    assert client.get(f"/api/v1/impact/components/{comp['id']}", headers=other).status_code == 404
    assert client.delete(f"/api/v1/executions/{exec_id}", headers=other).status_code == 404
    assert client.get(f"/api/v1/detections", headers=other).json() == []
    assert client.get("/api/v1/usage", headers=other).json()["totals"]["events_ingested"] == 0
    assert client.get("/api/v1/org", headers=other).json()["id"] != provisioned["tenant_id"]
    # other tenant's key cannot see tenant A's certificates
    assert client.get("/api/v1/certificates", headers=other).json() == []
