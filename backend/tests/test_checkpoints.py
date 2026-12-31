"""Chain-head checkpoints (signed anchors), anchor capture/verify, compliance CLI."""

from __future__ import annotations

import base64
import copy
import hashlib
import json
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts import anchor_checkpoints, compliance_report  # noqa: E402


def _seed(client, provisioned, ext="cp-run-1"):
    r = client.post("/api/v1/events/batch", headers={"X-API-Key": provisioned["agent_key"]}, json={"events": [
        {"kind": "execution.started", "execution_external_id": ext,
         "payload": {"agent_ref": "checkpoint-agent"}},
        {"kind": "step.ended", "execution_external_id": ext,
         "payload": {"seq": 1, "kind": "tool", "target": "tool:send_email"}},
        {"kind": "output.produced", "execution_external_id": ext,
         "payload": {"digest": "sha256:" + "a" * 64}},
        {"kind": "execution.finished", "execution_external_id": ext,
         "payload": {"status": "completed"}},
    ]})
    assert r.status_code == 200, r.text


def test_chain_checkpoint_is_signed_and_matches_chain_heads(client, provisioned):
    from aegistrace.verify import verify_dsse_envelope
    from backend.app.core.crypto import canonical_json

    _seed(client, provisioned)
    viewer = {"X-API-Key": provisioned["viewer_key"]}
    r = client.get("/api/v1/evidence/chain/checkpoint", headers=viewer)
    assert r.status_code == 200, r.text
    body = r.json()
    stmt, env = body["statement"], body["dsse_envelope"]
    assert stmt["predicateType"] == "https://aegistrace.dev/attestations/chain-checkpoint/v1"
    pred = stmt["predicate"]
    assert pred["tenant_id"] == provisioned["tenant_id"]
    assert env["payloadType"] == "application/vnd.in-toto+json"

    pub = client.app.state.public_key_pem
    res = verify_dsse_envelope(env, pub)
    assert res["valid"] is True, res
    assert json.loads(res["payload"]) == stmt

    heads = {"tenant_id": pred["tenant_id"], "event_chain": pred["event_chain"],
             "audit_chain": pred["audit_chain"]}
    expected = hashlib.sha256(canonical_json(heads)).hexdigest()
    assert stmt["subject"][0]["digest"]["sha256"] == expected
    assert pred["state_digest"] == "sha256:" + expected

    # anchored heads equal the live chain verification output
    chain = client.get("/api/v1/evidence/chain/verify", headers=viewer).json()
    assert chain["raw_events"]["head_seq"] == pred["event_chain"]["seq"]
    assert chain["raw_events"]["head_hash"] == pred["event_chain"]["head"]
    assert chain["audit_log"]["head_seq"] == pred["audit_chain"]["seq"]
    assert pred["event_chain"]["seq"] >= 4

    # tampered payload no longer verifies
    tampered = copy.deepcopy(env)
    tampered["payload"] = base64.b64encode(b'{"tampered":true}').decode("ascii")
    assert verify_dsse_envelope(tampered, pub)["valid"] is False

    # agent (ingest-only) cannot read checkpoints
    assert client.get("/api/v1/evidence/chain/checkpoint",
                      headers={"X-API-Key": provisioned["agent_key"]}).status_code == 403


def test_anchor_capture_and_offline_verify_monotonic_sequence(client, provisioned, tmp_path):
    _seed(client, provisioned, "cp-a")
    pub_pem = client.app.state.public_key_pem.decode("ascii")
    pem_file = tmp_path / "pub.pem"
    pem_file.write_text(pub_pem, encoding="utf-8")

    def transport(request: httpx.Request) -> httpx.Response:
        r = client.get(request.url.path, headers={"X-API-Key": provisioned["admin_key"]})
        return httpx.Response(r.status_code, content=r.content, headers=dict(r.headers))

    anchors = tmp_path / "anchors.jsonl"
    first = anchor_checkpoints.capture("http://testserver", provisioned["admin_key"], anchors,
                                       transport=httpx.MockTransport(transport))
    _seed(client, provisioned, "cp-b")
    second = anchor_checkpoints.capture("http://testserver", provisioned["admin_key"], anchors,
                                        transport=httpx.MockTransport(transport))
    assert len(anchors.read_text(encoding="utf-8").strip().splitlines()) == 2
    assert second["statement"]["predicate"]["event_chain"]["seq"] > \
        first["statement"]["predicate"]["event_chain"]["seq"]

    ok = anchor_checkpoints.verify_file(anchors, pub_pem)
    assert ok["valid"] is True, ok
    assert ok["checkpoints"] == 2
    assert ok["tenant_id"] == provisioned["tenant_id"]
    assert ok["last_event_seq"] == second["statement"]["predicate"]["event_chain"]["seq"]

    # CLI verify returns 0
    assert anchor_checkpoints.main(["verify", "--file", str(anchors),
                                    "--public-key", str(pem_file)]) == 0

    # wrong tenant filter fails
    bad_tenant = anchor_checkpoints.verify_file(anchors, pub_pem, tenant_id="00000000-0000-0000-0000-000000000000")
    assert bad_tenant["valid"] is False and any("tenant" in e for e in bad_tenant["errors"])

    # out-of-order anchors (sequence going backwards) are rejected
    lines = anchors.read_text(encoding="utf-8").strip().splitlines()
    reversed_file = tmp_path / "reversed.jsonl"
    reversed_file.write_text("\n".join(reversed(lines)) + "\n", encoding="utf-8")
    rev = anchor_checkpoints.verify_file(reversed_file, pub_pem)
    assert rev["valid"] is False and any("backwards" in e for e in rev["errors"])

    # a tampered signature is rejected; a different public key fails all checkpoints
    bad = json.loads(lines[0])
    bad["envelope"]["signatures"][0]["sig"] = "AAAA"
    tampered_file = tmp_path / "tampered.jsonl"
    tampered_file.write_text(json.dumps(bad) + "\n", encoding="utf-8")
    tv = anchor_checkpoints.verify_file(tampered_file, pub_pem)
    assert tv["valid"] is False and tv["errors"]
    assert anchor_checkpoints.main(["verify", "--file", str(tampered_file),
                                    "--public-key", str(pem_file)]) == 1

    from backend.app.core.crypto import generate_private_key, public_key_pem
    other_pem = public_key_pem(generate_private_key()).decode("ascii")
    assert anchor_checkpoints.verify_file(anchors, other_pem)["valid"] is False


def test_compliance_report_cli_offline(client, provisioned, tmp_path):
    from backend.app.domain import models
    with client.app.state.session_factory() as db:
        tenant = db.get(models.Tenant, __import__("uuid").UUID(provisioned["tenant_id"]))
        tenant_name = tenant.name

    import os
    db_url = os.environ["AEGISTRACE_DATABASE_URL"]  # SQLite file in the default run, PG when overridden
    out_md = tmp_path / "reports" / "compliance.md"
    rc = compliance_report.main(["--tenant", tenant_name, "--days", "7", "--format", "markdown",
                                 "--database-url", db_url, "--out", str(out_md)])
    assert rc == 0
    text = out_md.read_text(encoding="utf-8")
    assert "# AegisTrace Compliance Report" in text and tenant_name in text
    assert "not a compliance certification" in text

    out_json = tmp_path / "compliance.json"
    rc = compliance_report.main(["--tenant", tenant_name, "--days", "7", "--format", "json",
                                 "--database-url", db_url, "--out", str(out_json)])
    assert rc == 0
    parsed = json.loads(out_json.read_text(encoding="utf-8"))
    assert parsed["report_type"] == "aegistrace.compliance.v1"
    assert parsed["tenant"]["name"] == tenant_name
    # offline CLI is not plan-gated (operator tool); the API enforces the entitlement
    assert parsed["tenant"]["plan"] == "community"

    assert compliance_report.main(["--tenant", "no-such-tenant", "--database-url", db_url]) == 2
