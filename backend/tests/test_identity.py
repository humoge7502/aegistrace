"""Human identity tests: users, password login, server-side sessions, session lifecycle."""

from __future__ import annotations

import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def _admin(provisioned):
    return {"X-API-Key": provisioned["admin_key"]}


def _create_user(client, provisioned, email="alice@example.com", role="operator", password=None,
                 name="Alice"):
    body = {"email": email, "name": name, "role": role}
    if password is not None:
        body["password"] = password
    r = client.post("/api/v1/users", headers=_admin(provisioned), json=body)
    assert r.status_code == 200, r.text
    return r.json()


def _login(client, email, password):
    return client.post("/api/v1/auth/login", json={"email": email, "password": password})


def test_user_lifecycle_and_password_login(client, provisioned):
    admin = _admin(provisioned)
    user = _create_user(client, provisioned, email="Alice@Example.COM", role="operator")
    assert user["email"] == "alice@example.com"
    assert user["role"] == "operator"
    assert user["auth_provider"] == "local" and user["has_password"] is True
    initial_password = user["initial_password"]
    assert initial_password and len(initial_password) >= 12
    assert "password_hash" not in user and "initial_password" in user

    # duplicate email (case-insensitive) rejected
    r = client.post("/api/v1/users", headers=admin,
                    json={"email": "alice@example.com", "role": "viewer"})
    assert r.status_code == 409

    # weak password rejected
    r = client.post("/api/v1/users", headers=admin,
                    json={"email": "weak@example.com", "role": "viewer", "password": "short"})
    assert r.status_code == 422

    # bad credentials: generic 401 for wrong password and unknown email
    bad = _login(client, "alice@example.com", "definitely-wrong-password")
    assert bad.status_code == 401 and bad.json()["detail"] == "invalid email or password"
    unknown = _login(client, "nobody@example.com", "definitely-wrong-password")
    assert unknown.status_code == 401
    assert unknown.json()["detail"] == "invalid email or password"

    ok = _login(client, "ALICE@example.com", initial_password)
    assert ok.status_code == 200, ok.text
    body = ok.json()
    token = body["session_token"]
    assert token.startswith("ats_")
    assert body["auth_method"] == "password" and body["user"]["role"] == "operator"
    assert body["expires_at"]

    session_hdr = {"X-API-Key": token}
    me = client.get("/api/v1/auth/me", headers=session_hdr)
    assert me.status_code == 200
    assert me.json()["auth_type"] == "session" and me.json()["role"] == "operator"
    assert me.json()["user_id"] == user["id"] and me.json()["session_expires_at"]

    # a session token also works via Authorization: Bearer
    assert client.get("/api/v1/org", headers={"Authorization": f"Bearer {token}"}).status_code == 200

    # operator session cannot administer users (RBAC via role)
    assert client.get("/api/v1/users", headers=session_hdr).status_code == 403
    assert client.post("/api/v1/users", headers=session_hdr,
                       json={"email": "x@example.com", "role": "viewer"}).status_code == 403

    # admin changes role -> existing session immediately reflects the new role
    r = client.patch(f"/api/v1/users/{user['id']}", headers=admin, json={"role": "viewer"})
    assert r.status_code == 200 and r.json()["role"] == "viewer"
    assert client.get("/api/v1/auth/me", headers=session_hdr).json()["role"] == "viewer"
    # viewer cannot create investigations (mutate), can read org
    assert client.post("/api/v1/investigations", headers=session_hdr,
                       json={"title": "nope"}).status_code == 403
    assert client.get("/api/v1/org", headers=session_hdr).status_code == 200

    # disabling the user kills the session and blocks login
    r = client.patch(f"/api/v1/users/{user['id']}", headers=admin, json={"status": "disabled"})
    assert r.status_code == 200 and r.json()["status"] == "disabled"
    assert client.get("/api/v1/auth/me", headers=session_hdr).status_code == 401
    assert _login(client, "alice@example.com", initial_password).status_code == 401

    # re-enable -> login works again
    assert client.patch(f"/api/v1/users/{user['id']}", headers=admin,
                        json={"status": "active"}).status_code == 200
    assert _login(client, "alice@example.com", initial_password).status_code == 200

    listed = client.get("/api/v1/users", headers=admin).json()
    assert [u["email"] for u in listed] == ["alice@example.com"]
    assert client.get("/api/v1/users", headers={"X-API-Key": provisioned["viewer_key"]}).status_code == 403


def test_password_change_and_admin_reset(client, provisioned):
    admin = _admin(provisioned)
    user = _create_user(client, provisioned, email="bob@example.com", role="operator",
                        password="correct-horse-battery")
    assert user["initial_password"] is None
    token = _login(client, "bob@example.com", "correct-horse-battery").json()["session_token"]
    session_hdr = {"X-API-Key": token}

    # API keys cannot change a user's password through the self-service endpoint
    assert client.post("/api/v1/auth/me/password", headers=admin,
                       json={"current_password": "x", "new_password": "new-password-12345"}).status_code == 422

    # wrong current password -> 400; weak new password -> 422
    r = client.post("/api/v1/auth/me/password", headers=session_hdr,
                    json={"current_password": "wrong-password", "new_password": "new-password-12345"})
    assert r.status_code == 400
    r = client.post("/api/v1/auth/me/password", headers=session_hdr,
                    json={"current_password": "correct-horse-battery", "new_password": "short"})
    assert r.status_code == 422

    # second session created before the change gets revoked; current session survives
    other_token = _login(client, "bob@example.com", "correct-horse-battery").json()["session_token"]
    r = client.post("/api/v1/auth/me/password", headers=session_hdr,
                    json={"current_password": "correct-horse-battery",
                          "new_password": "new-password-12345"})
    assert r.status_code == 200, r.text
    assert r.json()["other_sessions_revoked"] >= 1
    assert client.get("/api/v1/auth/me", headers=session_hdr).status_code == 200
    assert client.get("/api/v1/auth/me", headers={"X-API-Key": other_token}).status_code == 401
    assert _login(client, "bob@example.com", "correct-horse-battery").status_code == 401
    assert _login(client, "bob@example.com", "new-password-12345").status_code == 200

    # admin reset without a supplied password returns a generated one and revokes sessions
    r = client.post(f"/api/v1/users/{user['id']}/password", headers=admin, json={})
    assert r.status_code == 200, r.text
    generated = r.json()["initial_password"]
    assert generated and r.json()["sessions_revoked"] >= 1
    assert client.get("/api/v1/auth/me", headers=session_hdr).status_code == 401
    assert _login(client, "bob@example.com", generated).status_code == 200


def test_session_listing_revocation_logout_and_expiry(client, provisioned):
    admin = _admin(provisioned)
    user = _create_user(client, provisioned, email="carol@example.com", role="admin",
                        password="carols-strong-password")
    t1 = _login(client, "carol@example.com", "carols-strong-password").json()["session_token"]
    t2 = _login(client, "carol@example.com", "carols-strong-password").json()["session_token"]

    sessions = client.get(f"/api/v1/auth/sessions?user_id={user['id']}", headers=admin)
    assert sessions.status_code == 200
    rows = sessions.json()
    assert len(rows) == 2 and all(r["email"] == "carol@example.com" for r in rows)
    assert all(r["revoked_at"] is None for r in rows)
    assert all("token" not in r and "token_hash" not in r for r in rows)

    # revoke one session by id
    target = rows[0]
    r = client.delete(f"/api/v1/auth/sessions/{target['id']}", headers=admin)
    assert r.status_code == 200 and r.json()["revoked_at"] is not None
    live = [t for t in (t1, t2) if client.get("/api/v1/auth/me", headers={"X-API-Key": t}).status_code == 200]
    assert len(live) == 1

    # logout revokes the calling session
    hdr = {"X-API-Key": live[0]}
    out = client.post("/api/v1/auth/logout", headers=hdr)
    assert out.status_code == 200 and out.json()["revoked"] is True
    assert client.get("/api/v1/auth/me", headers=hdr).status_code == 401
    # logout with an API key is a no-op for the key
    out = client.post("/api/v1/auth/logout", headers=admin)
    assert out.status_code == 200 and out.json()["revoked"] is False
    assert client.get("/api/v1/auth/me", headers=admin).status_code == 200

    # expired session rejected
    t3 = _login(client, "carol@example.com", "carols-strong-password").json()["session_token"]
    from backend.app.domain import models
    with client.app.state.session_factory() as db:
        import hashlib
        from datetime import datetime, timedelta, timezone
        s = db.query(models.UserSession).filter(
            models.UserSession.token_hash == hashlib.sha256(t3.encode()).hexdigest()).one()
        s.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.commit()
    assert client.get("/api/v1/auth/me", headers={"X-API-Key": t3}).status_code == 401


def test_last_admin_user_guard_and_cross_tenant_isolation(client, provisioned):
    admin = _admin(provisioned)
    a1 = _create_user(client, provisioned, email="admin1@example.com", role="admin",
                      password="admin-one-password")
    a2 = _create_user(client, provisioned, email="admin2@example.com", role="admin",
                      password="admin-two-password")

    # the only admin user (a1 is first, but there are two) -> demote a1 allowed, then a2 is last
    assert client.patch(f"/api/v1/users/{a1['id']}", headers=admin,
                        json={"role": "viewer"}).status_code == 200
    r = client.patch(f"/api/v1/users/{a2['id']}", headers=admin, json={"role": "viewer"})
    assert r.status_code == 422 and "last active admin user" in r.json()["detail"]
    r = client.patch(f"/api/v1/users/{a2['id']}", headers=admin, json={"status": "disabled"})
    assert r.status_code == 422 and "last active admin" in r.json()["detail"]

    # self-disable is rejected for an admin session
    t = _login(client, "admin2@example.com", "admin-two-password").json()["session_token"]
    r = client.patch(f"/api/v1/users/{a2['id']}", headers={"X-API-Key": t},
                     json={"status": "disabled"})
    assert r.status_code == 422 and "your own account" in r.json()["detail"]

    # cross-tenant isolation
    from backend.app.core.security import generate_api_key, hash_api_key, key_prefix
    from backend.app.domain import models
    other_admin_key = generate_api_key()
    other_user_id = str(uuid.uuid4())
    with client.app.state.session_factory() as db:
        other = models.Tenant(name=f"other-{uuid.uuid4().hex[:8]}")
        db.add(other)
        db.flush()
        db.add(models.ApiKey(tenant_id=other.id, name="admin", key_hash=hash_api_key(other_admin_key),
                             prefix=key_prefix(other_admin_key), role=models.Role.ADMIN))
        db.add(models.User(id=uuid.UUID(other_user_id), tenant_id=other.id, email="other@example.org",
                           role=models.Role.ADMIN, status=models.UserStatus.ACTIVE,
                           auth_provider=models.AuthProvider.LOCAL))
        db.commit()
    other = {"X-API-Key": other_admin_key}
    other_users = client.get("/api/v1/users", headers=other).json()
    assert [u["email"] for u in other_users] == ["other@example.org"]  # tenant-scoped: no alice/bob/admin1
    assert client.patch(f"/api/v1/users/{a1['id']}", headers=other, json={"name": "x"}).status_code == 404
    assert client.post(f"/api/v1/users/{a1['id']}/password", headers=other, json={}).status_code == 404
    # tenant A admin cannot see or revoke tenant B's sessions
    assert client.get(f"/api/v1/auth/sessions?user_id={other_user_id}", headers=admin).json() == []


def test_login_rate_limit(client, provisioned):
    from backend.app.core.security import RateLimiter
    _create_user(client, provisioned, email="dave@example.com", role="viewer",
                 password="daves-strong-password")
    app = client.app
    original = app.state.login_limiter
    app.state.login_limiter = RateLimiter(2)
    try:
        codes = [_login(client, "dave@example.com", "wrong-password-123").status_code for _ in range(3)]
        assert codes[:2] == [401, 401]
        assert codes[2] == 429
        # correct credentials are also rate limited during the window
        assert _login(client, "dave@example.com", "daves-strong-password").status_code == 429
    finally:
        app.state.login_limiter = original
