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
        raise TypeError("public key is not Ed25519")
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


def dsse_pae(payload_type: str, payload: bytes) -> bytes:
    return (b"DSSEv1 " + str(len(payload_type)).encode("ascii") + b" " + payload_type.encode("utf-8")
            + b" " + str(len(payload)).encode("ascii") + b" " + payload)


def verify_dsse_envelope(envelope: dict, public_pem) -> dict:
    """Verify a DSSE envelope (payloadType + base64 payload + signatures) offline.

    Returns {"valid", "checks", "payload", "payload_type", "reason"}. Signature is
    verified over PAE(payloadType, payload) per the DSSE spec. `payload` (decoded
    UTF-8 text) is returned so callers can parse the in-toto statement inside."""
    checks: dict = {}
    if not isinstance(envelope, dict):
        return {"valid": False, "reason": "envelope must be a JSON object", "checks": {}}
    ptype = envelope.get("payloadType")
    payload_b64 = envelope.get("payload")
    sigs = envelope.get("signatures")
    if not isinstance(ptype, str) or not ptype or not isinstance(payload_b64, str) or not sigs:
        return {"valid": False, "reason": "not a DSSE envelope (missing payloadType/payload/signatures)",
                "checks": {}}
    try:
        payload = base64.b64decode(payload_b64, validate=True)
    except Exception:  # noqa: BLE001 - malformed input is a verification failure
        return {"valid": False, "reason": "envelope payload is not valid base64", "checks": {}}
    pae = dsse_pae(ptype, payload)
    from cryptography.exceptions import InvalidSignature
    valid_sig = False
    reason = "no valid signature"
    try:
        pub = _load_public_key(public_pem)
    except Exception as exc:  # noqa: BLE001
        return {"valid": False, "reason": f"bad public key: {type(exc).__name__}", "checks": {}}
    for entry in sigs:
        sig_b64 = entry.get("sig") if isinstance(entry, dict) else None
        if not isinstance(sig_b64, str):
            continue
        try:
            pub.verify(base64.b64decode(sig_b64), pae)
            valid_sig = True
            reason = "signature valid"
            break
        except InvalidSignature:
            continue
        except Exception:  # noqa: BLE001, S112 - malformed sig = verification failure
            continue
    checks["dsse_signature_valid"] = valid_sig
    try:
        payload_text = payload.decode("utf-8")
    except UnicodeDecodeError:
        payload_text = None
        checks["payload_utf8"] = False
    return {
        "valid": bool(valid_sig) and payload_text is not None,
        "reason": reason,
        "checks": checks,
        "payloadType": ptype,
        "payload": payload_text,
        "keyids": [e.get("keyid") for e in sigs if isinstance(e, dict)],
    }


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
    # DSSE envelope, when the document carries one (PAE signature over the statement)
    env = cert.get("dsse_envelope")
    if isinstance(env, dict):
        dres = verify_dsse_envelope(env, pem)
        checks["dsse_signature_valid"] = bool(dres["valid"])
        try:
            if json.loads(dres.get("payload") or "null") != stmt:
                checks["dsse_payload_matches_statement"] = False
        except json.JSONDecodeError:
            checks["dsse_payload_matches_statement"] = False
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

    att = bundle.get("attestation")
    if not isinstance(att, dict):
        att = {}
    stmt = att.get("statement")
    if not isinstance(stmt, dict):
        stmt = {}
    sig = att.get("signature") or ""
    signer = bundle.get("signer")
    if not isinstance(signer, dict):
        signer = {}
    pem = public_pem or signer.get("public_key_pem")
    if pem is None:
        checks["attestation_signature_valid"] = False
        errors.append("no public key available for the bundle attestation")
    else:
        ok, reason = verify_signature(stmt, sig, pem)
        checks["attestation_signature_valid"] = ok
        if not ok:
            errors.append(reason)

    dsse = att.get("dsse")
    if isinstance(dsse, dict) and pem is not None:
        dres = verify_dsse_envelope(dsse, pem)
        checks["attestation_dsse_signature_valid"] = bool(dres["valid"])
        try:
            checks["attestation_dsse_payload_matches_statement"] = (
                json.loads(dres.get("payload") or "null") == stmt)
        except json.JSONDecodeError:
            checks["attestation_dsse_payload_matches_statement"] = False

    subject = (((stmt.get("subject") or [{}])[0]).get("digest") or {}).get("sha256")
    checks["attestation_subject_matches_bundle"] = subject == computed.removeprefix("sha256:")
    predicate = stmt.get("predicate") or {}
    checks["attestation_bundle_hash_matches"] = (
        isinstance(predicate, dict) and predicate.get("bundle_sha256") == computed)

    tenant = bundle.get("tenant")
    tenant_id = tenant.get("id") if isinstance(tenant, dict) else None
    events = bundle.get("events")
    if not isinstance(events, list):
        checks["events_shape_valid"] = False
        events = []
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
        cstmt = cert.get("statement")
        if not isinstance(cstmt, dict):
            cstmt = {}
        csubj = (((cstmt.get("subject") or [{}])[0]).get("digest") or {}).get("sha256")
        execution = bundle.get("execution")
        if not isinstance(execution, dict):
            execution = {}
        fp = (execution.get("fingerprint") or "").removeprefix("sha256:")
        checks["certificate_subject_matches_execution"] = bool(csubj) and csubj == fp
        signer_key_id = signer.get("key_id")
        if cert.get("key_id") == signer_key_id and pem is not None:
            ok, reason = verify_signature(cstmt, cert.get("signature") or "", pem)
            checks["certificate_signature_valid"] = ok
            if not ok:
                errors.append(f"certificate: {reason}")
        else:
            # signed by a different (possibly rotated) key: verify with that key supplied out-of-band
            checks["certificate_signature_valid"] = None
    valid = all(v is True for v in checks.values() if v is not None)
    execution = bundle.get("execution")
    if not isinstance(execution, dict):
        execution = {}
    return {
        "valid": valid,
        "checks": checks,
        "errors": errors,
        "bundle_sha256": computed,
        "execution_external_id": execution.get("external_id"),
        "trust_state": execution.get("trust_state"),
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
    p_dsse = sub.add_parser("dsse", help="verify a DSSE envelope JSON file (e.g. a release manifest)")
    p_dsse.add_argument("file")
    p_dsse.add_argument("--public-key", required=True, help="PEM public key file")
    args = parser.parse_args(argv)

    try:
        data = _read_json(args.file)
        pem = Path(args.public_key).read_text(encoding="utf-8") if args.public_key else None
    except (OSError, json.JSONDecodeError) as exc:
        print(json.dumps({"valid": False, "reason": f"cannot read input: {exc}"}, indent=2))
        return 2

    if args.command == "certificate":
        result = verify_certificate_document(data, pem, args.fingerprint)
    elif args.command == "dsse":
        result = verify_dsse_envelope(data, pem)
    else:
        result = verify_bundle(data, pem)
    print(json.dumps(result, indent=2))
    return 0 if result.get("valid") else 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
