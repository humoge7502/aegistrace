"""Platform hardening tests: DSSE envelopes for certificates + bundles, DB-backed
rate limiting, request/trace context headers and JSON logging."""

from __future__ import annotations

import base64
import copy
import hashlib
import json
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def H(s: str) -> str:
    return "sha256:" + hashlib.sha256(s.encode()).hexdigest()


def run_trusted(client, provisioned, ext="dsse-run-1"):
    admin = {"X-API-Key": provisioned["admin_key"]}
    r = client.post("/api/v1/baselines", headers=admin, json={
        "agent_ref": "dsse-agent", "mode": "sequence",
        "steps": [{"seq": 1, "kind": "model", "target": "m:1"}],
        "allowed": {"model": ["m:1"]},
        "component_digests": {"m:1": "sha256:" + "1" * 64},
        "prompt_hashes": {"system": "sha256:" + "a" * 64},
    })
    assert r.status_code == 200, r.text
    r = client.post("/api/v1/events/batch", headers={"X-API-Key": provisioned["agent_key"]}, json={"events": [
        {"kind": "execution.started", "execution_external_id": ext,
         "payload": {"agent_ref": "dsse-agent"}},
        {"kind": "prompt.pinned", "execution_external_id": ext,
         "payload": {"role": "system", "hash": "sha256:" + "a" * 64}},
        {"kind": "step.ended", "execution_external_id": ext,
         "payload": {"seq": 1, "kind": "model", "target": "m:1", "digest": "sha256:" + "1" * 64}},
        {"kind": "output.produced", "execution_external_id": ext, "payload": {"digest": H("out-" + ext)}},
        {"kind": "execution.finished", "execution_external_id": ext, "payload": {"status": "completed"}},
    ]})
    assert r.status_code == 200, r.text
    result = r.json()["results"][-1]
    assert result["trust_state"] == "TRUSTED", result
    passport = client.get(f"/api/v1/executions/{result['execution_id']}/passport", headers=admin)
    assert passport.status_code == 200, passport.text
    return result["execution_id"], passport.json()["certificate"]["serial"]


def test_certificate_and_bundle_dsse_envelopes_verify_offline(client, provisioned, tmp_path):
    from aegistrace.verify import (
        verify_bundle,
        verify_certificate_document,
        verify_dsse_envelope,
        main as verify_main,
    )

    admin = {"X-API-Key": provisioned["admin_key"]}
    ex_id, serial = run_trusted(client, provisioned)
    pub = client.app.state.public_key_pem

    cert = client.get(f"/api/v1/certificates/{serial}", headers=admin).json()
    env = cert["dsse_envelope"]
    assert env["payloadType"] == "application/vnd.in-toto+json"
    assert env["signatures"][0]["keyid"] == cert["key_id"]

    res = verify_dsse_envelope(env, pub)
    assert res["valid"] is True, res
    assert json.loads(res["payload"]) == cert["statement"]
    assert verify_dsse_envelope(dict(env, payload=base64.b64encode(b'{"x":1}').decode()), pub)["valid"] is False
    bad_sig = copy.deepcopy(env)
    bad_sig["signatures"][0]["sig"] = "AAAA"
    assert verify_dsse_envelope(bad_sig, pub)["valid"] is False

    doc = verify_certificate_document(cert, pub)
    assert doc["valid"] is True, doc
    assert doc["checks"]["dsse_signature_valid"] is True
    assert doc["checks"]["signature_valid"] is True

    verify_endpoint = client.post(f"/api/v1/certificates/{serial}/verify", headers=admin).json()
    assert verify_endpoint["valid"] is True
    assert verify_endpoint["dsse_envelope"]["payloadType"] == "application/vnd.in-toto+json"

    bundle = client.get(f"/api/v1/executions/{ex_id}/evidence", headers=admin).json()
    assert "dsse" in bundle["attestation"]
    bres = verify_bundle(bundle, pub)
    assert bres["valid"] is True, bres
    assert bres["checks"]["attestation_signature_valid"] is True
    assert bres["checks"]["attestation_dsse_signature_valid"] is True
    assert bres["checks"]["attestation_dsse_payload_matches_statement"] is True
    tampered_bundle = copy.deepcopy(bundle)
    tampered_bundle["attestation"]["dsse"]["signatures"][0]["sig"] = "AAAA"
    assert verify_bundle(tampered_bundle, pub)["valid"] is False

    # CLI: `aegistrace-verify dsse <envelope> --public-key <pem>`
    env_file = tmp_path / "envelope.json"
    pem_file = tmp_path / "pub.pem"
    env_file.write_text(json.dumps(env), encoding="utf-8")
    pem_file.write_text(pub.decode("ascii"), encoding="utf-8")
    assert verify_main(["dsse", str(env_file), "--public-key", str(pem_file)]) == 0
    env_file.write_text(json.dumps(bad_sig), encoding="utf-8")
    assert verify_main(["dsse", str(env_file), "--public-key", str(pem_file)]) == 1


def test_db_rate_limit_backend(client, provisioned):
    from sqlalchemy import select

    from backend.app.core.ratelimit import db_rate_limit_allow
    from backend.app.domain import models

    factory = client.app.state.session_factory
    # deterministic fixed-window semantics
    assert db_rate_limit_allow(factory, "unit-subject", 2, now=1000.0) is True   # count 1
    assert db_rate_limit_allow(factory, "unit-subject", 2, now=1001.0) is True   # count 2
    assert db_rate_limit_allow(factory, "unit-subject", 2, now=1002.0) is False  # count 3
    assert db_rate_limit_allow(factory, "unit-subject", 2, now=1090.0) is True   # next window

    from backend.app.core.security import hash_api_key

    app = client.app
    r = client.post("/api/v1/auth/keys", headers={"X-API-Key": provisioned["admin_key"]},
                    json={"name": "rl-key", "role": "viewer"})
    key = r.json()["key"]
    subject = hash_api_key(key)[:16]
    app.state.rate_limit_backend = "db"
    try:
        with factory() as db:
            before = db.execute(select(models.RateLimitCounter).where(
                models.RateLimitCounter.bucket.like(f"{subject}:%"))).scalars().all()
        assert before == []
        assert client.get("/api/v1/org", headers={"X-API-Key": key}).status_code == 200
        with factory() as db:
            after = db.execute(select(models.RateLimitCounter).where(
                models.RateLimitCounter.bucket.like(f"{subject}:%"))).scalars().all()
        assert len(after) == 1 and after[0].count >= 1  # the db backend counted this request
    finally:
        app.state.rate_limit_backend = "memory"
    # memory backend still serves the same key afterwards
    assert client.get("/api/v1/org", headers={"X-API-Key": key}).status_code == 200


def test_request_and_trace_context_headers(client):
    trace = "a" * 32
    r = client.get("/healthz", headers={"traceparent": f"00-{trace}-{'b' * 16}-01",
                                        "X-Request-ID": "req-123"})
    assert r.status_code == 200
    assert r.headers["X-Request-ID"] == "req-123"
    assert r.headers["traceparent"].startswith(f"00-{trace}-")
    assert len(r.headers["traceparent"].split("-")[2]) == 16

    r2 = client.get("/healthz")
    assert len(r2.headers["X-Request-ID"]) == 32
    assert r2.headers["traceparent"].split("-")[0] == "00"
    assert r2.headers["traceparent"].split("-")[1] != trace


def test_json_formatter_and_traceparent_parsing():
    from backend.app.core.logging import (
        JsonFormatter,
        format_traceparent,
        parse_traceparent,
        request_id_var,
    )

    assert parse_traceparent("garbage") is None
    assert parse_traceparent("00-" + "0" * 32 + "-" + "b" * 16 + "-01") is None
    assert parse_traceparent(f"00-{'c' * 32}-{'d' * 16}-01") == ("c" * 32, "d" * 16)
    assert format_traceparent("c" * 32, "d" * 16) == f"00-{'c' * 32}-{'d' * 16}-01"

    record = logging.LogRecord("aegistrace", logging.INFO, __file__, 1, "hello", None, None)
    record.extra_fields = {"path": "/x", "status": 200}
    token = request_id_var.set("rid-1")
    try:
        out = json.loads(JsonFormatter().format(record))
    finally:
        request_id_var.reset(token)
    assert out["msg"] == "hello" and out["level"] == "INFO"
    assert out["request_id"] == "rid-1"
    assert out["path"] == "/x" and out["status"] == 200
    assert "trace_id" in out and "span_id" in out
