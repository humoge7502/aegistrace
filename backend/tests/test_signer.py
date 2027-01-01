"""Card 005: pluggable signer interface, PEM-injected signer, external adapter boundary."""

from __future__ import annotations

import base64
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from backend.app.core.crypto import (  # noqa: E402
    dsse_sign,
    dsse_verify,
    public_key_pem,
    sign_bytes,
    verify_bytes,
)
from backend.app.evidence import signer as signer_mod  # noqa: E402


def _pem_pair():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    key = Ed25519PrivateKey.generate()
    pem = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("ascii")
    return key, pem


def test_local_signer_roundtrip():
    from backend.app.core.config import Settings
    settings = Settings(signing_key_path=Path("/tmp/unused-local-signer.pem"))
    settings.signer_mode = "local"
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        settings.signing_key_path = Path(td) / "k.pem"
        s = signer_mod.build_signer(settings)
        assert isinstance(s, signer_mod.Signer)
        payload = b"hello-aegistrace"
        sig = sign_bytes(s, payload)
        assert verify_bytes(public_key_pem(s), payload, sig)
        assert not verify_bytes(public_key_pem(s), payload + b"x", sig)
        ds = dsse_sign(s, "application/vnd.in-toto+json", payload)
        assert dsse_verify(public_key_pem(s), "application/vnd.in-toto+json", payload, ds)


def test_pem_injected_signer_roundtrip_and_validation():
    key, pem = _pem_pair()
    s = signer_mod.PemEd25519Signer.from_pem(pem, key_id="injected-1")
    payload = b"injected-payload"
    assert verify_bytes(public_key_pem(s), payload, sign_bytes(s, payload))
    assert public_key_pem(key) == public_key_pem(s)

    from backend.app.core.config import Settings
    settings = Settings()
    settings.signer_mode = "pem"
    settings.signer_key_pem = pem
    settings.key_id = "injected-1"
    signed = signer_mod.build_signer(settings)
    assert verify_bytes(public_key_pem(key), payload, sign_bytes(signed, payload))

    settings.signer_mode = "external"
    with pytest.raises(signer_mod.SignerConfigError):
        settings.signer_key_pem = None
        signer_mod.build_signer(settings)
    settings.signer_mode = "bogus"
    settings.signer_key_pem = pem
    with pytest.raises(signer_mod.SignerConfigError):
        signer_mod.build_signer(settings)


def test_external_key_signer_adapter_boundary():
    key, _pem = _pem_pair()
    calls: list[bytes] = []

    def hsm_sign(payload: bytes) -> bytes:
        calls.append(payload)
        return key.sign(payload)

    ext = signer_mod.make_external_signer(
        key_id="kms-prod-1", public_key_pem=public_key_pem(key), sign_fn=hsm_sign)
    payload = b"kms-envelope"
    sig = ext.sign(payload)
    assert calls == [payload]
    assert verify_bytes(public_key_pem(key), payload, base64.b64encode(sig).decode("ascii"))
    assert ext.public_key_pem() == public_key_pem(key)

    # malformed signature length is rejected (fail closed)
    bad = signer_mod.make_external_signer(key_id="kms-bad",
                                          public_key_pem=public_key_pem(key),
                                          sign_fn=lambda _p: b"short")
    with pytest.raises(ValueError):
        bad.sign(payload)

    # non-Ed25519 public key is rejected at construction
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    ec_pem = ec.generate_private_key(ec.SECP256R1()).public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo)
    with pytest.raises(ValueError):
        signer_mod.make_external_signer(key_id="k", public_key_pem=ec_pem, sign_fn=lambda p: p)


def test_injected_pem_signer_registers_and_signs_end_to_end(test_env, monkeypatch):
    """Boot the app with AEGISTRACE_SIGNER_MODE=pem + injected PEM and verify a certificate."""
    key, pem = _pem_pair()
    monkeypatch.setenv("AEGISTRACE_SIGNER_MODE", "pem")
    monkeypatch.setenv("AEGISTRACE_SIGNER_KEY_PEM", pem)
    monkeypatch.setenv("AEGISTRACE_KEY_ID", "pem-test-key")
    from backend.app.core.config import get_settings
    get_settings.cache_clear()
    from fastapi.testclient import TestClient
    from backend.app.main import create_app
    from backend.app.domain import models
    from backend.app.core.security import generate_api_key, hash_api_key, key_prefix

    app = create_app()
    with TestClient(app) as c:
        assert app.state.key_id == "pem-test-key"
        admin = generate_api_key()
        with app.state.session_factory() as db:
            t = models.Tenant(name="pem-tenant", plan="enterprise", settings={})
            db.add(t)
            db.flush()
            db.add(models.ApiKey(tenant_id=t.id, name="admin",
                                 key_hash=hash_api_key(admin), prefix=key_prefix(admin),
                                 role=models.Role.ADMIN))
            db.add(models.Policy(tenant_id=t.id, name="default", rules={}, is_default=True))
            db.commit()
        hdr = {"X-API-Key": admin}
        # public key endpoint exposes the injected key's public PEM
        keys = c.get("/api/v1/keys/public").json()["keys"]
        assert any(k["key_id"] == "pem-test-key" and k["public_key_pem"] == public_key_pem(key).decode()
                   for k in keys)
        # issue a certificate through the normal pipeline and verify it with the injected public key
        r = c.post("/api/v1/baselines", headers=hdr, json={
            "agent_ref": "a", "mode": "sequence",
            "steps": [{"seq": 1, "kind": "model", "target": "m1"}],
            "allowed": {"model": ["m1"]},
        })
        assert r.status_code == 200, r.text
        r = c.post("/api/v1/events/batch", headers=hdr, json={"events": [
            {"kind": "execution.started", "execution_external_id": "run-pem-1",
             "payload": {"agent_ref": "a"}},
            {"kind": "step.ended", "execution_external_id": "run-pem-1",
             "payload": {"seq": 1, "kind": "model", "target": "m1", "digest": "sha256:" + "a" * 64}},
            {"kind": "execution.finished", "execution_external_id": "run-pem-1", "payload": {}},
        ]})
        assert r.status_code == 200, r.text
        certs = c.get("/api/v1/certificates", headers=hdr).json()
        assert certs and certs[0]["key_id"] == "pem-test-key"
        v = c.post(f"/api/v1/certificates/{certs[0]['serial']}/verify", headers=hdr).json()
        assert v["valid"] is True, v

