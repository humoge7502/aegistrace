"""Investigation service — deterministic, evidence-grounded case management."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.domain import models
from backend.app.domain.enums import DetectionStatus, InvestigationStatus, Severity
from backend.app.impact import service as impact


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None


def note_dict(n: models.InvestigationNote) -> dict:
    return {"id": str(n.id), "author": n.author, "body": n.body, "created_at": _iso(n.created_at)}


def investigation_dict(inv: models.Investigation, notes: list[models.InvestigationNote] | None = None,
                       include_report: bool = False) -> dict:
    d = {
        "id": str(inv.id), "title": inv.title, "description": inv.description,
        "severity": inv.severity.value, "status": inv.status.value,
        "root_component_id": str(inv.root_component_id) if inv.root_component_id else None,
        "created_by": inv.created_by, "created_at": _iso(inv.created_at),
        "updated_at": _iso(inv.updated_at), "resolved_at": _iso(inv.resolved_at),
        "notes_count": len(notes) if notes is not None else None,
    }
    if include_report:
        d["report"] = inv.report or {}
        ai_summary = inv.ai_summary
        if ai_summary:
            ai_summary = dict(ai_summary)
            stored_at = (ai_summary.get("evidence_refs") or {}).get("report_generated_at")
            current_at = (inv.report or {}).get("generated_at")
            if ai_summary.get("stale") is True or (
                stored_at and current_at and stored_at != current_at
            ):
                ai_summary["stale"] = True
        d["ai_summary"] = ai_summary
    return d


def mark_ai_summary_stale(inv: models.Investigation) -> None:
    """Flag an existing AI summary stale after the evidence or deterministic report changed."""
    ai = getattr(inv, "ai_summary", None)
    if not ai or ai.get("stale") is True:
        return
    updated = dict(ai)
    updated["stale"] = True
    inv.ai_summary = updated


def create_investigation(session: Session, tenant_id: uuid.UUID, *, title: str, description: str,
                         severity: str, root_component: models.Component | None,
                         created_by: str) -> models.Investigation:
    inv = models.Investigation(
        tenant_id=tenant_id, title=title, description=description,
        severity=Severity(severity), status=InvestigationStatus.OPEN,
        root_component_id=root_component.id if root_component else None,
        created_by=created_by,
    )
    session.add(inv)
    session.flush()
    return inv


def add_note(session: Session, tenant_id: uuid.UUID, inv: models.Investigation,
             author: str, body: str) -> models.InvestigationNote:
    note = models.InvestigationNote(tenant_id=tenant_id, investigation_id=inv.id,
                                    author=author, body=body)
    session.add(note)
    mark_ai_summary_stale(inv)
    inv.updated_at = models.utcnow()
    session.flush()
    return note


def timeline(session: Session, tenant_id: uuid.UUID, inv: models.Investigation) -> list[dict]:
    events: list[dict] = []
    notes = session.execute(
        select(models.InvestigationNote).where(
            models.InvestigationNote.tenant_id == tenant_id,
            models.InvestigationNote.investigation_id == inv.id)
        .order_by(models.InvestigationNote.created_at.asc())
    ).scalars().all()
    for n in notes:
        events.append({"type": "note", "ts": _iso(n.created_at), "author": n.author,
                       "summary": n.body[:400], "ref": str(n.id)})

    execution_ids: list[uuid.UUID] = []
    if inv.root_component_id:
        comp = session.get(models.Component, inv.root_component_id)
        if comp is not None and comp.tenant_id == tenant_id:
            blast = impact.blast_radius(session, tenant_id, comp)
            execution_ids = [uuid.UUID(e["execution_id"]) for e in blast["executions"]]
            for e in blast["executions"]:
                events.append({"type": "exposure", "ts": e.get("started_at"),
                               "summary": f"Execution {e['external_id']} ({e['exposure']} exposure): {e['basis']}",
                               "ref": e["execution_id"]})
            for o in blast["outputs"]:
                events.append({"type": "output", "ts": None,
                               "summary": f"Output {o['external_id']} exposure={o['exposure']} "
                                          f"trust={o['trust_state']} quarantined={o['quarantined']}",
                               "ref": o["output_id"]})
            for c in blast["certificates"]:
                if c["status"] != "ACTIVE":
                    events.append({"type": "certificate", "ts": c.get("issued_at"),
                                   "summary": f"Certificate {c['serial']} {c['status']}: {c.get('revoked_reason') or ''}",
                                   "ref": c["serial"]})
    det_stmt = select(models.Detection).where(models.Detection.tenant_id == tenant_id)
    if execution_ids:
        det_stmt = det_stmt.where(models.Detection.execution_id.in_(execution_ids))
    dets = session.execute(det_stmt.order_by(models.Detection.created_at.asc()).limit(200)).scalars().all()
    for d in dets:
        events.append({"type": "detection", "ts": _iso(d.created_at),
                       "summary": f"[{d.severity.value}] {d.rule_id} {d.title} "
                                  f"(confidence {d.confidence:.2f}, {d.basis.value}, status {d.status.value})",
                       "ref": str(d.id), "rule_id": d.rule_id})

    if inv.root_component_id:
        incidents = session.execute(
            select(models.Incident).where(
                models.Incident.tenant_id == tenant_id,
                models.Incident.root_component_id == inv.root_component_id)
        ).scalars().all()
        for i in incidents:
            events.append({"type": "incident", "ts": _iso(i.created_at),
                           "summary": f"Incident {i.severity.value}/{i.status.value}: {i.title}",
                           "ref": str(i.id)})
    events.sort(key=lambda e: e.get("ts") or "")
    return events


def build_report(session: Session, tenant_id: uuid.UUID, inv: models.Investigation) -> dict:
    """Deterministic incident report built from stored evidence only (no invention)."""
    events = timeline(session, tenant_id, inv)
    notes = [e for e in events if e["type"] == "note"]
    detections = [e for e in events if e["type"] == "detection"]
    blast = None
    if inv.root_component_id:
        comp = session.get(models.Component, inv.root_component_id)
        if comp is not None and comp.tenant_id == tenant_id:
            blast = impact.blast_radius(session, tenant_id, comp)

    report = {
        "report_version": "1",
        "generated_at": models.utcnow().isoformat(),
        "investigation": {
            "id": str(inv.id), "title": inv.title, "status": inv.status.value,
            "severity": inv.severity.value, "created_by": inv.created_by,
            "description": inv.description,
        },
        "summary": {
            "detections": len(detections),
            "notes": len(notes),
            "confirmed_executions": blast["confirmed_executions"] if blast else None,
            "possible_executions": blast["possible_executions"] if blast else None,
            "affected_outputs": len(blast["outputs"]) if blast else None,
            "certificates": len(blast["certificates"]) if blast else None,
        },
        "blast_radius": blast,
        "timeline": events,
        "remediation": blast["remediation"] if blast else [
            "Review the linked detections and executions, contain affected components, and re-run affected workloads."
        ],
        "limitations": [
            "This report is generated deterministically from stored telemetry; it does not infer facts not present in the data.",
            "Exposure classification follows the rules in docs/architecture/architecture.md (observed edge vs declared dependency).",
            "A compromised client host can withhold or fabricate telemetry (see docs/security/threat-model.md).",
        ],
    }
    mark_ai_summary_stale(inv)
    inv.report = report
    inv.updated_at = models.utcnow()
    session.flush()
    return report


def detections_summary(session: Session, tenant_id: uuid.UUID) -> dict:
    rows = session.execute(
        select(models.Detection).where(models.Detection.tenant_id == tenant_id)
    ).scalars().all()
    by_severity: dict[str, int] = {}
    by_status: dict[str, int] = {}
    by_category: dict[str, int] = {}
    for d in rows:
        by_severity[d.severity.value] = by_severity.get(d.severity.value, 0) + 1
        by_status[d.status.value] = by_status.get(d.status.value, 0) + 1
        by_category[d.category] = by_category.get(d.category, 0) + 1
    open_det = sum(1 for d in rows if d.status == DetectionStatus.OPEN)
    return {"total": len(rows), "open": open_det, "by_severity": by_severity,
            "by_status": by_status, "by_category": by_category}
