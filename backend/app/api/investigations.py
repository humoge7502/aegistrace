"""Investigation workspace API — cases, notes, timeline, report."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.api.common import MUTATE_ROLES, READ_ROLES, audit_record
from backend.app.api.deps import ai_summary_rate_ok, get_auth, get_db, require_role, tenant_uuid
from backend.app.collect.schemas import (
    InvestigationCreateIn,
    InvestigationNoteIn,
    InvestigationUpdateIn,
)
from backend.app.domain import models
from backend.app.domain.enums import InvestigationStatus, Severity
from backend.app.investigations import ai as inv_ai
from backend.app.investigations import service as inv_service

router = APIRouter(prefix="/api/v1", tags=["investigations"])


def _get_inv(db: Session, tenant_id: uuid.UUID, ident: str) -> models.Investigation:
    try:
        inv = db.get(models.Investigation, uuid.UUID(ident))
    except ValueError:
        raise HTTPException(status_code=404, detail="investigation not found")
    if inv is None or inv.tenant_id != tenant_id:
        raise HTTPException(status_code=404, detail="investigation not found")
    return inv


def _notes(db: Session, tenant_id: uuid.UUID, inv_id: uuid.UUID) -> list[models.InvestigationNote]:
    return list(db.execute(
        select(models.InvestigationNote).where(
            models.InvestigationNote.tenant_id == tenant_id,
            models.InvestigationNote.investigation_id == inv_id,
        ).order_by(models.InvestigationNote.created_at.asc())
    ).scalars().all())


def _detail(db: Session, inv: models.Investigation, include_report: bool = True) -> dict:
    notes = _notes(db, inv.tenant_id, inv.id)
    d = inv_service.investigation_dict(inv, notes=notes, include_report=include_report)
    d["notes"] = [inv_service.note_dict(n) for n in notes]
    return d


@router.post("/investigations", tags=["investigations"])
def create_investigation(body: InvestigationCreateIn, db: Session = Depends(get_db),
                         auth: dict = Depends(get_auth)):
    require_role(auth, allowed=MUTATE_ROLES)
    tenant_id = tenant_uuid(auth)
    root = None
    if body.root_component_id:
        try:
            root = db.get(models.Component, uuid.UUID(body.root_component_id))
        except ValueError:
            raise HTTPException(status_code=400, detail="invalid root_component_id")
        if root is None or root.tenant_id != tenant_id:
            raise HTTPException(status_code=404, detail="root component not found")
    inv = inv_service.create_investigation(
        db, tenant_id, title=body.title, description=body.description,
        severity=body.severity, root_component=root, created_by=auth["key_name"],
    )
    audit_record(db, auth, "investigation.create", "investigation", str(inv.id),
                 {"title": inv.title, "root_component_id": body.root_component_id})
    db.flush()
    return _detail(db, inv, include_report=False)


@router.get("/investigations", tags=["investigations"])
def list_investigations(db: Session = Depends(get_db), auth: dict = Depends(get_auth)):
    require_role(auth, allowed=READ_ROLES)
    tenant_id = tenant_uuid(auth)
    rows = db.execute(
        select(models.Investigation).where(models.Investigation.tenant_id == tenant_id)
        .order_by(models.Investigation.created_at.desc())
    ).scalars().all()
    return [inv_service.investigation_dict(i, notes=_notes(db, tenant_id, i.id)) for i in rows]


@router.get("/investigations/{ident}", tags=["investigations"])
def get_investigation(ident: str, db: Session = Depends(get_db), auth: dict = Depends(get_auth)):
    require_role(auth, allowed=READ_ROLES)
    tenant_id = tenant_uuid(auth)
    inv = _get_inv(db, tenant_id, ident)
    return _detail(db, inv, include_report=True)


@router.patch("/investigations/{ident}", tags=["investigations"])
def update_investigation(ident: str, body: InvestigationUpdateIn, db: Session = Depends(get_db),
                         auth: dict = Depends(get_auth)):
    require_role(auth, allowed=MUTATE_ROLES)
    tenant_id = tenant_uuid(auth)
    inv = _get_inv(db, tenant_id, ident)
    changes: dict = {}
    if body.status is not None:
        new_status = InvestigationStatus(body.status)
        inv.status = new_status
        changes["status"] = new_status.value
        if new_status == InvestigationStatus.RESOLVED:
            inv.resolved_at = models.utcnow()
    if body.severity is not None:
        inv.severity = Severity(body.severity)
        changes["severity"] = body.severity
    if body.description is not None:
        inv.description = body.description
        changes["description"] = "updated"
    if changes:
        inv_service.mark_ai_summary_stale(inv)
    inv.updated_at = models.utcnow()
    audit_record(db, auth, "investigation.update", "investigation", str(inv.id), changes)
    db.flush()
    return _detail(db, inv, include_report=False)


@router.post("/investigations/{ident}/notes", tags=["investigations"])
def add_note(ident: str, body: InvestigationNoteIn, db: Session = Depends(get_db),
             auth: dict = Depends(get_auth)):
    require_role(auth, allowed=MUTATE_ROLES)
    tenant_id = tenant_uuid(auth)
    inv = _get_inv(db, tenant_id, ident)
    note = inv_service.add_note(db, tenant_id, inv, auth["key_name"], body.body)
    audit_record(db, auth, "investigation.note", "investigation", str(inv.id),
                 {"note_id": str(note.id)})
    db.flush()
    return inv_service.note_dict(note)


@router.get("/investigations/{ident}/timeline", tags=["investigations"])
def investigation_timeline(ident: str, db: Session = Depends(get_db),
                           auth: dict = Depends(get_auth)):
    require_role(auth, allowed=READ_ROLES)
    tenant_id = tenant_uuid(auth)
    inv = _get_inv(db, tenant_id, ident)
    return {"investigation_id": str(inv.id),
            "timeline": inv_service.timeline(db, tenant_id, inv)}


@router.post("/investigations/{ident}/report", tags=["investigations"])
def build_report(ident: str, db: Session = Depends(get_db), auth: dict = Depends(get_auth)):
    require_role(auth, allowed=READ_ROLES)
    tenant_id = tenant_uuid(auth)
    inv = _get_inv(db, tenant_id, ident)
    report = inv_service.build_report(db, tenant_id, inv)
    audit_record(db, auth, "investigation.report", "investigation", str(inv.id),
                 {"generated_at": report["generated_at"]})
    db.flush()
    return report


@router.post("/investigations/{ident}/ai-summary", tags=["investigations"])
def ai_summary(ident: str, request: Request, db: Session = Depends(get_db),
               auth: dict = Depends(get_auth)):
    """Optional AI-generated interpretation of the stored deterministic report.

    Requires an explicitly configured OpenAI-compatible provider
    (`AEGISTRACE_AI_SUMMARY_ENDPOINT` / `AEGISTRACE_AI_SUMMARY_API_KEY`); returns 409
    otherwise. The output is labelled `ai_generated: true` and is interpretation, not
    evidence. Only the tenant's own report view is sent to the model."""
    require_role(auth, allowed=MUTATE_ROLES)
    tenant_id = tenant_uuid(auth)
    if not ai_summary_rate_ok(request, str(tenant_id)):
        raise HTTPException(status_code=429,
                            detail="AI summary rate limit exceeded; try again shortly")
    inv = _get_inv(db, tenant_id, ident)
    # Always summarise the current evidence: never reuse a cached report snapshot (Layer-12
    # stale-context bug — notes/detections added after a report was stored were invisible).
    report = inv_service.build_report(db, tenant_id, inv)
    try:
        result = inv_ai.summarize_with_provider(request.app.state.settings, report)
    except inv_ai.AiSummaryNotConfigured as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except inv_ai.AiSummaryProviderError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    inv.ai_summary = result
    inv.updated_at = models.utcnow()
    audit_record(db, auth, "investigation.ai_summary", "investigation", str(inv.id),
                 {"model": result["model"], "ai_generated": True})
    db.flush()
    return result
