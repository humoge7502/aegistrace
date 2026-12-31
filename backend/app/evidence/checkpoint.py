"""Signed chain-head checkpoints — an external-anchoring primitive.

A checkpoint is an in-toto Statement v1 (`…/attestations/chain-checkpoint/v1`) whose
subject digest covers the tenant's current raw-event and audit chain heads, wrapped in
a DSSE envelope signed by the active signing key.

Why: the tenant hash chains prove the log has not been altered *unless* an attacker
can rewrite both rows and the tenant head. By capturing checkpoints periodically and
storing them outside the database (append-only file, WORM bucket, transparency log),
later rewriting of the database becomes detectable: the anchored heads can no longer
match. Capturing and storing the checkpoint is the operator's job (`scripts/
anchor_checkpoints.py` captures into a JSONL file and verifies a sequence offline);
this module produces the signed artefact.
"""

from __future__ import annotations

import hashlib

from sqlalchemy.orm import Session

from backend.app.core.crypto import (
    DSSE_PAYLOAD_TYPE_INTOTO,
    canonical_json,
    dsse_envelope,
    dsse_sign,
)
from backend.app.domain import models

STATEMENT_TYPE = "https://in-toto.io/Statement/v1"
CHECKPOINT_PREDICATE_TYPE = "https://aegistrace.dev/attestations/chain-checkpoint/v1"


def chain_heads(tenant: models.Tenant) -> dict:
    """The anchored state: chain heads and floor anchors for both chains."""
    return {
        "tenant_id": str(tenant.id),
        "event_chain": {
            "seq": int(tenant.event_chain_seq or 0),
            "head": tenant.event_chain_head,
            "floor_seq": int(tenant.event_chain_floor_seq or 0),
            "floor_hash": tenant.event_chain_floor_hash,
        },
        "audit_chain": {
            "seq": int(tenant.audit_chain_seq or 0),
            "head": tenant.audit_chain_head,
            "floor_seq": int(tenant.audit_chain_floor_seq or 0),
            "floor_hash": tenant.audit_chain_floor_hash,
        },
    }


def build_checkpoint(session: Session, tenant: models.Tenant, tenant_name: str,
                     signing_key, key_id: str) -> dict:
    heads = chain_heads(tenant)
    captured_at = models.utcnow().isoformat()
    state_digest = hashlib.sha256(canonical_json(heads)).hexdigest()
    statement = {
        "_type": STATEMENT_TYPE,
        "subject": [{"name": f"chain-head:{tenant_name}", "digest": {"sha256": state_digest}}],
        "predicateType": CHECKPOINT_PREDICATE_TYPE,
        "predicate": {
            **heads,
            "tenant_name": tenant_name,
            "captured_at": captured_at,
            "key_id": key_id,
            "state_digest": "sha256:" + state_digest,
        },
    }
    payload = canonical_json(statement)
    signature = dsse_sign(signing_key, DSSE_PAYLOAD_TYPE_INTOTO, payload)
    envelope = dsse_envelope(DSSE_PAYLOAD_TYPE_INTOTO, payload, signature, key_id)
    return {
        "statement": statement,
        "dsse_envelope": envelope,
        "key_id": key_id,
        "captured_at": captured_at,
        "state_digest": "sha256:" + state_digest,
        "note": "Store this envelope outside the database (append-only / WORM). Verify "
                "offline with: aegistrace-verify dsse <envelope.json> --public-key <pem>",
    }
