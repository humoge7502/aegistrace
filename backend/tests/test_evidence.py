"""Cryptographic evidence tests: key registry lifecycle, hash chains, bundle
export + offline verification, erasure, retention."""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from aegistrace.verify import verify_bundle, verify_certificate_document  # noqa: E402

H = lambda s: "sha256:" + __import__("hashlib").sha256(s.encode()).hexdigest()


def emit(client, key, events):
    r = client.post("/api/v1/events/batch", headers={"X-API-Key": key}, json={"events": events})
    assert r.status_code == 200, r.text
    return r.json()


def run_normal(client, provisioned, demo_baseline, run_id="run-ok"):
    r = client.post("/api/v1/baselines", headers={"X-API-Key": provisioned["admin_key"]},
                    json=demo_baseline)
    assert r.status_code == 200, r.text
    return emit(client, provisioned["agent_key"], [
        {"kind": "execution.started", "execution_external_id": run_id,
         "payload": {"agent_ref": "support-agent", "agent_version": "1.0.0"}},
        {"kind": "prompt.pinned", "execution_external_id": run_id,
         "payload": {"role": "system", "hash": "sha256:" + "a" * 64}},
        {"kind": "step.ended", "execution_external_id": run_id,
         "payload": {"seq": 1, "kind": "model", "target": "demo-model@1",
                     "digest": "sha256:" + "1" * 64}},
        {"kind": "step.ended", "execution_external_id": run_id,
         "payload": {"seq": 2, "kind": "retrieval", "target": "kb://policies",
                     "meta": {"documents": [{"id": "doc-1", "hash": "sha256:" + "d" * 64}]}}},
        {"kind": "step.ended", "execution_external_id": run_id,
         "payload": {"seq": 3, "kind": "mcp", "target": "mcp://crm-fixture",
                     "digest": "sha256:" + "2" * 64, "meta": {"tool": "lookup_customer"}}},
        {"kind": "step.ended", "execution_external_id": run_id,
         "payload": {"seq": 4, "kind": "tool", "target": "tool:send_email",
                     "digest": "sha256:" + "3" * 64}},
        {"kind": "output.produced", "execution_external_id": run_id,
         "payload": {"digest": H(f"out-{run_id}")}},
        {"kind": "execution.finished", "execution_external_id": run_id,
         "payload": {"status": "completed"}},
    ])["results"][-1]


def test_public_keys_free_and_private_keys_protected(client, provisioned):
    r = client.get("/api/v1/keys/public")
    assert r.status_code == 200
    keys = r.json()["keys"]
    assert keys and keys[0]["public_key_pem"].startswith("-----BEGIN PUBLIC KEY")
    assert keys[0]["status"] in ("active", "retired")
    assert "private" not in json.dumps(keys).lower()
    assert client.get("/api/v1/keys").status_code == 401
    assert client.get("/api/v1/keys", headers={"X-API-Key": provisioned["viewer_key"]}).status_code == 200


def test_key_rotation_and_revocation_lifecycle(client, provisioned, demo_baseline):
    r1 = run_normal(client, provisioned, demo_baseline, "run-k1")
    assert r1["trust_state"] == "TRUSTED" and r1["certificate"]
    certs = client.get("/api/v1/certificates", headers={"X-API-Key": provisioned["admin_key"]}).json()
    cert1 = next(c for c in certs if c["serial"] == r1["certificate"])
    old_key = cert1["key_id"]
    assert cert1["status"] == "ACTIVE"

    # viewer cannot rotate
    assert client.post("/api/v1/keys/rotate",
                       headers={"X-API-Key": provisioned["viewer_key"]}).status_code == 403
    rot = client.post("/api/v1/keys/rotate", headers={"X-API-Key": provisioned["admin_key"]})
    assert rot.status_code == 200, rot.text
    new_key = rot.json()["key_id"]
    assert new_key != old_key and rot.json()["status"] == "active"

    r2 = run_normal(client, provisioned, demo_baseline, "run-k2")
    certs = client.get("/api/v1/certificates", headers={"X-API-Key": provisioned["admin_key"]}).json()
    cert2 = next(c for c in certs if c["serial"] == r2["certificate"])
    assert cert2["key_id"] == new_key

    v1 = client.post(f"/api/v1/certificates/{cert1['serial']}/verify",
                     headers={"X-API-Key": provisioned["admin_key"]}).json()
    v2 = client.post(f"/api/v1/certificates/{cert2['serial']}/verify",
                     headers={"X-API-Key": provisioned["admin_key"]}).json()
    assert v1["valid"] is True, v1   # retired key still verifies old certificates
    assert v2["valid"] is True, v2

    # active key cannot be revoked directly
    r = client.post(f"/api/v1/keys/{new_key}/revoke", headers={"X-API-Key": provisioned["admin_key"]},
                    json={"reason": "nope"})
    assert r.status_code == 422
    # revoking the retired old key invalidates what it signed
    r = client.post(f"/api/v1/keys/{old_key}/revoke", headers={"X-API-Key": provisioned["admin_key"]},
                    json={"reason": "key compromised"})
    assert r.status_code == 200 and r.json()["status"] == "revoked"
    v1 = client.post(f"/api/v1/certificates/{cert1['serial']}/verify",
                     headers={"X-API-Key": provisioned["admin_key"]}).json()
    assert v1["valid"] is False and "REVOKED" in v1["reason"]
    v2 = client.post(f"/api/v1/certificates/{cert2['serial']}/verify",
                     headers={"X-API-Key": provisioned["admin_key"]}).json()
    assert v2["valid"] is True
    audit = client.get("/api/v1/audit", headers={"X-API-Key": provisioned["admin_key"]}).json()
    actions = {a["action"] for a in audit}
    assert {"signing_key.rotate", "signing_key.revoke"} <= actions


def test_event_and_audit_chain_tamper_detection(client, provisioned, demo_baseline):
    run_normal(client, provisioned, demo_baseline, "run-chain")
    r = client.get("/api/v1/evidence/chain/verify", headers={"X-API-Key": provisioned["admin_key"]})
    assert r.status_code == 200
    body = r.json()
    assert body["valid"] is True, body
    assert body["raw_events"]["valid"] and body["audit_log"]["valid"]
    assert body["raw_events"]["checked"] >= 8

    # tamper a raw event directly in the database
    factory = client.app.state.session_factory
    with factory() as db:
        from sqlalchemy import select
        from backend.app.domain import models
        raw = db.execute(select(models.RawEvent).order_by(models.RawEvent.chain_seq.asc())).scalars().first()
        raw.payload = {"tampered": True}
        db.commit()
    body = client.get("/api/v1/evidence/chain/verify",
                      headers={"X-API-Key": provisioned["admin_key"]}).json()
    assert body["valid"] is False
    assert any("entry_hash" in e["error"] for e in body["raw_events"]["errors"])

    # audit tamper is detected by the audit chain endpoint (admin only)
    assert client.get("/api/v1/audit/verify",
                      headers={"X-API-Key": provisioned["viewer_key"]}).status_code == 403
    with factory() as db:
        from sqlalchemy import select
        from backend.app.domain import models
        row = db.execute(select(models.AuditLog).order_by(models.AuditLog.created_at.asc())).scalars().first()
        row.detail = {"tampered": True}
        db.commit()
    audit = client.get("/api/v1/audit/verify", headers={"X-API-Key": provisioned["admin_key"]}).json()
    assert audit["valid"] is False


def test_evidence_bundle_offline_verification(client, provisioned, demo_baseline, tmp_path):
    res = run_normal(client, provisioned, demo_baseline, "run-bundle")
    r = client.get(f"/api/v1/executions/{res['execution_id']}/evidence",
                   headers={"X-API-Key": provisioned["viewer_key"]})
    assert r.status_code == 200, r.text
    bundle = r.json()
    assert bundle["bundle_version"] == "1"
    assert bundle["attestation"]["predicate_type"] == "https://aegistrace.dev/attestations/evidence-bundle/v1"
    assert bundle["signer"]["public_key_pem"].startswith("-----BEGIN PUBLIC KEY")
    assert len(bundle["events"]) >= 8
    assert bundle["certificate"]["serial"] == res["certificate"]

    ok = verify_bundle(bundle)
    assert ok["valid"] is True, ok
    ok2 = verify_bundle(bundle, public_pem=bundle["signer"]["public_key_pem"])
    assert ok2["valid"] is True, ok2

    cert_ok = verify_certificate_document(
        bundle["certificate"], public_pem=bundle["signer"]["public_key_pem"],
        execution_fingerprint=bundle["execution"]["fingerprint"])
    assert cert_ok["valid"] is True, cert_ok

    # tampering with any core field breaks bundle hash + attestation subject
    tampered = json.loads(json.dumps(bundle))
    tampered["execution"]["trust_state"] = "TRUSTED-FORGED"
    bad = verify_bundle(tampered)
    assert bad["valid"] is False
    assert bad["checks"]["bundle_sha256_matches"] is False

    # tampering with an event payload breaks the event hash recomputation
    tampered2 = json.loads(json.dumps(bundle))
    tampered2["events"][0]["payload"] = {"forged": True}
    bad2 = verify_bundle(tampered2)
    assert bad2["valid"] is False
    assert bad2["checks"]["event_hashes_valid"] is False

    # CLI offline verification
    bpath = tmp_path / "bundle.json"
    bpath.write_text(json.dumps(bundle), encoding="utf-8")
    proc = subprocess.run([sys.executable, "-m", "aegistrace.verify", "bundle", str(bpath)],
                          capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert json.loads(proc.stdout)["valid"] is True
    # tampered file fails with exit code 1
    tpath = tmp_path / "bundle-bad.json"
    tpath.write_text(json.dumps(tampered), encoding="utf-8")
    proc = subprocess.run([sys.executable, "-m", "aegistrace.verify", "bundle", str(tpath)],
                          capture_output=True, text=True, timeout=60)
    assert proc.returncode == 1
    # certificate CLI
    cpath = tmp_path / "cert.json"
    cpath.write_text(json.dumps(bundle["certificate"]), encoding="utf-8")
    ppath = tmp_path / "pub.pem"
    ppath.write_text(bundle["signer"]["public_key_pem"], encoding="utf-8")
    proc = subprocess.run([sys.executable, "-m", "aegistrace.verify", "certificate", str(cpath),
                           "--public-key", str(ppath),
                           "--fingerprint", bundle["execution"]["fingerprint"]],
                          capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_erasure_workflow_and_chain_integrity(client, provisioned, demo_baseline):
    res = run_normal(client, provisioned, demo_baseline, "run-erase")
    exec_id = res["execution_id"]
    assert client.delete(f"/api/v1/executions/{exec_id}",
                         headers={"X-API-Key": provisioned["viewer_key"]}).status_code == 403
    r = client.delete(f"/api/v1/executions/{exec_id}?reason=gdpr-request",
                      headers={"X-API-Key": provisioned["admin_key"]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["erased"] is True and body["counts"]["executions"] == 1
    assert body["counts"]["raw_events"] >= 1
    assert client.get(f"/api/v1/executions/{exec_id}",
                      headers={"X-API-Key": provisioned["admin_key"]}).status_code == 404
    chain = client.get("/api/v1/evidence/chain/verify",
                       headers={"X-API-Key": provisioned["admin_key"]}).json()
    assert chain["valid"] is True, chain  # gap is authorised by erasure log
    assert chain["raw_events"]["erasures_authorised"] >= 1
    audit = client.get("/api/v1/audit", headers={"X-API-Key": provisioned["admin_key"]}).json()
    assert any(a["action"] == "execution.erased" for a in audit)


def test_retention_prunes_prefix_and_keeps_chain_verifiable(client, provisioned):
    # three events for one execution
    emit(client, provisioned["agent_key"], [
        {"kind": "execution.started", "execution_external_id": "run-ret",
         "payload": {"agent_ref": "retention-agent"}},
        {"kind": "step.ended", "execution_external_id": "run-ret",
         "payload": {"seq": 1, "kind": "model", "target": "m1"}},
        {"kind": "execution.finished", "execution_external_id": "run-ret",
         "payload": {"status": "completed"}},
    ])
    r = client.put("/api/v1/org", headers={"X-API-Key": provisioned["admin_key"]},
                   json={"retention_days": 1})
    assert r.status_code == 200, r.text

    # backdate the first two raw events beyond the retention window
    factory = client.app.state.session_factory
    old = datetime.now(timezone.utc) - timedelta(days=10)
    with factory() as db:
        from sqlalchemy import select
        from backend.app.domain import models
        rows = db.execute(select(models.RawEvent).order_by(models.RawEvent.chain_seq.asc())).scalars().all()
        assert len(rows) >= 3
        for row in rows[:2]:
            row.received_at = old
        db.commit()

    dry = client.post("/api/v1/admin/retention/run?dry_run=true",
                      headers={"X-API-Key": provisioned["admin_key"]}).json()
    assert dry["dry_run"] is True
    assert dry["tenants"][0]["candidate_events"] >= 2
    assert dry["deleted_total"] == 0

    run = client.post("/api/v1/admin/retention/run", headers={"X-API-Key": provisioned["admin_key"]}).json()
    assert run["deleted_total"] >= 2
    assert run["tenants"][0]["floor_seq"] >= 2

    chain = client.get("/api/v1/evidence/chain/verify",
                       headers={"X-API-Key": provisioned["admin_key"]}).json()
    assert chain["valid"] is True, chain
    assert chain["raw_events"]["floor_seq"] >= 2
    with factory() as db:
        from sqlalchemy import select
        from backend.app.domain import models
        remaining = db.execute(select(models.RawEvent).where(
            models.RawEvent.tenant_id == __import__("uuid").UUID(provisioned["tenant_id"]))).scalars().all()
        assert all(r.chain_seq is None or r.chain_seq > run["tenants"][0]["floor_seq"] for r in remaining)
