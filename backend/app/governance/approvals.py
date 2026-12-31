"""Two-person approval workflow for high-risk administrative actions.

When a tenant has `require_approvals` enabled (org setting, falling back to
`AEGISTRACE_REQUIRE_APPROVALS`), guarded endpoints do not execute immediately:

1. First call (no `approval_id`): a `PendingAction` is recorded with the canonical
   payload hash and the caller's key, an audit row `approval.request` is written,
   and the API answers **202** with the `approval_id`.
2. A *different* admin key approves (or rejects) it via
   `POST /api/v1/approvals/{id}/decide`. The requester's own key cannot decide.
3. The caller repeats the original request with `approval_id=<id>`. The guard
   verifies kind + payload hash + APPROVED status, marks the request CONSUMED
   (exactly once), writes `approval.consume`, and lets the action proceed.

The approval binds to the exact payload: changing any parameter requires a new
request. Nothing here replaces authentication; it adds a second-human check.
"""

from __future__ import annotations

import hashlib
import uuid

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.crypto import canonical_json
from backend.app.domain import models
from backend.app.domain.enums import ApprovalStatus

ALLOWED_KINDS = {
    "execution.erase",
    "key.revoke",
    "key.rotate",
    "signing_key.revoke",
    "signing_key.rotate",
    "policy.update",
    "retention.run",
    "user.mfa_reset",
}


def payload_hash(payload: dict) -> str:
    return "sha256:" + hashlib.sha256(canonical_json(payload or {})).hexdigest()


def requires_approvals(tenant: models.Tenant | None, settings) -> bool:
    if tenant is not None:
        configured = (tenant.settings or {}).get("require_approvals")
        if configured is not None:
            return bool(configured)
    return bool(getattr(settings, "require_approvals", False))


def action_dict(a: models.PendingAction) -> dict:
    return {
        "id": str(a.id),
        "kind": a.kind,
        "payload": a.payload,
        "payload_hash": a.payload_hash,
        "reason": a.reason,
        "status": a.status.value,
        "requested_by": a.requested_by,
        "decided_by": a.decided_by,
        "decision_note": a.decision_note,
        "created_at": a.created_at.isoformat() if a.created_at else None,
        "decided_at": a.decided_at.isoformat() if a.decided_at else None,
        "consumed_at": a.consumed_at.isoformat() if a.consumed_at else None,
    }


def _audit(db: Session, auth: dict, action: str, obj_id: str, detail: dict) -> None:
    from backend.app.api.common import audit_record
    audit_record(db, auth, action, "pending_action", obj_id, detail)


def create_request(db: Session, auth: dict, kind: str, payload: dict,
                   reason: str = "") -> models.PendingAction:
    if kind not in ALLOWED_KINDS:
        raise HTTPException(status_code=422, detail=f"unknown approval kind: {kind}")
    h = payload_hash(payload)
    existing = db.execute(
        select(models.PendingAction).where(
            models.PendingAction.tenant_id == auth["tenant_id"],
            models.PendingAction.kind == kind,
            models.PendingAction.payload_hash == h,
            models.PendingAction.status == ApprovalStatus.PENDING,
        )
    ).scalars().first()
    if existing is not None:
        return existing
    requester_ref = auth.get("key_id") or auth.get("user_id")
    action = models.PendingAction(
        tenant_id=auth["tenant_id"], kind=kind, payload=payload or {},
        payload_hash=h, reason=reason or "",
        requested_by=auth["key_name"],
        requested_by_key_id=uuid.UUID(str(requester_ref)) if requester_ref else None,
        status=ApprovalStatus.PENDING,
    )
    db.add(action)
    db.flush()
    _audit(db, auth, "approval.request", str(action.id),
           {"kind": kind, "payload_hash": h, "reason": reason or ""})
    return action


def decide(db: Session, auth: dict, tenant_id: uuid.UUID, ident: str, approve: bool,
           note: str = "") -> models.PendingAction:
    try:
        action = db.get(models.PendingAction, uuid.UUID(ident))
    except ValueError:
        raise HTTPException(status_code=404, detail="approval request not found")
    if action is None or action.tenant_id != tenant_id:
        raise HTTPException(status_code=404, detail="approval request not found")
    if action.status != ApprovalStatus.PENDING:
        raise HTTPException(status_code=422, detail=f"approval request is already {action.status.value}")
    decider_ref = str(auth.get("key_id") or auth.get("user_id") or "")
    if action.requested_by_key_id is not None and str(action.requested_by_key_id) == decider_ref:
        raise HTTPException(status_code=422,
                            detail="requester cannot decide their own approval request")
    action.status = ApprovalStatus.APPROVED if approve else ApprovalStatus.REJECTED
    action.decided_by = auth["key_name"]
    action.decided_by_key_id = auth.get("key_id")
    action.decision_note = note or ""
    action.decided_at = models.utcnow()
    db.flush()
    _audit(db, auth, "approval.decide", str(action.id),
           {"kind": action.kind, "decision": action.status.value, "note": note or ""})
    return action


def guard(db: Session, auth: dict, request, kind: str, payload: dict,
          approval_id: str | None = None, reason: str = "") -> None:
    """Enforce two-person approval for a high-risk action.

    Returns normally when the action may proceed. Raises HTTP 202 when approval
    is required (after committing the pending request), or 4xx for invalid /
    mismatched / already-consumed approvals.
    """
    tenant = db.get(models.Tenant, auth["tenant_id"])
    settings = request.app.state.settings
    if not requires_approvals(tenant, settings):
        return
    h = payload_hash(payload)
    if approval_id:
        try:
            action = db.get(models.PendingAction, uuid.UUID(approval_id))
        except ValueError:
            raise HTTPException(status_code=422, detail="invalid approval_id")
        if action is None or action.tenant_id != auth["tenant_id"]:
            raise HTTPException(status_code=422, detail="approval request not found")
        if action.kind != kind:
            raise HTTPException(status_code=422,
                                detail=f"approval kind mismatch (expected {kind}, got {action.kind})")
        if action.status == ApprovalStatus.CONSUMED:
            raise HTTPException(status_code=422, detail="approval already consumed")
        if action.status != ApprovalStatus.APPROVED:
            raise HTTPException(status_code=422,
                                detail=f"approval is {action.status.value}, not approved")
        if action.payload_hash != h:
            raise HTTPException(status_code=422,
                                detail="approval payload does not match this request")
        action.status = ApprovalStatus.CONSUMED
        action.consumed_at = models.utcnow()
        _audit(db, auth, "approval.consume", str(action.id), {"kind": kind, "payload_hash": h})
        db.flush()
        return

    action = create_request(db, auth, kind, payload, reason)
    # commit before raising so the pending request survives this request's rollback
    db.commit()
    raise HTTPException(status_code=202, detail={
        "approval_required": True,
        "approval_id": str(action.id),
        "kind": kind,
        "payload_hash": h,
        "status": action.status.value,
        "message": "two-person approval required: have a different admin key decide this "
                   "request, then repeat the call with ?approval_id=<id>",
    })
