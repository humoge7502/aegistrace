"""AI Trust Certificates — issue, verify, revoke (ADR-004).

Payload layout (in-toto Statement v1):
{
  "_type": "https://in-toto.io/Statement/v1",
  "subject": [{"name": "execution:<external_id>", "digest": {"sha256": "<fingerprint>"}}],
  "predicateType": "https://aegistrace.dev/attestations/execution-trust/v1",
  "predicate": {...trust evidence...}
}
Signed with Ed25519 over canonical JSON. Verification = signature + revocation
status + subject digest match against the current execution fingerprint.
"""

from __future__ import annotations

import secrets
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.crypto import (
    DSSE_PAYLOAD_TYPE_INTOTO,
    canonical_json,
    dsse_envelope,
    dsse_sign,
    dsse_verify,
    sign_bytes,
    verify_bytes,
)
from backend.app.core.security import redact_strings
from backend.app.domain import models
from backend.app.domain.enums import CertStatus, TrustState

STATEMENT_TYPE = "https://in-toto.io/Statement/v1"
PREDICATE_TYPE = "https://aegistrace.dev/attestations/execution-trust/v1"


class VerificationResult:
    def __init__(self, valid: bool, reason: str, certificate: models.Certificate | None) -> None:
        self.valid = valid
        self.reason = reason
        self.certificate = certificate


def build_statement(
    execution: models.Execution,
    trust_state: TrustState,
    reason: str,
    evidence: dict,
    tenant_name: str,
) -> dict:
    steps = sorted(execution.steps, key=lambda s: s.get("seq", 0))
    components = [
        {"kind": s.get("kind"), "target": s.get("target"), "digest": s.get("digest")}
        for s in steps
    ]
    return {
        "_type": STATEMENT_TYPE,
        "subject": [{"name": f"execution:{execution.external_id}",
                     "digest": {"sha256": (execution.fingerprint or "").removeprefix("sha256:")}}],
        "predicateType": PREDICATE_TYPE,
        "predicate": redact_strings({
            "tenant": tenant_name,
            "agent_ref": execution.agent_ref,
            "agent_version": execution.agent_version,
            "trust_state": trust_state.value,
            "decision_reason": reason,
            "status": execution.status.value,
            "components": components,
            "fingerprint": execution.fingerprint,
            "evidence": evidence,
            "issued_at": models.utcnow().isoformat(),
        }),
    }


def issue_certificate(
    session: Session,
    tenant_id: uuid.UUID,
    execution: models.Execution,
    trust_state: TrustState,
    reason: str,
    evidence: dict,
    signing_key,
    key_id: str,
    tenant_name: str,
) -> models.Certificate:
    statement = build_statement(execution, trust_state, reason, evidence, tenant_name)
    statement_bytes = canonical_json(statement)
    signature = sign_bytes(signing_key, statement_bytes)
    # second, DSSE-flavoured signature (PAE) stored alongside; used for DSSE envelopes
    dsse_sig = dsse_sign(signing_key, DSSE_PAYLOAD_TYPE_INTOTO, statement_bytes)
    cert = models.Certificate(
        tenant_id=tenant_id,
        execution_id=execution.id,
        serial="ATC-" + secrets.token_hex(8),
        statement=statement,
        signature=signature,
        dsse_signature=dsse_sig,
        alg="ed25519",
        key_id=key_id,
        status=CertStatus.ACTIVE,
    )
    session.add(cert)
    session.flush()
    from backend.app.core.usage import bump_usage
    bump_usage(session, tenant_id, certificates_issued=1)
    return cert


def verify_statement(statement: dict, signature_b64: str, public_pem: bytes,
                     status: str = "ACTIVE", execution_fingerprint: str | None = None) -> VerificationResult:
    """Stateless verification core: signature + (optional) status + subject match.
    Used by the API endpoint and by AttackBench's forgery fixture."""
    if not verify_bytes(public_pem, canonical_json(statement), signature_b64):
        return VerificationResult(False, "signature verification FAILED (forged or tampered)", None)
    if status != "ACTIVE":
        return VerificationResult(False, f"certificate status {status}", None)
    subject_digest = (statement["subject"][0]["digest"].get("sha256") or "").removeprefix("sha256:")
    if execution_fingerprint is not None:
        fp = execution_fingerprint.removeprefix("sha256:")
        if not subject_digest or subject_digest != fp:
            return VerificationResult(False, "subject digest no longer matches execution fingerprint", None)
    return VerificationResult(True, "signature valid, certificate active, subject matches", None)


def verify_certificate(session: Session, tenant_id: uuid.UUID, serial: str,
                       public_pem: bytes | None = None) -> VerificationResult:
    """Verify a stored certificate.

    The public key is resolved from the signing-key registry by the certificate's
    `key_id` (rotation-safe). A revoked signing key invalidates everything it
    signed. `public_pem` is only a fallback for certificates issued before the
    registry existed."""
    cert = session.execute(
        select(models.Certificate).where(
            models.Certificate.tenant_id == tenant_id, models.Certificate.serial == serial)
    ).scalar_one_or_none()
    if cert is None:
        return VerificationResult(False, "certificate not found", None)

    execution = session.get(models.Execution, cert.execution_id)
    if execution is None:
        return VerificationResult(False, "referenced execution missing", cert)

    from backend.app.domain.enums import KeyStatus
    key_row = session.get(models.SigningKey, cert.key_id)
    if key_row is not None:
        if key_row.status == KeyStatus.REVOKED:
            return VerificationResult(
                False, f"signing key {cert.key_id} REVOKED: {key_row.revoked_reason}", cert)
        verify_pem = key_row.public_pem.encode("ascii")
    elif public_pem is not None:
        verify_pem = public_pem
    else:
        return VerificationResult(False, f"unknown signing key {cert.key_id}", cert)

    result = verify_statement(
        cert.statement, cert.signature, verify_pem,
        status=cert.status.value,
        execution_fingerprint=execution.fingerprint,
    )
    if result.valid and cert.dsse_signature:
        if not dsse_verify(verify_pem, DSSE_PAYLOAD_TYPE_INTOTO,
                           canonical_json(cert.statement), cert.dsse_signature):
            result.valid = False
            result.reason = "DSSE signature verification FAILED (forged or tampered)"
    if not result.valid and cert.status == CertStatus.REVOKED:
        return VerificationResult(False, f"certificate REVOKED: {cert.revoked_reason}", cert)
    result.certificate = cert
    return result


def dsse_envelope_for(cert: models.Certificate) -> dict | None:
    """DSSE envelope for a stored certificate (payloadType application/vnd.in-toto+json).

    Returns None for certificates issued before the DSSE signature was recorded."""
    if not cert.dsse_signature:
        return None
    return dsse_envelope(DSSE_PAYLOAD_TYPE_INTOTO, canonical_json(cert.statement),
                         cert.dsse_signature, cert.key_id)
