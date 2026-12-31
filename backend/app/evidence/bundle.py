"""Self-contained evidence bundle export + attestation.

A bundle can be verified offline (no dashboard, no database) with
`aegistrace-verify bundle <file>` using the embedded signer public key, or a
public key obtained out-of-band from the operator's key registry.

Bundle layout:
  {bundle_version, generated_at, tenant, execution, baseline, components,
   events (hash-chained raw records), integrity_events, detections,
   trust_decisions, outputs, certificate, chain, limitations,
   signer: {key_id, algorithm, public_key_pem},
   attestation: {statement (in-toto Statement v1), signature (ed25519 b64), alg, key_id}}

`bundle_sha256` = sha256(canonical_json(bundle without `attestation`/`signer`)).
The attestation statement's subject digest is that bundle_sha256.
"""

from __future__ import annotations

import hashlib
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.core.crypto import canonical_json, sign_bytes
from backend.app.domain import models
from backend.app.domain.enums import NodeKind

BUNDLE_STATEMENT_TYPE = "https://in-toto.io/Statement/v1"
BUNDLE_PREDICATE_TYPE = "https://aegistrace.dev/attestations/evidence-bundle/v1"

LIMITATIONS = [
    "Signatures prove what AegisTrace recorded and issued for this execution; they do not "
    "prove an event was truthful if the client host that produced it was compromised.",
    "Digest pinning at baseline registration is trust-on-first-use unless provisioned through "
    "a governed change process.",
    "Exposure/impact classifications are derived from recorded telemetry and declared dependency edges.",
]


def _iso(dt) -> str | None:
    return dt.isoformat() if dt else None


def _event_dict(raw: models.RawEvent) -> dict:
    from backend.app.evidence.chain import _iso_utc
    return {
        "id": str(raw.id),
        "event_id": raw.event_id,
        "kind": raw.kind.value,
        "execution_external_id": raw.execution_external_id,
        "payload": raw.payload,
        "schema_version": raw.schema_version,
        "event_ts": _iso_utc(raw.event_ts),
        "received_at": _iso_utc(raw.received_at),
        "chain_seq": raw.chain_seq,
        "prev_hash": raw.prev_hash,
        "entry_hash": raw.entry_hash,
    }


def build_evidence_bundle(session: Session, tenant_id: uuid.UUID, execution: models.Execution,
                          tenant_name: str) -> dict:
    settings = get_settings()
    from backend.app.evidence import chain as chain_service
    from backend.app.evidence import keys as key_service

    events = session.execute(
        select(models.RawEvent).where(
            models.RawEvent.tenant_id == tenant_id,
            models.RawEvent.execution_external_id == execution.external_id,
        ).order_by(models.RawEvent.chain_seq.asc(), models.RawEvent.received_at.asc())
    ).scalars().all()

    integrity_events = session.execute(
        select(models.IntegrityEvent).where(
            models.IntegrityEvent.tenant_id == tenant_id,
            models.IntegrityEvent.execution_id == execution.id,
        ).order_by(models.IntegrityEvent.created_at.asc())
    ).scalars().all()
    detections = session.execute(
        select(models.Detection).where(
            models.Detection.tenant_id == tenant_id,
            models.Detection.execution_id == execution.id,
        ).order_by(models.Detection.created_at.asc())
    ).scalars().all()
    decisions = session.execute(
        select(models.TrustDecision).where(
            models.TrustDecision.tenant_id == tenant_id,
            models.TrustDecision.subject_kind == NodeKind.EXECUTION,
            models.TrustDecision.subject_id == execution.id,
        ).order_by(models.TrustDecision.created_at.asc())
    ).scalars().all()
    outputs = session.execute(
        select(models.Output).where(
            models.Output.tenant_id == tenant_id,
            models.Output.execution_id == execution.id)
    ).scalars().all()
    cert = session.execute(
        select(models.Certificate).where(
            models.Certificate.tenant_id == tenant_id,
            models.Certificate.execution_id == execution.id,
        ).order_by(models.Certificate.issued_at.desc())
    ).scalars().first()
    baseline = session.get(models.Baseline, execution.baseline_id) if execution.baseline_id else None
    chain_status = chain_service.verify_event_chain(session, tenant_id)

    core = {
        "bundle_version": "1",
        "generated_at": models.utcnow().isoformat(),
        "tenant": {"id": str(tenant_id), "name": tenant_name},
        "execution": {
            "id": str(execution.id), "external_id": execution.external_id,
            "agent_ref": execution.agent_ref, "agent_version": execution.agent_version,
            "status": execution.status.value, "trust_state": execution.trust_state.value,
            "fingerprint": execution.fingerprint,
            "started_at": _iso(execution.started_at), "finished_at": _iso(execution.finished_at),
            "environment": execution.environment, "project": execution.project,
            "trace_id": execution.trace_id, "parent_external_id": execution.parent_external_id,
            "meta": execution.meta or {},
            "steps": execution.steps or [],
        },
        "baseline": ({"id": str(baseline.id), "agent_ref": baseline.agent_ref,
                      "mode": baseline.mode.value, "environment": baseline.environment,
                      "doc": baseline.doc} if baseline else None),
        "events": [_event_dict(r) for r in events],
        "integrity_events": [{
            "id": str(e.id), "kind": e.kind.value, "severity": e.severity.value,
            "title": e.title, "expected": e.expected, "observed": e.observed,
            "evidence": e.evidence, "created_at": _iso(e.created_at),
        } for e in integrity_events],
        "detections": [{
            "id": str(d.id), "rule_id": d.rule_id, "rule_version": d.rule_version,
            "category": d.category, "title": d.title, "severity": d.severity.value,
            "confidence": d.confidence, "basis": d.basis.value, "evidence": d.evidence,
            "status": d.status.value, "created_at": _iso(d.created_at),
        } for d in detections],
        "trust_decisions": [{
            "state": d.state.value, "reason": d.reason, "evidence": d.evidence,
            "decided_by": d.decided_by, "created_at": _iso(d.created_at),
        } for d in decisions],
        "outputs": [{
            "id": str(o.id), "external_id": o.external_id, "digest": o.digest,
            "trust_state": o.trust_state.value, "quarantined": o.quarantined,
            "created_at": _iso(o.created_at),
        } for o in outputs],
        "certificate": ({
            "serial": cert.serial, "statement": cert.statement, "signature": cert.signature,
            "alg": cert.alg, "key_id": cert.key_id, "status": cert.status.value,
            "revoked_reason": cert.revoked_reason, "issued_at": _iso(cert.issued_at),
        } if cert else None),
        "chain": {
            "verified_at_export": chain_status.get("valid"),
            "head_seq": chain_status.get("head_seq"),
            "head_hash": chain_status.get("head_hash"),
            "events_included": len(events),
        },
        "limitations": list(LIMITATIONS),
    }

    bundle_sha256 = "sha256:" + hashlib.sha256(canonical_json(core)).hexdigest()
    key, key_id = key_service.get_active_signer(session, settings)
    statement = {
        "_type": BUNDLE_STATEMENT_TYPE,
        "subject": [{
            "name": f"evidence:{execution.external_id}",
            "digest": {"sha256": bundle_sha256.removeprefix("sha256:")},
        }],
        "predicateType": BUNDLE_PREDICATE_TYPE,
        "predicate": {
            "bundle_sha256": bundle_sha256,
            "execution_external_id": execution.external_id,
            "execution_fingerprint": execution.fingerprint,
            "execution_trust_state": execution.trust_state.value,
            "generated_at": core["generated_at"],
            "event_count": len(events),
            "key_id": key_id,
        },
    }
    signature = sign_bytes(key, canonical_json(statement))
    key_row = key_service.active_key_row(session)
    from backend.app.core.crypto import DSSE_PAYLOAD_TYPE_INTOTO, dsse_envelope, dsse_sign
    stmt_bytes = canonical_json(statement)
    return {
        **core,
        "bundle_sha256": bundle_sha256,
        "signer": {
            "key_id": key_id,
            "algorithm": "ed25519",
            "public_key_pem": key_row.public_pem if key_row else None,
        },
        "attestation": {
            "statement_type": BUNDLE_STATEMENT_TYPE,
            "predicate_type": BUNDLE_PREDICATE_TYPE,
            "statement": statement,
            "signature": signature,
            "alg": "ed25519",
            "key_id": key_id,
            "dsse": dsse_envelope(DSSE_PAYLOAD_TYPE_INTOTO, stmt_bytes,
                                  dsse_sign(key, DSSE_PAYLOAD_TYPE_INTOTO, stmt_bytes), key_id),
        },
    }
