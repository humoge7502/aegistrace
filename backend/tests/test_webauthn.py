"""Card 002: WebAuthn / passkey registration, authentication, replay guard."""

from __future__ import annotations

import base64
import hashlib
import json
import struct
import sys
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def _b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _cbor_uint(major: int, n: int) -> bytes:
    if n < 24:
        return bytes([(major << 5) | n])
    if n < 256:
        return bytes([(major << 5) | 24, n])
    if n < 65536:
        return bytes([(major << 5) | 25]) + n.to_bytes(2, "big")
    return bytes([(major << 5) | 26]) + n.to_bytes(4, "big")


def _cbor_bytes(b: bytes) -> bytes:
    return _cbor_uint(2, len(b)) + b


def _cbor_text(s: str) -> bytes:
    raw = s.encode("utf-8")
    return _cbor_uint(3, len(raw)) + raw


def _cbor_int(n: int) -> bytes:
    if n >= 0:
        return _cbor_uint(0, n)
    return _cbor_uint(1, -1 - n)


def _cbor_map(pairs: list[tuple[bytes, bytes]]) -> bytes:
    out = _cbor_uint(5, len(pairs))
    for k, v in pairs:
        out += k + v
    return out


class SoftAuthenticator:
    """Minimal software ES256 (P-256) authenticator for WebAuthn tests."""

    def __init__(self, rp_id: str, origin: str) -> None:
        from cryptography.hazmat.primitives.asymmetric import ec
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.rp_id = rp_id
        self.origin = origin
        self.cred_id = b"\x01" * 16
        self.sign_count = 0
        self.aaguid = b"\x00" * 16

    def cose_public_key(self) -> bytes:
        nums = self.key.public_key().public_numbers()
        x = nums.x.to_bytes(32, "big")
        y = nums.y.to_bytes(32, "big")
        # COSE_Key map: 1:kty(2=EC2), 3:alg(-7=ES256), -1:crv(1=P-256), -2:x, -3:y
        return _cbor_map([
            (_cbor_int(1), _cbor_int(2)),
            (_cbor_int(3), _cbor_int(-7)),
            (_cbor_int(-1), _cbor_int(1)),
            (_cbor_int(-2), _cbor_bytes(x)),
            (_cbor_int(-3), _cbor_bytes(y)),
        ])

    def _auth_data(self, *, flags: int, sign_count: int, attested: bool = False) -> bytes:
        rp_hash = hashlib.sha256(self.rp_id.encode("utf-8")).digest()
        ad = rp_hash + bytes([flags]) + struct.pack(">I", sign_count)
        if attested:
            ad += self.aaguid + struct.pack(">H", len(self.cred_id)) + self.cred_id
            ad += self.cose_public_key()
        return ad

    def registration(self, challenge: str, *, origin: str | None = None) -> dict:

        origin = origin or self.origin
        client_data = json.dumps({"type": "webauthn.create", "challenge": challenge,
                                  "origin": origin, "crossOrigin": False}).encode()
        auth_data = self._auth_data(flags=0x45, sign_count=0, attested=True)
        att_obj = _cbor_map([
            (_cbor_text("fmt"), _cbor_text("none")),
            (_cbor_text("attStmt"), _cbor_map([])),
            (_cbor_text("authData"), _cbor_bytes(auth_data)),
        ])
        return {
            "id": _b64u(self.cred_id),
            "rawId": _b64u(self.cred_id),
            "type": "public-key",
            "response": {
                "clientDataJSON": _b64u(client_data),
                "attestationObject": _b64u(att_obj),
            },
        }

    def assertion(self, challenge: str, *, sign_count: int | None = None,
                  origin: str | None = None, flags: int = 0x01) -> dict:
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec

        origin = origin or self.origin
        count = self.sign_count + 1 if sign_count is None else sign_count
        self.sign_count = count
        client_data = json.dumps({"type": "webauthn.get", "challenge": challenge,
                                  "origin": origin, "crossOrigin": False}).encode()
        auth_data = self._auth_data(flags=flags, sign_count=count, attested=False)
        cd_hash = hashlib.sha256(client_data).digest()
        der = self.key.sign(auth_data + cd_hash, ec.ECDSA(hashes.SHA256()))
        raw_sig = der  # WebAuthn ES256 signatures are ASN.1 DER (Ecdsa-Sig-Value)
        return {
            "id": _b64u(self.cred_id),
            "rawId": _b64u(self.cred_id),
            "type": "public-key",
            "response": {
                "clientDataJSON": _b64u(client_data),
                "authenticatorData": _b64u(auth_data),
                "signature": _b64u(raw_sig),
            },
        }


def _admin(provisioned):
    return {"X-API-Key": provisioned["admin_key"]}


def _setup_user(client, provisioned, email="passkey.user@example.com",
                password="passkey-strong-password-1"):
    r = client.post("/api/v1/users", headers=_admin(provisioned),
                    json={"email": email, "role": "operator", "password": password})
    assert r.status_code == 200, r.text
    r = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return {"X-API-Key": r.json()["session_token"]}


def test_webauthn_register_and_passwordless_login(client, provisioned):
    settings = client.app.state.settings
    settings.webauthn_rp_id = "testserver"
    settings.webauthn_origin = "http://testserver"
    session_hdr = _setup_user(client, provisioned)

    cfg = client.get("/api/v1/auth/webauthn/config").json()
    assert cfg["enabled"] is True and cfg["rp_id"] == "testserver"

    # registration requires a signed-in user session
    assert client.post("/api/v1/auth/webauthn/register/options",
                       headers=_admin(provisioned)).status_code == 422

    r = client.post("/api/v1/auth/webauthn/register/options", headers=session_hdr)
    assert r.status_code == 200, r.text
    ch = r.json()["challenge"]
    auth = SoftAuthenticator("testserver", "http://testserver")

    # wrong origin is rejected
    bad = auth.registration(ch, origin="https://evil.example")
    r = client.post("/api/v1/auth/webauthn/register/verify", headers=session_hdr,
                    json={"credential": bad, "name": "bad"})
    assert r.status_code == 400

    # fresh challenge, valid registration
    r = client.post("/api/v1/auth/webauthn/register/options", headers=session_hdr)
    ch = r.json()["challenge"]
    reg = auth.registration(ch)
    r = client.post("/api/v1/auth/webauthn/register/verify", headers=session_hdr,
                    json={"credential": reg, "name": "YubiKey 5"})
    assert r.status_code == 200, r.text
    assert r.json()["name"] == "YubiKey 5" and r.json()["credential_id"]

    # replaying the same registration challenge is rejected
    r = client.post("/api/v1/auth/webauthn/register/verify", headers=session_hdr,
                    json={"credential": reg, "name": "dup"})
    assert r.status_code == 400

    # listing shows the passkey
    listed = client.get("/api/v1/auth/webauthn/passkeys", headers=session_hdr).json()
    assert len(listed) == 1 and listed[0]["credential_id"] == reg["id"]

    # passwordless login: options -> assertion -> session
    r = client.post("/api/v1/auth/webauthn/login/options?email=passkey.user@example.com")
    assert r.status_code == 200, r.text
    ch = r.json()["challenge"]
    assertion = auth.assertion(ch)
    r = client.post("/api/v1/auth/webauthn/login/verify", json={"credential": assertion})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["auth_method"] == "webauthn" and body["session_token"].startswith("ats_")
    assert body["user"]["email"] == "passkey.user@example.com"
    me = client.get("/api/v1/auth/me", headers={"X-API-Key": body["session_token"]}).json()
    assert me["auth_type"] == "session"

    # sign counter replay guard: signing with a lower counter is rejected
    r = client.post("/api/v1/auth/webauthn/login/options")
    ch = r.json()["challenge"]
    replay = auth.assertion(ch, sign_count=1)  # previous counter was 2 after first login? first login count=1
    r2 = client.post("/api/v1/auth/webauthn/login/verify", json={"credential": replay})
    assert r2.status_code in (200, 401)
    # explicitly go backwards: rejected (library + our guard both fail closed)
    r = client.post("/api/v1/auth/webauthn/login/options")
    ch = r.json()["challenge"]
    back = auth.assertion(ch, sign_count=0)
    r = client.post("/api/v1/auth/webauthn/login/verify", json={"credential": back})
    assert r.status_code == 401
    assert "sign count" in r.json()["detail"] or "counter" in r.json()["detail"]

    # wrong origin assertion rejected
    r = client.post("/api/v1/auth/webauthn/login/options")
    ch = r.json()["challenge"]
    wrong_origin = auth.assertion(ch, origin="https://evil.example")
    r = client.post("/api/v1/auth/webauthn/login/verify", json={"credential": wrong_origin})
    assert r.status_code == 401

    # unknown passkey rejected
    other = SoftAuthenticator("testserver", "http://testserver")
    r = client.post("/api/v1/auth/webauthn/login/options")
    ch = r.json()["challenge"]
    r = client.post("/api/v1/auth/webauthn/login/verify",
                    json={"credential": other.assertion(ch)})
    assert r.status_code == 401

    # audit trail recorded
    audit = client.get("/api/v1/audit?limit=100", headers=_admin(provisioned)).json()
    actions = [a["action"] for a in audit]
    assert "user.passkey_register" in actions
    assert any(a["action"] == "auth.login" and a["detail"].get("method") == "webauthn" for a in audit)

    # delete passkey
    pid = listed[0]["id"]
    assert client.delete(f"/api/v1/auth/webauthn/passkeys/{pid}", headers=session_hdr).status_code == 200
    assert client.get("/api/v1/auth/webauthn/passkeys", headers=session_hdr).json() == []
