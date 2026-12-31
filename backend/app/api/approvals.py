"""Approvals API — two-person approval queue for high-risk admin actions."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.api.deps import get_auth, get_db, require_role, tenant_uuid
from backend.app.domain import models
from backend.app.domain.enums import ApprovalStatus, Role
from backend.app.governance import approvals as approval_service

router = APIRouter(prefix="/api/v1", tags=["approvals"])


class ApprovalRequestIn(BaseModel):
    kind: str = Field(min_length=1, max_length=60)
    payload: dict = Field(default_factory=dict)
    reason: str = Field(default="", max_length=2000)


class ApprovalDecisionIn(BaseModel):
    approve: bool
    note: str = Field(default="", max_length=2000)


@router.post("/approvals", tags=["approvals"])
def request_approval(body: ApprovalRequestIn, db: Session = Depends(get_db),
                     auth: dict = Depends(get_auth)):
    require_role(auth, minimum=Role.ADMIN)
    action = approval_service.create_request(db, auth, body.kind, body.payload, body.reason)
    db.commit()
    return approval_service.action_dict(action)


@router.get("/approvals", tags=["approvals"])
def list_approvals(status: str | None = None, db: Session = Depends(get_db),
                   auth: dict = Depends(get_auth)):
    require_role(auth, minimum=Role.ADMIN)
    stmt = select(models.PendingAction).where(
        models.PendingAction.tenant_id == tenant_uuid(auth))
    if status:
        try:
            wanted = ApprovalStatus(status)
        except ValueError:
            raise HTTPException(status_code=422,
                                detail=f"status must be one of {[s.value for s in ApprovalStatus]}")
        stmt = stmt.where(models.PendingAction.status == wanted)
    rows = db.execute(stmt.order_by(models.PendingAction.created_at.desc()).limit(200)).scalars().all()
    return [approval_service.action_dict(a) for a in rows]


@router.get("/approvals/{ident}", tags=["approvals"])
def get_approval(ident: str, db: Session = Depends(get_db), auth: dict = Depends(get_auth)):
    require_role(auth, minimum=Role.ADMIN)
    try:
        action = db.get(models.PendingAction, uuid.UUID(ident))
    except ValueError:
        raise HTTPException(status_code=404, detail="approval request not found")
    if action is None or action.tenant_id != tenant_uuid(auth):
        raise HTTPException(status_code=404, detail="approval request not found")
    return approval_service.action_dict(action)


@router.post("/approvals/{ident}/decide", tags=["approvals"])
def decide_approval(ident: str, body: ApprovalDecisionIn, db: Session = Depends(get_db),
                    auth: dict = Depends(get_auth)):
    require_role(auth, minimum=Role.ADMIN)
    action = approval_service.decide(db, auth, tenant_uuid(auth), ident,
                                     approve=body.approve, note=body.note)
    db.flush()
    return approval_service.action_dict(action)
