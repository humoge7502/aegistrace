"""Security-review regression tests: invariants that lacked explicit coverage.

Complements `test_security.py`, `test_identity.py`, `test_mfa.py`, `test_evidence.py`
and `test_governance.py` with targeted cross-tenant IDOR, role-boundary, fail-closed
crypto, chain-head tamper and rate-limit isolation checks.
"""

from __future__ import annotations

import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from backend.app.core import totp  # noqa: E402


def _new_tenant_admin(client, role="admin"):
    from backend.app.core.security import generate_api_key, hash_api_key, key_prefix
    from backend.app.domain import models

    key = generate_api_key()
    with client.app.state.session_factory() as db:
        tenant = models.Tenant(name=f"sec-{uuid.uuid4().hex[:8]}")
        db.add(tenant)
        db.flush()
        db.add(models.ApiKey(tenant_id=tenant.id, name="admin", key_hash=hash_api_key(key),
                             prefix=key_prefix(key), role=models.Role(role)))
        db.add(models.Policy(tenant_id=tenant.id, name="default", rules={}, is_default=True))
        db.commit()
        return key, tenant.id


def _create_user(client, provisioned, email, password, role="operator"):
    r = client.post("/api/v1/users", headers={"X-API-Key": provisioned["admin_key"]},
                    json={"email": email, "role": role, "password": password})
    assert r.status_code == 200, r.text
    return r.json()


def _login(client, email, password, **extra):
    return client.post("/api/v1/auth/login", json={"email": email, "password": password, **extra})


def test_cross_tenant_session_revocation_blocked(client, provisioned):
    password = "session-idor-strong-password"
    _create_user(client, provisioned, "victim-session@example.com", password)
    token = _login(client, "victim-session@example.com", password).json()["session_token"]
    victim_hdr = {"X-API-Key": token}
    assert client.get("/api/v1/auth/me", headers=victim_hdr).status_code == 200

    # find the victim session id from tenant A's own admin view
    sessions = client.get("/api/v1/auth/sessions",
                          headers={"X-API-Key": provisioned["admin_key"]}).json()
    victim_session = next(s for s in sessions if s["email"] == "victim-session@example.com")

    # tenant B admin cannot revoke tenant A's session by id (404, no existence leak)
    other_key, _ = _new_tenant_admin(client)
    other = {"X-API-Key": other_key}
    r = client.delete(f"/api/v1/auth/sessions/{victim_session['id']}", headers=other)
    assert r.status_code == 404, r.text
    # victim session remains live
    assert client.get("/api/v1/auth/me", headers=victim_hdr).status_code == 200


def test_cross_tenant_mfa_reset_blocked(client, provisioned):
    password = "mfa-idor-strong-password"
    victim = _create_user(client, provisioned, "victim-mfa@example.com", password)
    token = _login(client, "victim-mfa@example.com", password).json()["session_token"]
    hdr = {"X-API-Key": token}
    secret = client.post("/api/v1/auth/me/mfa/enroll", headers=hdr).json()["secret"]
    assert client.post("/api/v1/auth/me/mfa/activate", headers=hdr,
                       json={"code": totp.totp_code(secret)}).status_code == 200

    other_key, _ = _new_tenant_admin(client)
    r = client.post(f"/api/v1/users/{victim['id']}/mfa-reset", headers={"X-API-Key": other_key})
    assert r.status_code == 404, r.text

    # victim MFA still active and session still valid
    assert client.get("/api/v1/auth/me", headers=hdr).json()["mfa_enabled"] is True
    assert _login(client, "victim-mfa@example.com", password).json()["detail"] == "totp_required"


def test_cross_tenant_approval_access_and_decide_blocked(client, provisioned):
    admin = {"X-API-Key": provisioned["admin_key"]}
    r = client.put("/api/v1/org", headers=admin, json={"require_approvals": True})
    assert r.status_code == 200, r.text
    r = client.post("/api/v1/events/batch", headers={"X-API-Key": provisioned["agent_key"]},
                    json={"events": [
                        {"kind": "execution.started", "execution_external_id": "xten-erase",
                         "payload": {"agent_ref": "x"}},
                        {"kind": "execution.finished", "execution_external_id": "xten-erase",
                         "payload": {"status": "completed"}},
                    ]})
    assert r.status_code == 200, r.text
    r = client.delete("/api/v1/executions/xten-erase", headers=admin)
    assert r.status_code == 202, r.text
    aid = r.json()["detail"]["approval_id"]

    # tenant B admin cannot view or decide tenant A's approval
    other_key, _ = _new_tenant_admin(client)
    other = {"X-API-Key": other_key}
    assert client.get(f"/api/v1/approvals/{aid}", headers=other).status_code == 404
    assert client.post(f"/api/v1/approvals/{aid}/decide", headers=other,
                       json={"approve": True}).status_code == 404
    # approval stays pending and the execution remains
    assert client.get(f"/api/v1/approvals/{aid}", headers=admin).json()["status"] == "pending"
    assert client.get("/api/v1/executions/xten-erase", headers=admin).status_code == 200


def test_non_admin_roles_cannot_rotate_or_revoke_api_keys(client, provisioned):
    admin = {"X-API-Key": provisioned["admin_key"]}
    keys = client.get("/api/v1/auth/keys", headers=admin).json()
    agent_row = next(k for k in keys if k["role"] == "agent")
    viewer_row = next(k for k in keys if k["role"] == "viewer")

    for role_key in (provisioned["viewer_key"], provisioned["agent_key"]):
        hdr = {"X-API-Key": role_key}
        assert client.post(f"/api/v1/auth/keys/{agent_row['id']}/rotate",
                           headers=hdr).status_code == 403
        assert client.post(f"/api/v1/auth/keys/{viewer_row['id']}/revoke",
                           headers=hdr).status_code == 403
        # agent cannot create keys either
        assert client.post("/api/v1/auth/keys", headers=hdr,
                           json={"name": "nope", "role": "admin"}).status_code == 403

    # target keys still authenticate normally after the denied attempts
    assert client.post("/api/v1/auth/verify",
                       headers={"X-API-Key": provisioned["agent_key"]}).status_code == 200
    assert client.post("/api/v1/auth/verify",
                       headers={"X-API-Key": provisioned["viewer_key"]}).status_code == 200


def test_corrupted_encrypted_totp_secret_fails_closed_on_login(client, provisioned):
    from backend.app.domain import models

    password = "corrupt-totp-strong-password"
    _create_user(client, provisioned, "corrupt-totp@example.com", password)
    token = _login(client, "corrupt-totp@example.com", password).json()["session_token"]
    hdr = {"X-API-Key": token}
    secret = client.post("/api/v1/auth/me/mfa/enroll", headers=hdr).json()["secret"]
    assert client.post("/api/v1/auth/me/mfa/activate", headers=hdr,
                       json={"code": totp.totp_code(secret)}).status_code == 200

    # corrupt the stored ciphertext directly (simulating tamper / wrong-key state)
    with client.app.state.session_factory() as db:
        user = db.query(models.User).filter(models.User.email == "corrupt-totp@example.com").one()
        assert user.totp_secret.startswith("enc:v1:")
        user.totp_secret = "enc:v1:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
        db.commit()

    # valid code from the real secret must now be rejected (fail closed), not 500
    r = _login(client, "corrupt-totp@example.com", password, totp_code=totp.totp_code(secret))
    assert r.status_code == 401, r.text
    assert r.json()["detail"] == "invalid email, password, or verification code"


def test_event_chain_head_tamper_detected_via_api(client, provisioned):
    from backend.app.domain import models

    r = client.post("/api/v1/events/batch", headers={"X-API-Key": provisioned["agent_key"]},
                    json={"events": [
                        {"kind": "execution.started", "execution_external_id": "head-tamper",
                         "payload": {"agent_ref": "a"}},
                        {"kind": "execution.finished", "execution_external_id": "head-tamper",
                         "payload": {"status": "completed"}},
                    ]})
    assert r.status_code == 200, r.text
    admin = {"X-API-Key": provisioned["admin_key"]}
    chain = client.get("/api/v1/evidence/chain/verify", headers=admin)
    assert chain.status_code == 200 and chain.json()["valid"] is True, chain.text

    # tamper with the tenant chain head directly (without touching row payloads)
    with client.app.state.session_factory() as db:
        tenant = db.get(models.Tenant, uuid.UUID(provisioned["tenant_id"]))
        assert tenant is not None
        tenant.event_chain_head = "sha256:" + "0" * 64
        db.commit()

    chain = client.get("/api/v1/evidence/chain/verify", headers=admin).json()
    assert chain["valid"] is False
    assert chain["raw_events"]["valid"] is False
    assert any("head" in e["error"].lower() for e in chain["raw_events"]["errors"])
    # detailed endpoint agrees
    full = client.get("/api/v1/evidence/chain/verify-full", headers=admin).json()
    assert full["valid"] is False


def test_rate_limit_isolation_between_keys(client, provisioned):
    from backend.app.core.security import RateLimiter

    app = client.app
    original = app.state.rate_limiter
    app.state.rate_limiter = RateLimiter(per_minute=2)
    try:
        first = {"X-API-Key": provisioned["viewer_key"]}
        codes = [client.get("/api/v1/org", headers=first).status_code for _ in range(3)]
        assert codes[:2] == [200, 200]
        assert codes[2] == 429
        # a different key is not collateral damage from the exhausted bucket
        assert client.get("/api/v1/org",
                          headers={"X-API-Key": provisioned["admin_key"]}).status_code == 200
    finally:
        app.state.rate_limiter = original
