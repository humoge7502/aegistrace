"""MFA (TOTP), account lockout, shared login limiter and identity retention cleanup."""

from __future__ import annotations

import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from backend.app.core import totp  # noqa: E402

RFC_SECRET = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"  # base32("12345678901234567890")


def _admin(provisioned):
    return {"X-API-Key": provisioned["admin_key"]}


def _create_user(client, provisioned, email="mfa.user@example.com",
                 password="mfa-strong-password-1", role="operator"):
    r = client.post("/api/v1/users", headers=_admin(provisioned),
                    json={"email": email, "role": role, "password": password})
    assert r.status_code == 200, r.text
    return r.json()


def _login(client, email, password, **extra):
    return client.post("/api/v1/auth/login", json={"email": email, "password": password, **extra})


def _wrong_code(secret: str) -> str:
    current = totp.totp_code(secret)
    return "000000" if current != "000000" else "111111"


def test_totp_helpers_rfc6238_and_window():
    # RFC 6238 Appendix B vectors (HMAC-SHA1, 8 digits)
    assert totp.totp_code(RFC_SECRET, at_time=59, digits=8) == "94287082"
    assert totp.totp_code(RFC_SECRET, at_time=1111111109, digits=8) == "07081804"
    assert totp.totp_code(RFC_SECRET, at_time=1234567890, digits=8) == "89005924"

    secret = totp.generate_secret()
    assert len(secret) == 32 and "=" not in secret
    now = time.time()
    code = totp.totp_code(secret, at_time=now)
    assert len(code) == 6 and code.isdigit()
    assert totp.verify_totp(secret, code, at_time=now) is True
    assert totp.verify_totp(secret, code, at_time=now + 30) is True   # +1 step skew
    assert totp.verify_totp(secret, code, at_time=now + 90) is False  # outside window
    assert totp.verify_totp(secret, "abcdef", at_time=now) is False
    assert totp.verify_totp(secret, "12345", at_time=now) is False
    assert totp.verify_totp(None, code, at_time=now) is False
    assert totp.verify_totp("not-base32!!", "123456", at_time=now) is False

    uri = totp.provisioning_uri(secret, "alice@example.com")
    assert uri.startswith("otpauth://totp/AegisTrace%3Aalice%40example.com?secret=" + secret)
    assert "digits=6" in uri and "period=30" in uri and "issuer=AegisTrace" in uri


def test_mfa_enroll_activate_login_and_recovery(client, provisioned):
    admin = _admin(provisioned)
    _create_user(client, provisioned)
    password = "mfa-strong-password-1"

    # enrollment requires a user session, not an API key
    assert client.post("/api/v1/auth/me/mfa/enroll", headers=admin).status_code == 422
    token = _login(client, "mfa.user@example.com", password).json()["session_token"]
    session_hdr = {"X-API-Key": token}

    # activate before enroll -> 409
    assert client.post("/api/v1/auth/me/mfa/activate", headers=session_hdr,
                       json={"code": "123456"}).status_code == 409

    r = client.post("/api/v1/auth/me/mfa/enroll", headers=session_hdr)
    assert r.status_code == 200, r.text
    secret = r.json()["secret"]
    assert r.json()["otpauth_uri"].startswith("otpauth://totp/")
    me = client.get("/api/v1/auth/me", headers=session_hdr).json()
    assert me["mfa_pending"] is True and me["mfa_enabled"] is False

    # wrong code rejected; valid code activates and returns recovery codes once
    r = client.post("/api/v1/auth/me/mfa/activate", headers=session_hdr,
                    json={"code": _wrong_code(secret)})
    assert r.status_code == 400
    r = client.post("/api/v1/auth/me/mfa/activate", headers=session_hdr,
                    json={"code": totp.totp_code(secret)})
    assert r.status_code == 200, r.text
    recovery = r.json()["recovery_codes"]
    assert r.json()["enabled"] is True and len(recovery) == 8 and len(set(recovery)) == 8
    assert client.get("/api/v1/auth/me", headers=session_hdr).json()["mfa_enabled"] is True
    assert client.post("/api/v1/auth/me/mfa/activate", headers=session_hdr,
                       json={"code": totp.totp_code(secret)}).status_code == 409

    # password alone now yields totp_required (and does not lock/count as a failure)
    r = _login(client, "mfa.user@example.com", password)
    assert r.status_code == 401 and r.json()["detail"] == "totp_required"
    # wrong TOTP -> generic failure
    r = _login(client, "mfa.user@example.com", password, totp_code=_wrong_code(secret))
    assert r.status_code == 401 and r.json()["detail"] == "invalid email, password, or verification code"
    # wrong password with a valid TOTP is still rejected
    r = _login(client, "mfa.user@example.com", "wrong-password-here", totp_code=totp.totp_code(secret))
    assert r.status_code == 401
    # valid TOTP completes login
    r = _login(client, "mfa.user@example.com", password, totp_code=totp.totp_code(secret))
    assert r.status_code == 200, r.text
    assert r.json()["auth_method"] == "password"
    assert r.json()["user"]["mfa_enabled"] is True

    # recovery code works once (case/dash-insensitive on input)
    r = _login(client, "mfa.user@example.com", password,
               recovery_code=recovery[0].lower().replace("-", ""))
    assert r.status_code == 200, r.text
    r = _login(client, "mfa.user@example.com", password, recovery_code=recovery[0])
    assert r.status_code == 401
    # a second unused recovery code still works
    r = _login(client, "mfa.user@example.com", password, recovery_code=recovery[1])
    assert r.status_code == 200

    audit = client.get("/api/v1/audit?limit=100", headers=admin).json()
    actions = [a["action"] for a in audit]
    for expected in ("user.mfa_enroll", "user.mfa_activate", "auth.login"):
        assert expected in actions, actions
    totp_logins = [a for a in audit if a["action"] == "auth.login" and a["detail"].get("mfa") == "totp"]
    assert totp_logins

    # disable requires the password; afterwards login no longer asks for a code
    assert client.post("/api/v1/auth/me/mfa/disable", headers=session_hdr,
                       json={"password": "wrong-password-here"}).status_code == 400
    r = client.post("/api/v1/auth/me/mfa/disable", headers=session_hdr,
                    json={"password": password, "code": totp.totp_code(secret)})
    assert r.status_code == 200 and r.json()["enabled"] is False
    assert _login(client, "mfa.user@example.com", password).status_code == 200
    assert client.get("/api/v1/auth/me", headers=session_hdr).json()["mfa_enabled"] is False


def test_account_lockout_after_failed_attempts(client, provisioned):
    admin = _admin(provisioned)
    _create_user(client, provisioned, email="lock.me@example.com", password="lockout-strong-password")
    settings = client.app.state.settings
    old = (settings.login_max_failures, settings.login_lockout_minutes)
    settings.login_max_failures = 3
    settings.login_lockout_minutes = 15
    try:
        for _ in range(3):
            assert _login(client, "lock.me@example.com", "wrong-password-123").status_code == 401
        # correct password now returns 423 (lock) — only after the password checks out
        r = _login(client, "lock.me@example.com", "lockout-strong-password")
        assert r.status_code == 423 and "temporarily locked" in r.json()["detail"]
        # a wrong password while locked still gets the generic 401 (no account-state leak)
        r = _login(client, "lock.me@example.com", "wrong-password-123")
        assert r.status_code == 401 and r.json()["detail"] == "invalid email or password"

        # an admin password reset lifts the lockout immediately
        from backend.app.domain import models
        with client.app.state.session_factory() as db:
            uid = str(db.query(models.User).filter(models.User.email == "lock.me@example.com").one().id)
        r = client.post(f"/api/v1/users/{uid}/password", headers=admin,
                        json={"password": "unlocked-strong-password"})
        assert r.status_code == 200, r.text
        assert _login(client, "lock.me@example.com", "unlocked-strong-password").status_code == 200

        # lock again, then simulate lock expiry
        for _ in range(3):
            assert _login(client, "lock.me@example.com", "wrong-password-123").status_code == 401
        assert _login(client, "lock.me@example.com", "unlocked-strong-password").status_code == 423
        with client.app.state.session_factory() as db:
            user = db.query(models.User).filter(models.User.email == "lock.me@example.com").one()
            assert user.locked_until is not None
            user.locked_until = datetime.now(timezone.utc) - timedelta(minutes=1)
            db.commit()
        r = _login(client, "lock.me@example.com", "unlocked-strong-password")
        assert r.status_code == 200, r.text
        with client.app.state.session_factory() as db:
            user = db.query(models.User).filter(models.User.email == "lock.me@example.com").one()
            assert user.failed_login_count == 0 and user.locked_until is None
    finally:
        settings.login_max_failures, settings.login_lockout_minutes = old


def test_shared_login_limiter_with_db_backend(client, provisioned):
    _create_user(client, provisioned, email="ratelimit@example.com", password="ratelimit-strong-pass")
    app = client.app
    settings = app.state.settings
    old_limit = settings.login_rate_limit_per_minute
    settings.login_rate_limit_per_minute = 2
    app.state.rate_limit_backend = "db"
    try:
        codes = [_login(client, "ratelimit@example.com", "wrong-password-123").status_code
                 for _ in range(3)]
        assert codes[:2] == [401, 401], codes
        assert codes[2] == 429, codes
        from sqlalchemy import select

        from backend.app.domain import models
        with app.state.session_factory() as db:
            rows = db.execute(select(models.RateLimitCounter).where(
                models.RateLimitCounter.bucket.like("login:%"))).scalars().all()
        assert rows and rows[0].count >= 2
    finally:
        app.state.rate_limit_backend = "memory"
        settings.login_rate_limit_per_minute = old_limit


def test_retention_cleans_expired_identity_artifacts(client, provisioned):
    admin = _admin(provisioned)
    _create_user(client, provisioned, email="cleanup@example.com", password="cleanup-strong-password")
    live = _login(client, "cleanup@example.com", "cleanup-strong-password").json()["session_token"]
    stale = _login(client, "cleanup@example.com", "cleanup-strong-password").json()["session_token"]

    from backend.app.domain import models
    import hashlib
    with client.app.state.session_factory() as db:
        s = db.query(models.UserSession).filter(
            models.UserSession.token_hash == hashlib.sha256(stale.encode()).hexdigest()).one()
        s.expires_at = datetime.now(timezone.utc) - timedelta(days=45)
        db.add(models.OidcState(state="stale-state", nonce="n", code_verifier="v",
                                redirect_uri="http://localhost/cb",
                                expires_at=datetime.now(timezone.utc) - timedelta(hours=1)))
        db.commit()

    dry = client.post("/api/v1/admin/retention/run?dry_run=true", headers=admin)
    assert dry.status_code == 200, dry.text
    body = dry.json()
    assert body["dry_run"] is True
    assert body["deleted_sessions_total"] == 0
    assert body["expired_oidc_states"] >= 1
    t_summary = next(t for t in body["tenants"] if t["tenant_id"] == provisioned["tenant_id"])
    assert t_summary["expired_sessions_candidate"] >= 1 and t_summary["deleted_sessions"] == 0

    run = client.post("/api/v1/admin/retention/run?dry_run=false", headers=admin)
    assert run.status_code == 200, run.text
    result = run.json()
    assert result["deleted_sessions_total"] >= 1
    assert result["expired_oidc_states"] >= 1

    with client.app.state.session_factory() as db:
        hashes = {s.token_hash for s in db.query(models.UserSession).all()}
        states = db.query(models.OidcState).filter(models.OidcState.state == "stale-state").all()
        assert hashlib.sha256(stale.encode()).hexdigest() not in hashes
        assert hashlib.sha256(live.encode()).hexdigest() in hashes  # unexpired session kept
        assert states == []
    # live session still works
    assert client.get("/api/v1/auth/me", headers={"X-API-Key": live}).status_code == 200
