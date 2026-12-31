"""Shared API helpers: serializers, tenant-scoped lookups, role sets."""

from __future__ import annotations

import uuid

from fastapi import HTTPException
from sqlalchemy.orm import Session

from backend.app.domain import models
from backend.app.domain.enums import Role
from backend.app.evidence import chain as chain_service
from backend.app.graph import service as graph

# explicit role sets — agent keys are ingest-only, viewer keys are read-only
READ_ROLES = {Role.ADMIN, Role.OPERATOR, Role.VIEWER}
INGEST_ROLES = {Role.ADMIN, Role.OPERATOR, Role.AGENT}
MUTATE_ROLES = {Role.ADMIN, Role.OPERATOR}


def iso(dt) -> str | None:
    return dt.isoformat() if dt else None


def execution_dict(ex: models.Execution, include_steps: bool = True) -> dict:
    d = {
        "id": str(ex.id),
        "external_id": ex.external_id,
        "agent_ref": ex.agent_ref,
        "agent_version": ex.agent_version,
        "environment": ex.environment,
        "project": ex.project,
        "trace_id": ex.trace_id,
        "parent_external_id": ex.parent_external_id,
        "status": ex.status.value,
        "trust_state": ex.trust_state.value,
        "fingerprint": ex.fingerprint,
        "baseline_id": str(ex.baseline_id) if ex.baseline_id else None,
        "started_at": iso(ex.started_at),
        "finished_at": iso(ex.finished_at),
        "meta": ex.meta or {},
    }
    if include_steps:
        d["steps"] = ex.steps or []
    return d


def component_dict(c: models.Component) -> dict:
    return {
        "id": str(c.id), "kind": c.kind.value, "name": c.name, "version": c.version,
        "digest_expected": c.digest_expected, "digest_observed": c.digest_observed,
        "trust_state": c.trust_state.value, "state_reason": c.state_reason,
        "state_updated_at": iso(c.state_updated_at), "meta": c.meta or {},
    }


def integrity_event_dict(e: models.IntegrityEvent) -> dict:
    return {
        "id": str(e.id), "execution_id": str(e.execution_id) if e.execution_id else None,
        "kind": e.kind.value, "severity": e.severity.value, "title": e.title,
        "expected": e.expected, "observed": e.observed, "evidence": e.evidence,
        "created_at": iso(e.created_at),
    }


def output_dict(o: models.Output) -> dict:
    return {
        "id": str(o.id), "execution_id": str(o.execution_id), "external_id": o.external_id,
        "kind": o.kind, "digest": o.digest, "trust_state": o.trust_state.value,
        "quarantined": o.quarantined, "created_at": iso(o.created_at),
    }


def incident_dict(i: models.Incident) -> dict:
    return {
        "id": str(i.id), "title": i.title, "severity": i.severity.value,
        "status": i.status.value,
        "root_component_id": str(i.root_component_id) if i.root_component_id else None,
        "description": i.description, "evidence": i.evidence,
        "created_at": iso(i.created_at), "resolved_at": iso(i.resolved_at),
    }


def certificate_dict(c: models.Certificate, include_statement: bool = False) -> dict:
    d = {
        "id": str(c.id), "serial": c.serial, "execution_id": str(c.execution_id),
        "status": c.status.value, "alg": c.alg, "key_id": c.key_id,
        "signature": c.signature, "revoked_reason": c.revoked_reason,
        "issued_at": iso(c.issued_at),
    }
    if include_statement:
        d["statement"] = c.statement
        from backend.app.certs import service as cert_service
        env = cert_service.dsse_envelope_for(c)
        if env is not None:
            d["dsse_envelope"] = env
    return d


def audit_record(db: Session, auth: dict | None, action: str, obj_kind: str, obj_id: str,
                 detail: dict | None = None, actor: str | None = None) -> models.AuditLog:
    """Hash-chained audit entry (uses the caller's transaction)."""
    return chain_service.append_audit(
        db, auth["tenant_id"] if auth else None,
        actor=actor or (auth["key_name"] if auth else "system"),
        action=action, object_kind=obj_kind, object_id=str(obj_id), detail=detail or {},
    )


def get_execution(db: Session, tenant_id: uuid.UUID, ident: str) -> models.Execution:
    ex = None
    try:
        ex = db.get(models.Execution, uuid.UUID(ident))
    except ValueError:
        pass
    if ex is None or ex.tenant_id != tenant_id:
        ex = graph.get_execution_by_external(db, tenant_id, ident)
    if ex is None or ex.tenant_id != tenant_id:
        raise HTTPException(status_code=404, detail="execution not found")
    return ex


def get_component(db: Session, tenant_id: uuid.UUID, ident: str) -> models.Component:
    try:
        comp = db.get(models.Component, uuid.UUID(ident))
    except ValueError:
        raise HTTPException(status_code=400, detail="invalid component id")
    if comp is None or comp.tenant_id != tenant_id:
        raise HTTPException(status_code=404, detail="component not found")
    return comp


def get_output(db: Session, tenant_id: uuid.UUID, ident: str) -> models.Output:
    try:
        out = db.get(models.Output, uuid.UUID(ident))
    except ValueError:
        out = None
    if out is None or out.tenant_id != tenant_id:
        row = db.query(models.Output).filter(
            models.Output.tenant_id == tenant_id, models.Output.external_id == ident
        ).first() if out is None else None
        if row is not None:
            return row
        raise HTTPException(status_code=404, detail="output not found")
    return out
