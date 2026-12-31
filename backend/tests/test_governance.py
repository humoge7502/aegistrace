"""Two-person approval workflow tests (enterprise governance)."""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def H(s: str) -> str:
    return "sha256:" + hashlib.sha256(s.encode()).hexdigest()


def emit(client, key, events):
    r = client.post("/api/v1/events/batch", headers={"X-API-Key": key}, json={"events": events})
    assert r.status_code == 200, r.text
    return r.json()


def seed_execution(client, provisioned, ext: str):
    emit(client, provisioned["agent_key"], [
        {"kind": "execution.started", "execution_external_id": ext,
         "payload": {"agent_ref": "gov-agent"}},
        {"kind": "step.ended", "execution_external_id": ext,
         "payload": {"seq": 1, "kind": "tool", "target": "tool:send_email"}},
        {"kind": "output.produced", "execution_external_id": ext,
         "payload": {"digest": H("out-" + ext)}},
        {"kind": "execution.finished", "execution_external_id": ext,
         "payload": {"status": "completed"}},
    ])


def new_admin(client, provisioned, name="admin2"):
    r = client.post("/api/v1/auth/keys", headers={"X-API-Key": provisioned["admin_key"]},
                    json={"name": name, "role": "admin"})
    assert r.status_code == 200, r.text
    return r.json()["key"]


def enable_approvals(client, provisioned, enabled=True):
    r = client.put("/api/v1/org", headers={"X-API-Key": provisioned["admin_key"]},
                   json={"require_approvals": enabled})
    assert r.status_code == 200, r.text
    assert r.json()["effective"]["require_approvals"] is enabled


def audit_actions(client, provisioned):
    r = client.get("/api/v1/audit?limit=200", headers={"X-API-Key": provisioned["admin_key"]})
    assert r.status_code == 200, r.text
    return [row["action"] for row in r.json()]


def test_erase_requires_second_admin_approval(client, provisioned):
    seed_execution(client, provisioned, "gov-run-1")
    enable_approvals(client, provisioned)
    admin = {"X-API-Key": provisioned["admin_key"]}

    r = client.delete("/api/v1/executions/gov-run-1?reason=gdpr-erasure", headers=admin)
    assert r.status_code == 202, r.text
    detail = r.json()["detail"]
    assert detail["approval_required"] is True
    assert detail["kind"] == "execution.erase"
    aid = detail["approval_id"]

    # pending queue lists it
    pending = client.get("/api/v1/approvals?status=pending", headers=admin).json()
    assert any(a["id"] == aid for a in pending)
    action = next(a for a in pending if a["id"] == aid)
    assert action["payload"] == {"execution_external_id": "gov-run-1"}
    assert action["requested_by"] == "admin"

    # the requester's own key cannot approve
    r = client.post(f"/api/v1/approvals/{aid}/decide", headers=admin, json={"approve": True})
    assert r.status_code == 422
    assert "own approval" in r.json()["detail"]

    # the execution still exists (nothing was deleted by the blocked call)
    assert client.get("/api/v1/executions/gov-run-1", headers=admin).status_code == 200

    # a different admin key approves
    admin2 = {"X-API-Key": new_admin(client, provisioned)}
    r = client.post(f"/api/v1/approvals/{aid}/decide", headers=admin2,
                    json={"approve": True, "note": "verified request"})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "approved"
    assert r.json()["decided_by"] == "admin2"

    # repeating the call with the approval executes it
    r = client.delete(f"/api/v1/executions/gov-run-1?approval_id={aid}", headers=admin)
    assert r.status_code == 200, r.text
    assert client.get(f"/api/v1/approvals/{aid}", headers=admin).json()["status"] == "consumed"
    assert client.get("/api/v1/executions/gov-run-1", headers=admin).status_code == 404

    actions = audit_actions(client, provisioned)
    for expected in ("approval.request", "approval.decide", "approval.consume", "execution.erased"):
        assert expected in actions, actions


def test_approval_binds_to_exact_payload_and_is_single_use(client, provisioned):
    seed_execution(client, provisioned, "gov-a")
    seed_execution(client, provisioned, "gov-b")
    enable_approvals(client, provisioned)
    admin = {"X-API-Key": provisioned["admin_key"]}
    admin2 = {"X-API-Key": new_admin(client, provisioned)}

    r = client.delete("/api/v1/executions/gov-a", headers=admin)
    aid = r.json()["detail"]["approval_id"]
    assert client.post(f"/api/v1/approvals/{aid}/decide", headers=admin2,
                       json={"approve": True}).status_code == 200

    # same kind, different execution -> payload hash mismatch
    r = client.delete(f"/api/v1/executions/gov-b?approval_id={aid}", headers=admin)
    assert r.status_code == 422 and "payload does not match" in r.json()["detail"]
    # same approval id, different kind -> kind mismatch
    r = client.post(f"/api/v1/admin/retention/run?dry_run=false&approval_id={aid}", headers=admin)
    assert r.status_code == 422 and "kind mismatch" in r.json()["detail"]
    # original payload succeeds once
    assert client.delete(f"/api/v1/executions/gov-a?approval_id={aid}", headers=admin).status_code == 200

    # retention enforcement also goes through approvals, and an approval is single-use
    r = client.post("/api/v1/admin/retention/run?dry_run=false", headers=admin)
    assert r.status_code == 202, r.text
    aid2 = r.json()["detail"]["approval_id"]
    assert client.post(f"/api/v1/approvals/{aid2}/decide", headers=admin2,
                       json={"approve": True}).status_code == 200
    ok = client.post(f"/api/v1/admin/retention/run?dry_run=false&approval_id={aid2}", headers=admin)
    assert ok.status_code == 200, ok.text
    again = client.post(f"/api/v1/admin/retention/run?dry_run=false&approval_id={aid2}", headers=admin)
    assert again.status_code == 422 and "consumed" in again.json()["detail"]
    # dry-run stays approval-free
    assert client.post("/api/v1/admin/retention/run?dry_run=true", headers=admin).status_code == 200


def test_rejected_approval_blocks_action(client, provisioned):
    seed_execution(client, provisioned, "gov-reject")
    enable_approvals(client, provisioned)
    admin = {"X-API-Key": provisioned["admin_key"]}
    admin2 = {"X-API-Key": new_admin(client, provisioned)}
    r = client.delete("/api/v1/executions/gov-reject", headers=admin)
    aid = r.json()["detail"]["approval_id"]
    r = client.post(f"/api/v1/approvals/{aid}/decide", headers=admin2,
                    json={"approve": False, "note": "not justified"})
    assert r.status_code == 200 and r.json()["status"] == "rejected"
    r = client.delete(f"/api/v1/executions/gov-reject?approval_id={aid}", headers=admin)
    assert r.status_code == 422
    assert "not approved" in r.json()["detail"]
    # already-decided requests cannot be flipped
    r = client.post(f"/api/v1/approvals/{aid}/decide", headers=admin2, json={"approve": True})
    assert r.status_code == 422


def test_approval_kind_validation_and_toggle(client, provisioned):
    admin = {"X-API-Key": provisioned["admin_key"]}
    r = client.post("/api/v1/approvals", headers=admin,
                    json={"kind": "database.drop", "payload": {}})
    assert r.status_code == 422

    # disabled by default -> direct erase works
    seed_execution(client, provisioned, "gov-direct")
    assert client.delete("/api/v1/executions/gov-direct", headers=admin).status_code == 200

    # enabling then disabling restores direct behaviour
    enable_approvals(client, provisioned, True)
    seed_execution(client, provisioned, "gov-toggle")
    assert client.delete("/api/v1/executions/gov-toggle", headers=admin).status_code == 202
    enable_approvals(client, provisioned, False)
    assert client.delete("/api/v1/executions/gov-toggle", headers=admin).status_code == 200

    # cross-tenant: approvals are tenant-scoped
    r = client.post("/api/v1/approvals", headers=admin,
                    json={"kind": "policy.update", "payload": {"x": 1}})
    aid = r.json()["id"]
    # viewer cannot list or decide
    assert client.get("/api/v1/approvals", headers={"X-API-Key": provisioned["viewer_key"]}).status_code == 403
    assert client.post(f"/api/v1/approvals/{aid}/decide",
                       headers={"X-API-Key": provisioned["viewer_key"]},
                       json={"approve": True}).status_code == 403
