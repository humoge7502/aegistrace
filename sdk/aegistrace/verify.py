"""Independent verification for AegisTrace certificates and evidence bundles.

Works fully offline: no backend, database or dashboard is required. The only
dependency is `cryptography` (Ed25519), available via `pip install "aegistrace[verify]"`.

CLI:
    aegistrace-verify certificate cert.json --public-key operator.pub.pem [--fingerprint sha256:...]
    aegistrace-verify bundle bundle.json [--public-key operator.pub.pem]

Exit code 0 = valid, 1 = invalid, 2 = usage/IO error.

Trust note: passing `--public-key` (obtained out-of-band from the operator's key
registry) is stronger than relying on the key embedded in a bundle. Signatures
prove what the signer recorded, not that a compromised client host told the truth.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import sys
from pathlib import Path

GENESIS = "genesis"


def canonical_json(obj: object) -> bytes:
    """Must match backend.app.core.crypto.canonical_json exactly (compact, sorted)."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _load_public_key(public_pem):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    if isinstance(public_pem, str):
        public_pem = public_pem.encode("ascii")
    key = serialization.load_pem_public_key(public_pem)
    if not isinstance(key, Ed25519PublicKey):
        raise ValueError("public key is not Ed25519")
    return key


def verify_signature(statement: dict, signature_b64: str, public_pem) -> tuple[bool, str]:
    """Verify an Ed25519 signature over canonical JSON of `statement`."""
    from cryptography.exceptions import InvalidSignature
    try:
        pub = _load_public_key(public_pem)
        pub.verify(base64.b64decode(signature_b64), canonical_json(statement))
        return True, "signature valid"
    except InvalidSignature:
        return False, "signature verification FAILED (forged or tampered)"
    except Exception as exc:  # noqa: BLE001 - malformed inputs are a verification failure
        return False, f"verification error: {type(exc).__name__}: {exc}"


def verify_certificate_document(cert: dict, public_pem=None,
                                execution_fingerprint: str | None = None) -> dict:
    """Verify an AI Trust Certificate document (in-toto Statement + signature)."""
    checks: dict = {}
    if not isinstance(cert, dict):
        return {"valid": False, "reason": "certificate document must be a JSON object", "checks": {}}
    # accept either a bare certificate or an API envelope carrying one
    if "statement" not in cert and isinstance(cert.get("certificate"), dict):
        cert = cert["certificate"]
    stmt = cert.get("statement")
    sig = cert.get("signature")
    if not isinstance(stmt, dict) or not sig:
        return {"valid": False, "reason": "not a certificate document (missing statement/signature)",
                "checks": {}}
    pem = public_pem or cert.get("public_key_pem")
    if pem is None:
        return {"valid": False,
                "reason": "no public key supplied — pass --public-key (fetch from /api/v1/keys/public)",
                "checks": {}}
    ok, reason = verify_signature(stmt, sig, pem)
    checks["signature_valid"] = ok
    if cert.get("status") is not None:
        checks["status_active"] = cert.get("status") == "ACTIVE"
    if execution_fingerprint:
        subject = (((stmt.get("subject") or [{}])[0]).get("digest") or {}).get("sha256") or ""
        fp = execution_fingerprint.removeprefix("sha256:")
        checks["subject_matches_fingerprint"] = bool(subject) and subject == fp
    valid = all(checks.values())
    return {"valid": valid, "reason": reason if valid else "one or more checks failed",
            "checks": checks, "serial": cert.get("serial"), "key_id": cert.get("key_id"),
            "predicate_type": stmt.get("predicateType")}


def _event_fields(tenant_id: str | None, ev: dict) -> dict:
    fields = {
        "tenant_id": tenant_id,
        "chain_seq": ev.get("chain_seq"),
        "event_id": ev.get("event_id"),
        "kind": ev.get("kind"),
        "execution_external_id": ev.get("execution_external_id"),
        "payload": ev.get("payload"),
        "schema_version": ev.get("schema_version"),
        "event_ts": ev.get("event_ts"),
        "received_at": ev.get("received_at"),
    }
    return fields


def _chain_hash(prev_hash: str, fields: dict) -> str:
    return "sha256:" + hashlib.sha256((prev_hash + "\n").encode("utf-8")
                                      + canonical_json(fields)).hexdigest()


def verify_bundle(bundle: dict, public_pem=None) -> dict:
    """Verify an evidence bundle offline.

    Checks: bundle hash, attestation signature + subject, each event's chain
    hash recomputation, certificate subject/signature. Global chain continuity
    (across all tenant events) is verifiable online via /api/v1/evidence/chain/verify;
    the bundle's signed `chain.verified_at_export` reports it at export time."""
    checks: dict = {}
    errors: list[str] = []
    if not isinstance(bundle, dict):
        return {"valid": False, "reason": "bundle must be a JSON object", "checks": {}}

    core = {k: v for k, v in bundle.items() if k not in ("attestation", "signer", "bundle_sha256")}
    computed = "sha256:" + hashlib.sha256(canonical_json(core)).hexdigest()
    checks["bundle_sha256_matches"] = computed == bundle.get("bundle_sha256")

    att = bundle.get("attestation") or {}
    stmt = att.get("statement") or {}
    sig = att.get("signature") or ""
    pem = public_pem or (bundle.get("signer") or {}).get("public_key_pem")
    if pem is None:
        checks["attestation_signature_valid"] = False
        errors.append("no public key available for the bundle attestation")
    else:
        ok, reason = verify_signature(stmt, sig, pem)
        checks["attestation_signature_valid"] = ok
        if not ok:
            errors.append(reason)

    subject = (((stmt.get("subject") or [{}])[0]).get("digest") or {}).get("sha256")
    checks["attestation_subject_matches_bundle"] = subject == computed.removeprefix("sha256:")
    predicate = stmt.get("predicate") or {}
    checks["attestation_bundle_hash_matches"] = predicate.get("bundle_sha256") == computed

    tenant_id = (bundle.get("tenant") or {}).get("id")
    events = bundle.get("events") or []
    bad = 0
    for ev in events:
        if not isinstance(ev, dict) or ev.get("entry_hash") is None:
            bad += 1
            continue
        recomputed = _chain_hash(ev.get("prev_hash") or GENESIS, _event_fields(tenant_id, ev))
        if recomputed != ev.get("entry_hash"):
            bad += 1
    checks["event_hashes_valid"] = bad == 0
    if bad:
        errors.append(f"{bad} of {len(events)} event(s) failed hash recomputation")

    cert = bundle.get("certificate")
    if isinstance(cert, dict):
        cstmt = cert.get("statement") or {}
        csubj = (((cstmt.get("subject") or [{}])[0]).get("digest") or {}).get("sha256")
        fp = ((bundle.get("execution") or {}).get("fingerprint") or "").removeprefix("sha256:")
        checks["certificate_subject_matches_execution"] = bool(csubj) and csubj == fp
        signer_key_id = (bundle.get("signer") or {}).get("key_id")
        if cert.get("key_id") == signer_key_id and pem is not None:
            ok, reason = verify_signature(cstmt, cert.get("signature") or "", pem)
            checks["certificate_signature_valid"] = ok
            if not ok:
                errors.append(f"certificate: {reason}")
        else:
            # signed by a different (possibly rotated) key: verify with that key supplied out-of-band
            checks["certificate_signature_valid"] = None
    valid = all(v is True for v in checks.values() if v is not None)
    return {
        "valid": valid,
        "checks": checks,
        "errors": errors,
        "bundle_sha256": computed,
        "execution_external_id": (bundle.get("execution") or {}).get("external_id"),
        "trust_state": (bundle.get("execution") or {}).get("trust_state"),
        "note": "Bundle validity proves AegisTrace signed this evidence; it does not prove a "
                "compromised client host reported truthfully.",
    }


def _read_json(path: str) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="aegistrace-verify",
        description="Independently verify AegisTrace certificates and evidence bundles offline.",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    p_cert = sub.add_parser("certificate", help="verify a certificate JSON document")
    p_cert.add_argument("file")
    p_cert.add_argument("--public-key", help="PEM public key file (from /api/v1/keys/public)")
    p_cert.add_argument("--fingerprint", help="expected execution fingerprint (sha256:...)")
    p_bundle = sub.add_parser("bundle", help="verify an evidence bundle JSON file")
    p_bundle.add_argument("file")
    p_bundle.add_argument("--public-key", help="PEM public key file (stronger than embedded key)")
    args = parser.parse_args(argv)

    try:
        data = _read_json(args.file)
        pem = Path(args.public_key).read_text(encoding="utf-8") if args.public_key else None
    except (OSError, json.JSONDecodeError) as exc:
        print(json.dumps({"valid": False, "reason": f"cannot read input: {exc}"}, indent=2))
        return 2

    if args.command == "certificate":
        result = verify_certificate_document(data, pem, args.fingerprint)
    else:
        result = verify_bundle(data, pem)
    print(json.dumps(result, indent=2))
    return 0 if result.get("valid") else 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
