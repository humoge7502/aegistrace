"""Compliance reports, AI-component inventory / ML-BOM, plan switching, usage export."""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def H(s: str) -> str:
    return "sha256:" + hashlib.sha256(s.encode()).hexdigest()


def seed(client, provisioned, ext="rep-run-1"):
    r = client.post("/api/v1/events/batch", headers={"X-API-Key": provisioned["agent_key"]}, json={"events": [
        {"kind": "execution.started", "execution_external_id": ext,
         "payload": {"agent_ref": "report-agent", "environment": "prod"}},
        {"kind": "step.ended", "execution_external_id": ext,
         "payload": {"seq": 1, "kind": "model", "target": "demo-model@1",
                     "digest": "sha256:" + "1" * 64}},
        {"kind": "step.ended", "execution_external_id": ext,
         "payload": {"seq": 2, "kind": "tool", "target": "tool:send_email",
                     "digest": "sha256:" + "3" * 64}},
        {"kind": "output.produced", "execution_external_id": ext, "payload": {"digest": H("out")}},
        {"kind": "execution.finished", "execution_external_id": ext, "payload": {"status": "completed"}},
    ]})
    assert r.status_code == 200, r.text


def test_compliance_report_requires_professional_plan_and_renders(client, provisioned):
    admin = {"X-API-Key": provisioned["admin_key"]}
    viewer = {"X-API-Key": provisioned["viewer_key"]}

    assert client.get("/api/v1/reports/compliance", headers=admin).status_code == 402
    # only admins can switch plans; unknown plans are rejected
    assert client.post("/api/v1/admin/plan", headers=viewer, json={"plan": "professional"}).status_code == 403
    assert client.post("/api/v1/admin/plan", headers=admin, json={"plan": "galaxy"}).status_code == 422

    r = client.post("/api/v1/admin/plan", headers=admin, json={"plan": "professional"})
    assert r.status_code == 200, r.text
    assert r.json()["plan"] == "professional"
    assert r.json()["features"]["compliance_reports"] is True

    seed(client, provisioned)
    r = client.get("/api/v1/reports/compliance?days=7", headers=admin)
    assert r.status_code == 200, r.text
    report = r.json()
    assert report["report_type"] == "aegistrace.compliance.v1"
    assert report["tenant"]["plan"] == "professional"
    assert report["period"]["days"] == 7
    assert report["executions"]["total"] == 1
    assert report["executions"]["by_trust_state"]["UNKNOWN"] == 1  # no baseline -> UNKNOWN
    assert report["chain_verification"]["raw_events"]["valid"] is True
    assert report["chain_verification"]["audit_log"]["valid"] is True
    assert report["certificates"]["total"] == 0
    assert "not a compliance certification" in report["disclaimer"]
    assert "aegistrace-verify" in report["capabilities"]["offline_verification"]

    md = client.get("/api/v1/reports/compliance?days=7&format=markdown", headers=admin)
    assert md.status_code == 200
    assert md.headers["content-type"].startswith("text/markdown")
    assert "# AegisTrace Compliance Report" in md.text
    assert "Raw-event hash chain valid: **True**" in md.text
    assert "not a compliance certification" in md.text

    assert client.get("/api/v1/reports/compliance?format=xml", headers=admin).status_code == 422


def test_inventory_and_cyclonedx_bom(client, provisioned):
    admin = {"X-API-Key": provisioned["admin_key"]}
    viewer = {"X-API-Key": provisioned["viewer_key"]}
    seed(client, provisioned)

    inv = client.get("/api/v1/inventory", headers=viewer)
    assert inv.status_code == 200
    body = inv.json()
    assert body["count"] >= 2
    model = next(c for c in body["components"] if c["name"] == "demo-model@1")
    assert model["kind"] == "model"
    assert model["digest_observed"] == "sha256:" + "1" * 64

    bom = client.get("/api/v1/inventory/cyclonedx", headers=admin)
    assert bom.status_code == 200
    doc = bom.json()
    assert doc["bomFormat"] == "CycloneDX" and doc["specVersion"] == "1.5"
    comp = next(c for c in doc["components"] if c["name"] == "demo-model@1")
    assert comp["type"] == "machine-learning-model"
    assert any(h["alg"] == "SHA-256" and h["content"] == "1" * 64 for h in comp.get("hashes", []))
    assert any(p["name"] == "aegistrace:trust_state" for p in comp["properties"])
    assert doc["metadata"]["properties"][0]["name"] == "aegistrace:tenant_id"

    # agent (ingest-only) cannot read reports
    assert client.get("/api/v1/inventory", headers={"X-API-Key": provisioned["agent_key"]}).status_code == 403


def test_usage_export_csv_and_plan_audit(client, provisioned):
    admin = {"X-API-Key": provisioned["admin_key"]}
    seed(client, provisioned)
    r = client.get("/api/v1/usage/export?days=7", headers=admin)
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/csv")
    assert "attachment" in r.headers["content-disposition"]
    lines = r.text.strip().splitlines()
    assert lines[0].startswith("day,events_ingested")
    assert "executions_started" in lines[0]

    assert client.post("/api/v1/admin/plan", headers=admin, json={"plan": "enterprise"}).status_code == 200
    audit = client.get("/api/v1/audit?limit=50", headers=admin).json()
    plans = [a for a in audit if a["action"] == "org.plan"]
    assert plans and plans[0]["detail"]["to"] == "enterprise"


def test_projects_overview_groups_by_project_and_environment(client, provisioned):
    admin = {"X-API-Key": provisioned["admin_key"]}
    seed(client, provisioned)  # report-agent without project/environment
    for ext, project, env, agent in (("p1", "checkout", "prod", "a1"), ("p2", "checkout", "prod", "a1"),
                                     ("p3", "search", "staging", "a2")):
        r = client.post("/api/v1/events/batch", headers={"X-API-Key": provisioned["agent_key"]}, json={"events": [
            {"kind": "execution.started", "execution_external_id": ext,
             "payload": {"agent_ref": agent, "project": project, "environment": env}},
            {"kind": "execution.finished", "execution_external_id": ext, "payload": {"status": "completed"}},
        ]})
        assert r.status_code == 200, r.text

    r = client.get("/api/v1/projects", headers=admin)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["count"] == 3
    by_key = {(p["project"], p["environment"]): p for p in body["projects"]}
    checkout = by_key[("checkout", "prod")]
    assert checkout["executions"] == 2
    assert sum(checkout["by_trust_state"].values()) == 2
    assert checkout["last_seen"]
    assert by_key[("search", "staging")]["executions"] == 1
    assert by_key[(None, "prod")]["executions"] == 1
    # oldest/most-used first, read role required
    assert client.get("/api/v1/projects", headers={"X-API-Key": provisioned["viewer_key"]}).status_code == 200
    assert client.get("/api/v1/projects", headers={"X-API-Key": provisioned["agent_key"]}).status_code == 403
