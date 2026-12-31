"""Ingestion v2: idempotency, timestamp validation, error isolation, dependency
edges, environment baselines, async queue + backpressure."""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def emit(client, key, events, params=""):
    return client.post(f"/api/v1/events/batch{params}", headers={"X-API-Key": key},
                       json={"events": events})


def test_event_id_is_idempotent(client, provisioned):
    ev = {"kind": "execution.started", "execution_external_id": "run-idem",
          "event_id": "evt-1", "payload": {"agent_ref": "a"}}
    r1 = emit(client, provisioned["agent_key"], [ev])
    assert r1.status_code == 200, r1.text
    assert r1.json()["results"][0]["chain_seq"] == 1
    r2 = emit(client, provisioned["agent_key"], [ev])
    assert r2.status_code == 200
    assert r2.json()["results"][0]["deduplicated"] is True
    # only one execution exists
    rows = client.get("/api/v1/executions", headers={"X-API-Key": provisioned["admin_key"]}).json()
    assert sum(1 for r in rows if r["external_id"] == "run-idem") == 1


def test_invalid_and_future_timestamps_rejected(client, provisioned):
    r = emit(client, provisioned["agent_key"], [
        {"kind": "execution.started", "execution_external_id": "run-ts1",
         "ts": "not-a-timestamp", "payload": {"agent_ref": "a"}}])
    assert r.status_code == 422
    r = emit(client, provisioned["agent_key"], [
        {"kind": "execution.started", "execution_external_id": "run-ts2",
         "ts": "2999-01-01T00:00:00Z", "payload": {"agent_ref": "a"}}])
    assert r.status_code == 422
    assert "future" in r.json()["detail"]
    # past timestamps are accepted (offline-buffered events)
    r = emit(client, provisioned["agent_key"], [
        {"kind": "execution.started", "execution_external_id": "run-ts3",
         "ts": "2020-01-01T00:00:00Z", "payload": {"agent_ref": "a"}}])
    assert r.status_code == 200, r.text


def test_on_error_continue_gives_per_event_isolation(client, provisioned):
    r = emit(client, provisioned["agent_key"], [
        {"kind": "execution.started", "execution_external_id": "run-iso2",
         "payload": {"agent_ref": "a"}},
        {"kind": "step.ended", "execution_external_id": "ghost",
         "payload": {"seq": 1, "kind": "model", "target": "m"}},
        {"kind": "step.ended", "execution_external_id": "run-iso2",
         "payload": {"seq": 1, "kind": "model", "target": "m"}},
    ], params="?on_error=continue")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["accepted"] == 2
    assert body["rejected"] == 1
    assert body["errors"][0]["index"] == 1
    # valid events committed
    r2 = client.get("/api/v1/executions/run-iso2", headers={"X-API-Key": provisioned["admin_key"]})
    assert r2.status_code == 200
    assert len(r2.json()["steps"]) == 1


def test_dependency_edges_and_graph_traversal(client, provisioned):
    r = emit(client, provisioned["agent_key"], [
        {"kind": "component.dependency", "payload": {
            "source": {"kind": "tool", "name": "tool:send_email", "version": "1.0"},
            "target": {"kind": "mcp_server", "name": "mcp://crm-fixture",
                       "digest": "sha256:" + "2" * 64},
            "relation": "invokes",
        }},
    ])
    assert r.status_code == 200, r.text
    comps = {c["name"]: c for c in client.get("/api/v1/components",
                                              headers={"X-API-Key": provisioned["admin_key"]}).json()}
    tool = comps["tool:send_email"]
    mcp = comps["mcp://crm-fixture"]
    # backward from the tool: who does it depend on -> mcp server
    r = client.get(f"/api/v1/graph/traverse?node_kind=component&node_id={tool['id']}&direction=forward",
                   headers={"X-API-Key": provisioned["admin_key"]})
    assert r.status_code == 200
    nodes = {n["node_id"]: n for n in r.json()["nodes"]}
    assert mcp["id"] in nodes
    assert nodes[mcp["id"]]["confidence"] == 0.8  # declared dependency
    assert nodes[mcp["id"]]["basis"] == "declared_dependency"
    # forward from the mcp server (edge src=dependent -> dst=dependency): none
    r = client.get(f"/api/v1/graph/traverse?node_kind=component&node_id={mcp['id']}&direction=forward",
                   headers={"X-API-Key": provisioned["admin_key"]})
    assert r.status_code == 200
    assert len(r.json()["nodes"]) == 1


def test_environment_specific_baseline_selection(client, provisioned):
    base = {"agent_ref": "env-agent", "mode": "sequence",
            "environment": "prod",
            "steps": [{"seq": 1, "kind": "model", "target": "m-prod"}]}
    r = client.post("/api/v1/baselines", headers={"X-API-Key": provisioned["admin_key"]}, json=base)
    assert r.status_code == 200
    assert r.json()["environment"] == "prod"

    r = emit(client, provisioned["agent_key"], [
        {"kind": "execution.started", "execution_external_id": "run-prod",
         "payload": {"agent_ref": "env-agent", "environment": "prod"}}])
    assert r.json()["results"][0]["baseline_found"] is True

    r = emit(client, provisioned["agent_key"], [
        {"kind": "execution.started", "execution_external_id": "run-staging",
         "payload": {"agent_ref": "env-agent", "environment": "staging"}}])
    assert r.json()["results"][0]["baseline_found"] is False

    r = emit(client, provisioned["agent_key"], [
        {"kind": "execution.started", "execution_external_id": "run-noenv",
         "payload": {"agent_ref": "env-agent"}}])
    assert r.json()["results"][0]["baseline_found"] is False


def test_async_queue_ingestion_end_to_end(test_env, monkeypatch):
    monkeypatch.setenv("AEGISTRACE_INGEST_ASYNC", "true")
    monkeypatch.setenv("AEGISTRACE_INGEST_ASYNC_POLL_SECONDS", "0.05")
    from fastapi.testclient import TestClient

    from backend.app.core.config import get_settings
    from backend.app.core.security import generate_api_key, hash_api_key, key_prefix
    from backend.app.domain import models
    from backend.app.main import create_app
    get_settings.cache_clear()
    try:
        app = create_app()
        with TestClient(app) as client:
            key = generate_api_key()
            with app.state.session_factory() as db:
                t = models.Tenant(name="async-tenant")
                db.add(t)
                db.flush()
                db.add(models.ApiKey(tenant_id=t.id, name="agent", key_hash=hash_api_key(key),
                                     prefix=key_prefix(key), role=models.Role.AGENT))
                db.add(models.Policy(tenant_id=t.id, name="default", rules={}, is_default=True))
                db.commit()
            events = [
                {"kind": "execution.started", "execution_external_id": "run-async",
                 "payload": {"agent_ref": "async-agent"}},
                {"kind": "step.ended", "execution_external_id": "run-async",
                 "payload": {"seq": 1, "kind": "model", "target": "m1"}},
                {"kind": "execution.finished", "execution_external_id": "run-async",
                 "payload": {"status": "completed"}},
            ]
            r = client.post("/api/v1/events/batch", headers={"X-API-Key": key},
                            json={"events": events})
            assert r.status_code == 202, r.text
            job_id = r.json()["job_id"]
            status = None
            for _ in range(100):
                jr = client.get(f"/api/v1/ingest/jobs/{job_id}", headers={"X-API-Key": key})
                assert jr.status_code == 200, jr.text
                status = jr.json()["status"]
                if status in ("done", "failed"):
                    break
                time.sleep(0.1)
            assert status == "done", jr.json()
            # execution was processed by the worker
            with app.state.session_factory() as db:
                from backend.app.graph import service as graph
                ex = graph.get_execution_by_external(db, t.id, "run-async")
                assert ex is not None and ex.finished_at is not None
                assert len(ex.steps) == 1
    finally:
        get_settings.cache_clear()


def test_async_backpressure_returns_503(test_env, monkeypatch):
    monkeypatch.setenv("AEGISTRACE_INGEST_ASYNC", "true")
    monkeypatch.setenv("AEGISTRACE_INGEST_WORKER_ENABLED", "false")
    monkeypatch.setenv("AEGISTRACE_INGEST_QUEUE_MAX", "1")
    from fastapi.testclient import TestClient

    from backend.app.core.config import get_settings
    from backend.app.core.security import generate_api_key, hash_api_key, key_prefix
    from backend.app.domain import models
    from backend.app.main import create_app
    get_settings.cache_clear()
    try:
        app = create_app()
        with TestClient(app) as client:
            key = generate_api_key()
            with app.state.session_factory() as db:
                t = models.Tenant(name="bp-tenant")
                db.add(t)
                db.flush()
                db.add(models.ApiKey(tenant_id=t.id, name="agent", key_hash=hash_api_key(key),
                                     prefix=key_prefix(key), role=models.Role.AGENT))
                db.commit()
            body = {"events": [{"kind": "execution.started", "execution_external_id": "bp-1",
                                "payload": {"agent_ref": "a"}}]}
            r1 = client.post("/api/v1/events/batch", headers={"X-API-Key": key}, json=body)
            assert r1.status_code == 202, r1.text
            r2 = client.post("/api/v1/events/batch", headers={"X-API-Key": key}, json=body)
            assert r2.status_code == 503
            assert "queue" in r2.json()["detail"].lower()
            # sync override still works even in async mode (bypasses the queue)
            r3 = client.post("/api/v1/events/batch?sync=1", headers={"X-API-Key": key},
                             json={"events": [{"kind": "execution.started",
                                               "execution_external_id": "bp-sync",
                                               "payload": {"agent_ref": "a"}}]})
            assert r3.status_code == 200, r3.text
    finally:
        get_settings.cache_clear()
