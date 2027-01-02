"""T-004: malformed / fuzzed evidence inputs must be rejected safely (never crash).

Exercises the offline verifier (`aegistrace.verify`) with adversarial documents:
wrong shapes, invalid base64, truncated signatures, wrong key types, null bytes,
random mutations of a valid bundle/certificate. The verifier must return
`valid: False` (or raise nothing) — never a 500-style uncaught exception.
"""

from __future__ import annotations

import base64
import copy
import random
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "sdk"))
sys.path.insert(0, str(REPO))

from aegistrace import verify as v  # noqa: E402


def _keypair():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    key = Ed25519PrivateKey.generate()
    pem = key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("ascii")
    return key, pem


def _signed_cert():
    from backend.app.core.crypto import canonical_json, sign_bytes
    key, pem = _keypair()
    stmt = {
        "_type": "https://in-toto.io/Statement/v1",
        "subject": [{"name": "execution:run-1", "digest": {"sha256": "a" * 64}}],
        "predicateType": "https://aegistrace.dev/attestations/execution-trust/v1",
        "predicate": {"trust_state": "TRUSTED"},
    }
    sig = sign_bytes(key, canonical_json(stmt))
    return {"statement": stmt, "signature": sig, "serial": "ATC-1", "status": "ACTIVE",
            "key_id": "k1", "public_key_pem": pem}, key, pem


@pytest.mark.parametrize("payload", [
    None, [], "string", 42, {"statement": None}, {"statement": {}, "signature": "x"},
    {"statement": {"subject": "not-a-list"}, "signature": "AAAA"},
    {"statement": {"subject": [{"digest": None}]}, "signature": "!!!!"},
    {"statement": {}, "signature": base64.b64encode(b"\x00" * 64).decode()},
])
def test_malformed_certificates_are_rejected_not_crashed(payload):
    result = v.verify_certificate_document(payload, "not-a-pem")
    assert isinstance(result, dict) and result["valid"] is False


def test_truncated_and_mutated_certificate_never_valid():
    cert, _key, pem = _signed_cert()
    assert v.verify_certificate_document(cert, pem)["valid"] is True
    mutated = copy.deepcopy(cert)
    mutated["statement"]["predicate"]["trust_state"] = "COMPROMISED"
    assert v.verify_certificate_document(mutated, pem)["valid"] is False
    trunc = copy.deepcopy(cert)
    trunc["signature"] = cert["signature"][:10]
    assert v.verify_certificate_document(trunc, pem)["valid"] is False
    # random byte flip in signature
    raw = bytearray(base64.b64decode(cert["signature"]))
    raw[0] ^= 0xFF
    flip = copy.deepcopy(cert)
    flip["signature"] = base64.b64encode(bytes(raw)).decode()
    assert v.verify_certificate_document(flip, pem)["valid"] is False


@pytest.mark.parametrize("payload", [
    None, [], "x", {}, {"payloadType": "x"}, {"payloadType": "x", "payload": "%%%", "signatures": [{}]},
    {"payloadType": "x", "payload": base64.b64encode(b"\xff\xfe").decode(), "signatures": [{"sig": "AA"}]},
    {"payloadType": "x", "payload": base64.b64encode(b"{}").decode(), "signatures": "notalist"},
    {"payloadType": "x", "payload": base64.b64encode(b"{}").decode(), "signatures": [{"sig": 123}]},
])
def test_malformed_dsse_envelopes_are_rejected(payload):
    _key, pem = _keypair()
    result = v.verify_dsse_envelope(payload, pem)
    assert isinstance(result, dict) and result["valid"] is False


@pytest.mark.parametrize("payload", [
    None, [], "x", {}, {"bundle_sha256": "sha256:" + "0" * 64},
    {"bundle_sha256": "nope", "events": "not-a-list", "attestation": "bad"},
    {"bundle_sha256": "sha256:" + "0" * 64, "events": [None, 1, {"entry_hash": "x"}], "attestation": {}},
])
def test_malformed_bundles_are_rejected(payload):
    result = v.verify_bundle(payload, "not-a-pem")
    assert isinstance(result, dict) and result["valid"] is False


def test_random_mutations_of_valid_bundle_never_raise():
    from backend.app.core.crypto import canonical_json
    key, pem = _keypair()
    core = {
        "bundle_version": "1", "tenant": {"id": "t1", "name": "t"},
        "execution": {"external_id": "run-1", "fingerprint": "sha256:" + "a" * 64,
                      "trust_state": "TRUSTED"},
        "events": [], "certificate": None,
    }
    digest = "sha256:" + __import__("hashlib").sha256(canonical_json(core)).hexdigest()
    from backend.app.core.crypto import sign_bytes
    stmt = {
        "_type": "https://in-toto.io/Statement/v1",
        "subject": [{"name": "evidence:run-1", "digest": {"sha256": digest.removeprefix("sha256:")}}],
        "predicateType": "https://aegistrace.dev/attestations/evidence-bundle/v1",
        "predicate": {"bundle_sha256": digest},
    }
    bundle = {**core, "bundle_sha256": digest,
              "signer": {"key_id": "k1", "public_key_pem": pem},
              "attestation": {"statement": stmt, "signature": sign_bytes(key, canonical_json(stmt))}}
    assert v.verify_bundle(bundle, pem)["valid"] is True

    rng = random.Random(1234)
    for _ in range(200):
        mutated = copy.deepcopy(bundle)
        path = rng.choice(["bundle_sha256", "events", "execution", "attestation", "signer", "tenant"])
        if path == "bundle_sha256":
            mutated["bundle_sha256"] = rng.choice(["", "x", None, 1, "sha256:abc"])
        elif path == "events":
            mutated["events"] = rng.choice([None, [], "x", [None], [{"entry_hash": 1}]])
        elif path == "execution":
            mutated["execution"] = rng.choice([None, {}, {"fingerprint": None}, "x"])
        elif path == "attestation":
            mutated["attestation"] = rng.choice([None, {}, {"statement": None}, {"statement": {}, "signature": "!!"}])
        elif path == "signer":
            mutated["signer"] = rng.choice([None, {}, {"public_key_pem": "not-a-key"}])
        else:
            mutated["tenant"] = rng.choice([None, {}, {"id": 5}])
        try:
            result = v.verify_bundle(mutated, pem)
        except Exception as exc:  # pragma: no cover - the point of the test
            raise AssertionError(f"verifier raised on mutated bundle ({path}): {exc!r}")
        assert isinstance(result, dict)
        if result.get("valid") and path != "signer":
            assert mutated == bundle  # only unmutated (or signer-ignored) bundle may verify
