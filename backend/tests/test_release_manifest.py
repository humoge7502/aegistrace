"""Release manifest signing (DSSE over in-toto Statement) is verifiable offline."""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def test_release_manifest_is_signed_and_verifiable():
    from aegistrace.verify import verify_dsse_envelope
    from backend.app.core.crypto import canonical_json, generate_private_key, public_key_pem
    from scripts import sign_release

    manifest = sign_release.build_manifest("0.3.0-test")
    assert manifest["commit"] and len(manifest["commit"]) == 40
    assert manifest["artefacts"], "expected committed release artefacts"
    assert all(a["sha256"].startswith("sha256:") and a["bytes"] > 0 for a in manifest["artefacts"])

    key = generate_private_key()
    statement, envelope = sign_release.sign_manifest(manifest, key, "release-test-key")
    res = verify_dsse_envelope(envelope, public_key_pem(key))
    assert res["valid"] is True, res
    payload = json.loads(res["payload"])
    assert payload == statement
    assert payload["_type"] == "https://in-toto.io/Statement/v1"
    assert payload["predicateType"] == "https://aegistrace.dev/attestations/release-manifest/v1"
    expected = hashlib.sha256(canonical_json(manifest)).hexdigest()
    assert payload["subject"][0]["digest"]["sha256"] == expected
    assert payload["predicate"]["manifest_sha256"] == "sha256:" + expected

    # tampering with the manifest after signing breaks the subject binding
    tampered = dict(manifest, version="9.9.9")
    assert hashlib.sha256(canonical_json(tampered)).hexdigest() != expected
