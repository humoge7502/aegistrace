"""OIDC SSO tests against a local stub identity provider (RS256 + ES256, PKCE, state)."""

from __future__ import annotations

import hashlib
import http.server
import json
import sys
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from backend.app.core import oidc  # noqa: E402


def _b64json(obj: dict) -> str:
    return oidc.b64url_encode(json.dumps(obj, separators=(",", ":")).encode("utf-8"))


def _sign_rs256(header: dict, claims: dict, key) -> str:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding
    signing_input = f"{_b64json(header)}.{_b64json(claims)}".encode("ascii")
    sig = key.sign(signing_input, padding.PKCS1v15(), hashes.SHA256())
    return signing_input.decode("ascii") + "." + oidc.b64url_encode(sig)


class _IdP(http.server.BaseHTTPRequestHandler):
    issuer = ""
    client_id = "aegis-client"
    client_secret = "s3cret"
    redirect_uri = "http://localhost:3000/api/oidc/callback"
    expected_code = "code-123"
    expected_nonce = ""
    expected_challenge = ""
    key = None
    jwk: dict = {}
    claims: dict = {}
    token_requests: list[dict] = []
    sign_key_override = None

    def _json(self, status: int, payload: dict) -> None:
        data = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):  # noqa: N802
        base = f"http://127.0.0.1:{self.server.server_address[1]}"
        if self.path == "/.well-known/openid-configuration":
            self._json(200, {
                "issuer": base,
                "authorization_endpoint": base + "/authorize",
                "token_endpoint": base + "/token",
                "jwks_uri": base + "/jwks",
                "response_types_supported": ["code"],
                "subject_types_supported": ["public"],
                "id_token_signing_alg_values_supported": ["RS256"],
            })
        elif self.path == "/jwks":
            self._json(200, {"keys": [type(self).jwk]})
        else:
            self._json(404, {"error": "not_found"})

    def do_POST(self):  # noqa: N802
        if self.path != "/token":
            self._json(404, {"error": "not_found"})
            return
        length = int(self.headers.get("Content-Length") or 0)
        form = {k: v[0] for k, v in parse_qs(self.rfile.read(length).decode("utf-8")).items()}
        type(self).token_requests.append(form)
        if form.get("grant_type") != "authorization_code" or form.get("code") != type(self).expected_code:
            self._json(400, {"error": "invalid_grant"})
            return
        if form.get("client_id") != type(self).client_id \
                or form.get("client_secret") != type(self).client_secret:
            self._json(401, {"error": "invalid_client"})
            return
        if form.get("redirect_uri") != type(self).redirect_uri:
            self._json(400, {"error": "invalid_request", "error_description": "redirect"})
            return
        verifier = form.get("code_verifier") or ""
        challenge = oidc.b64url_encode(hashlib.sha256(verifier.encode("ascii")).digest())
        if challenge != type(self).expected_challenge:
            self._json(400, {"error": "invalid_grant", "error_description": "pkce"})
            return
        now = int(time.time())
        claims = {
            "iss": type(self).issuer, "aud": type(self).client_id, "iat": now, "exp": now + 300,
            "nonce": type(self).expected_nonce, **type(self).claims,
        }
        key = type(self).sign_key_override or type(self).key
        token = _sign_rs256({"alg": "RS256", "kid": "test-key-1", "typ": "JWT"}, claims, key)
        self._json(200, {"id_token": token, "token_type": "Bearer", "expires_in": 300})

    def log_message(self, *args):
        return


@pytest.fixture()
def idp():
    from cryptography.hazmat.primitives.asymmetric import rsa
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pub = key.public_key().public_numbers()
    jwk = {
        "kty": "RSA", "kid": "test-key-1", "use": "sig", "alg": "RS256",
        "n": oidc.b64url_encode(pub.n.to_bytes((pub.n.bit_length() + 7) // 8, "big")),
        "e": oidc.b64url_encode(pub.e.to_bytes((pub.e.bit_length() + 7) // 8, "big")),
    }
    _IdP.key = key
    _IdP.jwk = jwk
    _IdP.token_requests = []
    _IdP.sign_key_override = None
    _IdP.claims = {"sub": "sub-1", "email": "sso.user@corp.test",
                   "email_verified": True, "name": "SSO User"}
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _IdP)
    base = f"http://127.0.0.1:{server.server_address[1]}"
    _IdP.issuer = base
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield {"base": base, "key": key}
    server.shutdown()
    server.server_close()


_OIDC_KEYS = ("oidc_issuer", "oidc_client_id", "oidc_client_secret", "oidc_redirect_uri",
              "oidc_scopes", "oidc_allowed_domains", "oidc_auto_provision", "oidc_default_role")


def _configure(client, idp, **overrides):
    settings = client.app.state.settings
    old = {k: getattr(settings, k) for k in _OIDC_KEYS}
    settings.oidc_issuer = idp["base"]
    settings.oidc_client_id = _IdP.client_id
    settings.oidc_client_secret = _IdP.client_secret
    settings.oidc_redirect_uri = "http://localhost:3000/api/oidc/callback"
    settings.oidc_scopes = "openid email profile"
    settings.oidc_allowed_domains = []
    settings.oidc_auto_provision = True
    settings.oidc_default_role = "operator"
    for k, v in overrides.items():
        setattr(settings, k, v)
    client.app.state.oidc_cache = {}
    return old


def _restore(client, old):
    settings = client.app.state.settings
    for k, v in old.items():
        setattr(settings, k, v)
    client.app.state.oidc_cache = {}


def _oldest_tenant(client):
    from sqlalchemy import select

    from backend.app.domain import models
    with client.app.state.session_factory() as db:
        tenant = db.execute(
            select(models.Tenant).order_by(models.Tenant.created_at.asc(), models.Tenant.id.asc())
        ).scalars().first()
        tid = str(tenant.id)
    return tid


def _set_oldest_plan(client, plan: str) -> str:
    from sqlalchemy import select

    from backend.app.domain import models
    with client.app.state.session_factory() as db:
        tenant = db.execute(
            select(models.Tenant).order_by(models.Tenant.created_at.asc(), models.Tenant.id.asc())
        ).scalars().first()
        tenant.plan = plan
        db.commit()
        return str(tenant.id)


def _start_flow(client) -> dict:
    r = client.get("/api/v1/auth/oidc/start")
    assert r.status_code == 200, r.text
    url = r.json()["authorization_url"]
    return {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}


def _arm_idp(q: dict, code: str = "code-123") -> None:
    _IdP.expected_nonce = q["nonce"]
    _IdP.expected_challenge = q["code_challenge"]
    _IdP.expected_code = code
    _IdP.redirect_uri = q["redirect_uri"]


def test_oidc_disabled_by_default(client):
    cfg = client.get("/api/v1/auth/oidc/config")
    assert cfg.status_code == 200 and cfg.json()["enabled"] is False
    assert "client_secret" not in cfg.text
    assert client.get("/api/v1/auth/oidc/start").status_code == 409
    assert client.post("/api/v1/auth/oidc/callback",
                       json={"code": "x", "state": "y"}).status_code == 409


def test_oidc_full_flow_provisions_user_and_creates_session(client, idp):
    old = _configure(client, idp)
    try:
        tenant_id = _set_oldest_plan(client, "enterprise")
        cfg = client.get("/api/v1/auth/oidc/config").json()
        assert cfg["enabled"] is True and cfg["client_id"] == _IdP.client_id
        assert cfg["redirect_uri"] == "http://localhost:3000/api/oidc/callback"
        assert "client_secret" not in cfg and "s3cret" not in json.dumps(cfg)

        q = _start_flow(client)
        assert q["response_type"] == "code"
        assert q["client_id"] == _IdP.client_id
        assert "openid" in q["scope"]
        assert q["redirect_uri"] == "http://localhost:3000/api/oidc/callback"
        assert q["code_challenge_method"] == "S256" and q["code_challenge"] and q["nonce"] and q["state"]

        _arm_idp(q)
        r = client.post("/api/v1/auth/oidc/callback", json={"code": "code-123", "state": q["state"]})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["auth_method"] == "oidc"
        assert body["user"]["email"] == "sso.user@corp.test"
        assert body["user"]["role"] == "operator"      # oidc_default_role
        assert body["user"]["auth_provider"] == "oidc"
        assert body["tenant_id"] == tenant_id
        token = body["session_token"]
        assert token.startswith("ats_")

        me = client.get("/api/v1/auth/me", headers={"X-API-Key": token}).json()
        assert me["auth_type"] == "session" and me["role"] == "operator"
        assert me["user_id"] == body["user"]["id"]

        # token exchange used the PKCE verifier and client credentials
        assert len(_IdP.token_requests) == 1
        form = _IdP.token_requests[0]
        assert form["code_verifier"] and form["redirect_uri"] == q["redirect_uri"]
        assert form["client_id"] == _IdP.client_id and form["client_secret"] == _IdP.client_secret

        # state is single-use: replaying it is rejected
        replay = client.post("/api/v1/auth/oidc/callback", json={"code": "code-123", "state": q["state"]})
        assert replay.status_code == 400 and "state" in replay.json()["detail"]

        # a second sign-in with the same identity reuses the account (no duplicate)
        from sqlalchemy import select

        from backend.app.domain import models
        q2 = _start_flow(client)
        _arm_idp(q2)
        r2 = client.post("/api/v1/auth/oidc/callback", json={"code": "code-123", "state": q2["state"]})
        assert r2.status_code == 200, r2.text
        assert r2.json()["user"]["id"] == body["user"]["id"]
        with client.app.state.session_factory() as db:
            users = db.execute(select(models.User).where(
                models.User.email == "sso.user@corp.test")).scalars().all()
            states = db.execute(select(models.OidcState)).scalars().all()
        assert len(users) == 1 and users[0].auth_provider == models.AuthProvider.OIDC
        assert users[0].subject == "sub-1"
        assert states == []
    finally:
        _restore(client, old)


def test_oidc_gating_rules(client, idp):
    old = _configure(client, idp)
    try:
        # community plan: SSO requires Enterprise
        _set_oldest_plan(client, "community")
        q = _start_flow(client)
        _arm_idp(q)
        r = client.post("/api/v1/auth/oidc/callback", json={"code": "code-123", "state": q["state"]})
        assert r.status_code == 402 and "Enterprise plan" in r.json()["detail"]

        _set_oldest_plan(client, "enterprise")

        # auto-provisioning disabled -> unknown identity rejected
        client.app.state.settings.oidc_auto_provision = False
        _IdP.claims = {"sub": "sub-2", "email": "nobody@corp.test", "email_verified": True}
        q = _start_flow(client)
        _arm_idp(q)
        r = client.post("/api/v1/auth/oidc/callback", json={"code": "code-123", "state": q["state"]})
        assert r.status_code == 403 and "no AegisTrace account" in r.json()["detail"]
        client.app.state.settings.oidc_auto_provision = True

        # allowed email domains
        client.app.state.settings.oidc_allowed_domains = ["corp.test"]
        _IdP.claims = {"sub": "sub-3", "email": "outsider@evil.test", "email_verified": True}
        q = _start_flow(client)
        _arm_idp(q)
        r = client.post("/api/v1/auth/oidc/callback", json={"code": "code-123", "state": q["state"]})
        assert r.status_code == 403 and "domain" in r.json()["detail"]
        client.app.state.settings.oidc_allowed_domains = []

        # unverified email
        _IdP.claims = {"sub": "sub-4", "email": "unverified@corp.test", "email_verified": False}
        q = _start_flow(client)
        _arm_idp(q)
        r = client.post("/api/v1/auth/oidc/callback", json={"code": "code-123", "state": q["state"]})
        assert r.status_code == 403 and "not verified" in r.json()["detail"]

        # missing email claim
        _IdP.claims = {"sub": "sub-5"}
        q = _start_flow(client)
        _arm_idp(q)
        r = client.post("/api/v1/auth/oidc/callback", json={"code": "code-123", "state": q["state"]})
        assert r.status_code == 400 and "email" in r.json()["detail"]
    finally:
        _restore(client, old)


def test_oidc_token_failures(client, idp):
    old = _configure(client, idp)
    try:
        _set_oldest_plan(client, "enterprise")

        # wrong nonce in the id_token -> rejected, state still burned
        q = _start_flow(client)
        _arm_idp(q)
        _IdP.expected_nonce = "not-the-right-nonce"
        r = client.post("/api/v1/auth/oidc/callback", json={"code": "code-123", "state": q["state"]})
        assert r.status_code == 401 and "nonce" in r.json()["detail"]
        assert client.post("/api/v1/auth/oidc/callback",
                           json={"code": "code-123", "state": q["state"]}).status_code == 400

        # invalid authorization code at the token endpoint
        q = _start_flow(client)
        _arm_idp(q, code="expected-other-code")
        r = client.post("/api/v1/auth/oidc/callback", json={"code": "wrong-code", "state": q["state"]})
        assert r.status_code == 401 and "SSO sign-in rejected" in r.json()["detail"]

        # id_token signed by a different key -> signature verification fails
        from cryptography.hazmat.primitives.asymmetric import rsa
        q = _start_flow(client)
        _arm_idp(q)
        _IdP.sign_key_override = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        r = client.post("/api/v1/auth/oidc/callback", json={"code": "code-123", "state": q["state"]})
        assert r.status_code == 401 and "signature" in r.json()["detail"].lower()
        _IdP.sign_key_override = None

        # expired / unknown state
        r = client.post("/api/v1/auth/oidc/callback", json={"code": "code-123", "state": "unknown-state"})
        assert r.status_code == 400
    finally:
        _restore(client, old)


def _rsa_jwk_and_key():
    from cryptography.hazmat.primitives.asymmetric import rsa
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pub = key.public_key().public_numbers()
    jwk = {"kty": "RSA", "kid": "k1", "use": "sig", "alg": "RS256",
           "n": oidc.b64url_encode(pub.n.to_bytes((pub.n.bit_length() + 7) // 8, "big")),
           "e": oidc.b64url_encode(pub.e.to_bytes((pub.e.bit_length() + 7) // 8, "big"))}
    return key, {"keys": [jwk]}


def test_verify_id_token_unit_rs256_and_rejections():
    issuer, audience = "https://idp.test", "client-1"
    key, jwks = _rsa_jwk_and_key()
    now = int(time.time())
    good = {"iss": issuer, "aud": audience, "sub": "s", "exp": now + 300, "iat": now, "nonce": "n1"}
    token = _sign_rs256({"alg": "RS256", "kid": "k1"}, good, key)
    claims = oidc.verify_id_token(token, jwks, issuer=issuer, audience=audience, nonce="n1")
    assert claims["sub"] == "s"

    def rejected(payload_claims=None, header=None, nonce="n1", tok=None):
        token_ = tok or _sign_rs256(header or {"alg": "RS256", "kid": "k1"},
                                    payload_claims or good, key)
        with pytest.raises(oidc.OidcError):
            oidc.verify_id_token(token_, jwks, issuer=issuer, audience=audience, nonce=nonce)

    rejected(payload_claims={**good, "exp": now - 10})               # expired
    rejected(payload_claims={**good, "iss": "https://other.test"})   # issuer mismatch
    rejected(payload_claims={**good, "aud": "someone-else"})         # audience mismatch
    rejected(payload_claims={**good, "nbf": now + 600})              # not yet valid
    rejected(nonce="different")                                      # nonce mismatch
    rejected(header={"alg": "HS256", "kid": "k1"})                   # unsupported alg
    rejected(header={"alg": "none"})                                 # alg none
    rejected(tok="not.a.jwt")                                        # malformed


def test_verify_id_token_es256():
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
    key = ec.generate_private_key(ec.SECP256R1())
    nums = key.public_key().public_numbers()
    jwk = {"kty": "EC", "kid": "ec1", "crv": "P-256", "use": "sig", "alg": "ES256",
           "x": oidc.b64url_encode(nums.x.to_bytes(32, "big")),
           "y": oidc.b64url_encode(nums.y.to_bytes(32, "big"))}
    now = int(time.time())
    header = {"alg": "ES256", "kid": "ec1"}
    claims = {"iss": "https://idp.test", "aud": "c", "sub": "es", "exp": now + 300}
    signing_input = f"{_b64json(header)}.{_b64json(claims)}".encode("ascii")
    der = key.sign(signing_input, ec.ECDSA(hashes.SHA256()))
    r, s = decode_dss_signature(der)
    raw_sig = r.to_bytes(32, "big") + s.to_bytes(32, "big")
    token = signing_input.decode("ascii") + "." + oidc.b64url_encode(raw_sig)
    out = oidc.verify_id_token(token, {"keys": [jwk]}, issuer="https://idp.test", audience="c")
    assert out["sub"] == "es"
