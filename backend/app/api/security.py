"""Security Centre API — runtime detections, feedback, summary."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.api.common import READ_ROLES, MUTATE_ROLES, audit_record, iso
from backend.app.api.deps import get_auth, get_db, require_role, tenant_uuid
from backend.app.collect.schemas import DetectionFeedbackIn
from backend.app.detect.engine import detection_to_dict
from backend.app.domain import models
from backend.app.domain.enums import DetectionStatus, IncidentStatus, Severity
from backend.app.investigations import service as investigation_service

router = APIRouter(prefix="/api/v1", tags=["security"])


def _get_detection(db: Session, tenant_id: uuid.UUID, ident: str) -> models.Detection:
    try:
        det = db.get(models.Detection, uuid.UUID(ident))
    except ValueError:
        raise HTTPException(status_code=404, detail="detection not found")
    if det is None or det.tenant_id != tenant_id:
        raise HTTPException(status_code=404, detail="detection not found")
    return det


@router.get("/detections/summary", tags=["security"])
def detections_summary(db: Session = Depends(get_db), auth: dict = Depends(get_auth)):
    require_role(auth, allowed=READ_ROLES)
    return investigation_service.detections_summary(db, tenant_uuid(auth))


@router.get("/detections", tags=["security"])
def list_detections(
    severity: str | None = None, status: str | None = None, category: str | None = None,
    rule_id: str | None = None, execution_id: str | None = None,
    limit: int = 100, offset: int = 0,
    db: Session = Depends(get_db), auth: dict = Depends(get_auth),
):
    require_role(auth, allowed=READ_ROLES)
    tenant_id = tenant_uuid(auth)
    q = select(models.Detection).where(models.Detection.tenant_id == tenant_id)
    if severity:
        try:
            q = q.where(models.Detection.severity == Severity(severity))
        except ValueError:
            raise HTTPException(status_code=422, detail=f"invalid severity {severity}")
    if status:
        try:
            q = q.where(models.Detection.status == DetectionStatus(status))
        except ValueError:
            raise HTTPException(status_code=422, detail=f"invalid status {status}")
    if category:
        q = q.where(models.Detection.category == category)
    if rule_id:
        q = q.where(models.Detection.rule_id == rule_id)
    if execution_id:
        try:
            q = q.where(models.Detection.execution_id == uuid.UUID(execution_id))
        except ValueError:
            ex = models.Execution
            sub = db.execute(select(ex.id).where(ex.tenant_id == tenant_id,
                                                  ex.external_id == execution_id)).scalar_one_or_none()
            if sub is None:
                return []
            q = q.where(models.Detection.execution_id == sub)
    rows = db.execute(
        q.order_by(models.Detection.created_at.desc())
        .offset(max(0, offset)).limit(max(1, min(limit, 500)))
    ).scalars().all()
    return [detection_to_dict(d) for d in rows]


@router.get("/detections/{ident}", tags=["security"])
def get_detection(ident: str, db: Session = Depends(get_db), auth: dict = Depends(get_auth)):
    require_role(auth, allowed=READ_ROLES)
    return detection_to_dict(_get_detection(db, tenant_uuid(auth), ident))


@router.post("/detections/{ident}/feedback", tags=["security"])
def detection_feedback(
    ident: str, body: DetectionFeedbackIn, request: Request,
    db: Session = Depends(get_db), auth: dict = Depends(get_auth),
):
    """Operator feedback loop: acknowledged / false_positive / resolved / open.
    Feedback is stored on the detection and audited; false-positive marks are
    the dataset used to tune rules (they never delete the audit trail)."""
    require_role(auth, allowed=MUTATE_ROLES)
    tenant_id = tenant_uuid(auth)
    det = _get_detection(db, tenant_id, ident)
    previous = det.status.value
    det.status = DetectionStatus(body.status)
    det.feedback = {
        **(det.feedback or {}),
        "note": body.note,
        "actor": auth["key_name"],
        "at": models.utcnow().isoformat(),
        "previous_status": previous,
    }
    audit_record(db, auth, "detection.feedback", "detection", str(det.id),
                 {"status": body.status, "previous": previous, "note": body.note})
    db.flush()
    request.app.state.metrics.bump("detection_feedback", 1)
    return detection_to_dict(det)


@router.get("/security/summary", tags=["security"])
def security_summary(db: Session = Depends(get_db), auth: dict = Depends(get_auth)):
    require_role(auth, allowed=READ_ROLES)
    tenant_id = tenant_uuid(auth)
    summary = investigation_service.detections_summary(db, tenant_id)
    open_incidents = db.execute(
        select(models.Incident).where(models.Incident.tenant_id == tenant_id,
                                       models.Incident.status != IncidentStatus.RESOLVED)
    ).scalars().all()
    recent = db.execute(
        select(models.Detection).where(models.Detection.tenant_id == tenant_id)
        .order_by(models.Detection.created_at.desc()).limit(10)
    ).scalars().all()
    return {
        **summary,
        "open_incidents": len(open_incidents),
        "recent": [detection_to_dict(d) for d in recent],
        "generated_at": iso(models.utcnow()),
    }
