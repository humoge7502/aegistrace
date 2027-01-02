"""Administration API — API-key lifecycle, org settings, usage, entitlements,
retention, erasure."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.api.common import READ_ROLES, audit_record, get_execution, iso
from backend.app.api.deps import get_auth, get_db, require_role, tenant_uuid
from backend.app.collect.schemas import OrgSettingsIn
from backend.app.core import entitlements, usage
from backend.app.core.config import get_settings
from backend.app.core.security import generate_api_key, hash_api_key, key_prefix
from backend.app.domain import models
from backend.app.domain.enums import Role
from backend.app.governance import approvals as approval_service
from backend.app.maintenance import retention as retention_service

router = APIRouter(prefix="/api/v1", tags=["admin"])


def _key_dict(row: models.ApiKey) -> dict:
    return {
        "id": str(row.id), "name": row.name, "prefix": row.prefix, "role": row.role.value,
        "description": row.description, "created_at": iso(row.created_at),
        "revoked_at": iso(row.revoked_at), "expires_at": iso(row.expires_at),
        "last_used_at": iso(row.last_used_at),
        "rotated_from_id": str(row.rotated_from_id) if row.rotated_from_id else None,
        "active": row.revoked_at is None and (
            row.expires_at is None or row.expires_at > models.utcnow()),
    }


def _active_admin_count(db: Session, tenant_id: uuid.UUID) -> int:
    from sqlalchemy import func
    now = models.utcnow()
    return int(db.execute(
        select(func.count()).select_from(models.ApiKey).where(
            models.ApiKey.tenant_id == tenant_id,
            models.ApiKey.role == Role.ADMIN,
            models.ApiKey.revoked_at.is_(None),
            (models.ApiKey.expires_at.is_(None)) | (models.ApiKey.expires_at > now),
        )
    ).scalar_one() or 0)


@router.get("/auth/keys", tags=["admin"])
def list_api_keys(db: Session = Depends(get_db), auth: dict = Depends(get_auth)):
    require_role(auth, minimum=Role.ADMIN)
    rows = db.execute(
        select(models.ApiKey).where(models.ApiKey.tenant_id == tenant_uuid(auth))
        .order_by(models.ApiKey.created_at.desc())
    ).scalars().all()
    return [_key_dict(r) for r in rows]


@router.post("/auth/keys/{ident}/revoke", tags=["admin"])
def revoke_api_key(ident: str, request: Request, approval_id: str | None = None,
                   reason: str = "", db: Session = Depends(get_db),
                   auth: dict = Depends(get_auth)):
    require_role(auth, minimum=Role.ADMIN)
    tenant_id = tenant_uuid(auth)
    try:
        row = db.get(models.ApiKey, uuid.UUID(ident))
    except ValueError:
        raise HTTPException(status_code=400, detail="invalid key id")
    if row is None or row.tenant_id != tenant_id:
        raise HTTPException(status_code=404, detail="api key not found")
    if row.revoked_at is not None:
        return _key_dict(row)
    if row.role == Role.ADMIN and _active_admin_count(db, tenant_id) <= 1:
        raise HTTPException(status_code=422, detail="cannot revoke the last active admin key")
    approval_service.guard(db, auth, request, "key.revoke", {"key_id": str(row.id)},
                           approval_id=approval_id, reason=reason)
    row.revoked_at = models.utcnow()
    audit_record(db, auth, "auth.key.revoke", "api_key", str(row.id),
                 {"name": row.name, "reason": reason})
    db.flush()
    return _key_dict(row)


@router.post("/auth/keys/{ident}/rotate", tags=["admin"])
def rotate_api_key(ident: str, request: Request, approval_id: str | None = None,
                   db: Session = Depends(get_db), auth: dict = Depends(get_auth)):
    require_role(auth, minimum=Role.ADMIN)
    tenant_id = tenant_uuid(auth)
    try:
        row = db.get(models.ApiKey, uuid.UUID(ident))
    except ValueError:
        raise HTTPException(status_code=400, detail="invalid key id")
    if row is None or row.tenant_id != tenant_id:
        raise HTTPException(status_code=404, detail="api key not found")
    if row.revoked_at is not None:
        raise HTTPException(status_code=422, detail="key is already revoked")
    approval_service.guard(db, auth, request, "key.rotate", {"key_id": str(row.id)},
                           approval_id=approval_id)
    tenant = db.get(models.Tenant, tenant_id)
    from sqlalchemy import func
    active_keys = int(db.execute(
        select(func.count()).select_from(models.ApiKey).where(
            models.ApiKey.tenant_id == tenant_id,
            models.ApiKey.revoked_at.is_(None),
        )
    ).scalar_one() or 0)
    cap_error = entitlements.check_limit(tenant, "api_keys_max", active_keys + 1)
    if cap_error:
        raise HTTPException(status_code=402, detail=cap_error)
    raw = generate_api_key()
    new_row = models.ApiKey(
        tenant_id=tenant_id, name=row.name, key_hash=hash_api_key(raw),
        prefix=key_prefix(raw), role=row.role, description=row.description,
        expires_at=row.expires_at, rotated_from_id=row.id,
    )
    row.revoked_at = models.utcnow()
    db.add(new_row)
    db.flush()
    audit_record(db, auth, "auth.key.rotate", "api_key", str(new_row.id),
                 {"rotated_from": str(row.id), "role": row.role.value})
    request.app.state.metrics.bump("api_keys_rotated", 1)
    return {"id": str(new_row.id), "key": raw, "prefix": new_row.prefix,
            "role": new_row.role.value, "rotated_from": str(row.id),
            "note": "store this key now; it is not retrievable later"}


# --- organisation / plan / usage ---------------------------------------------------------


def _org_dict(tenant: models.Tenant) -> dict:
    settings = tenant.settings or {}
    plan = entitlements.plan_for(tenant)
    return {
        "id": str(tenant.id), "name": tenant.name, "plan": plan["plan"],
        "plan_name": plan["name"], "settings": settings,
        "effective": {
            "retention_days": settings.get("retention_days") or get_settings().retention_days,
            "allow_content": settings.get("allow_content")
            if settings.get("allow_content") is not None else get_settings().allow_content,
            "require_approvals": settings.get("require_approvals")
            if settings.get("require_approvals") is not None else get_settings().require_approvals,
        },
        "limits": plan["limits"], "features": plan["features"],
        "identity_providers": {
            "webauthn_enabled": True,
            "saml_enabled": bool(get_settings().saml_enabled),
            "oidc_enabled": bool(get_settings().oidc_issuer and get_settings().oidc_client_id),
            "scim_enabled": bool(getattr(get_settings(), "scim_enabled", False)),
        },
        "created_at": iso(tenant.created_at),
    }


@router.get("/org", tags=["admin"])
def get_org(db: Session = Depends(get_db), auth: dict = Depends(get_auth)):
    require_role(auth, allowed=READ_ROLES)
    tenant = db.get(models.Tenant, tenant_uuid(auth))
    if tenant is None:
        raise HTTPException(status_code=404, detail="tenant not found")
    return _org_dict(tenant)


@router.put("/org", tags=["admin"])
def update_org(body: OrgSettingsIn, db: Session = Depends(get_db), auth: dict = Depends(get_auth)):
    require_role(auth, minimum=Role.ADMIN)
    tenant = db.get(models.Tenant, tenant_uuid(auth))
    if tenant is None:
        raise HTTPException(status_code=404, detail="tenant not found")
    changes: dict = {}
    if body.name is not None and body.name != tenant.name:
        clash = db.execute(select(models.Tenant).where(models.Tenant.name == body.name)).scalar_one_or_none()
        if clash is not None and clash.id != tenant.id:
            raise HTTPException(status_code=409, detail="organisation name already exists")
        changes["name"] = body.name
        tenant.name = body.name
    settings = dict(tenant.settings or {})
    if body.retention_days is not None:
        cap_error = entitlements.check_limit(tenant, "retention_days_max", body.retention_days)
        if cap_error:
            raise HTTPException(status_code=402, detail=cap_error)
        settings["retention_days"] = body.retention_days
        changes["retention_days"] = body.retention_days
    if body.allow_content is not None:
        settings["allow_content"] = body.allow_content
        changes["allow_content"] = body.allow_content
    if body.require_approvals is not None:
        settings["require_approvals"] = body.require_approvals
        changes["require_approvals"] = body.require_approvals
    tenant.settings = settings
    audit_record(db, auth, "org.update", "tenant", str(tenant.id), changes)
    db.flush()
    return _org_dict(tenant)


@router.get("/entitlements", tags=["admin"])
def get_entitlements(db: Session = Depends(get_db), auth: dict = Depends(get_auth)):
    require_role(auth, allowed=READ_ROLES)
    tenant = db.get(models.Tenant, tenant_uuid(auth))
    return entitlements.plan_for(tenant)


class PlanIn(BaseModel):
    plan: str = Field(min_length=2, max_length=32)


@router.post("/admin/plan", tags=["admin"])
def set_plan(body: PlanIn, db: Session = Depends(get_db), auth: dict = Depends(get_auth)):
    """Switch the tenant's edition/plan (billing-ready hook; no payment processing).
    Admin-only, audited. Unknown plan names are rejected."""
    require_role(auth, minimum=Role.ADMIN)
    if body.plan not in entitlements.PLANS:
        raise HTTPException(status_code=422,
                            detail=f"unknown plan '{body.plan}' (available: {sorted(entitlements.PLANS)})")
    tenant = db.get(models.Tenant, tenant_uuid(auth))
    if tenant is None:
        raise HTTPException(status_code=404, detail="tenant not found")
    previous = tenant.plan
    tenant.plan = body.plan
    audit_record(db, auth, "org.plan", "tenant", str(tenant.id),
                 {"from": previous, "to": body.plan})
    db.flush()
    return _org_dict(tenant)


@router.get("/usage", tags=["admin"])
def get_usage(days: int = 30, db: Session = Depends(get_db), auth: dict = Depends(get_auth)):
    require_role(auth, allowed=READ_ROLES)
    tenant = db.get(models.Tenant, tenant_uuid(auth))
    summary = usage.usage_summary(db, tenant_uuid(auth), days=days)
    summary["plan"] = entitlements.plan_for(tenant)["plan"]
    return summary


# --- retention + erasure --------------------------------------------------------------------


@router.post("/admin/retention/run", tags=["admin"])
def run_retention(request: Request, dry_run: bool = False, approval_id: str | None = None,
                  db: Session = Depends(get_db), auth: dict = Depends(get_auth)):
    require_role(auth, minimum=Role.ADMIN)
    if not dry_run:
        approval_service.guard(db, auth, request, "retention.run", {"mode": "retention"},
                               approval_id=approval_id, reason="retention enforcement")
    result = retention_service.run_retention(db, tenant_id=tenant_uuid(auth),
                                             dry_run=dry_run, actor=auth["key_name"])
    audit_record(db, auth, "retention.run", "tenant", str(tenant_uuid(auth)),
                 {"dry_run": dry_run, "deleted_total": result["deleted_total"]})
    db.flush()
    return result


@router.delete("/executions/{ident}", tags=["admin"])
def erase_execution(ident: str, request: Request, reason: str = "",
                    approval_id: str | None = None,
                    db: Session = Depends(get_db), auth: dict = Depends(get_auth)):
    """Irreversible erasure of one execution (GDPR/DPDP deletion request).
    Requires admin. Records an erasure log entry so chain verification knows the
    gap is authorised."""
    require_role(auth, minimum=Role.ADMIN)
    tenant_id = tenant_uuid(auth)
    ex = get_execution(db, tenant_id, ident)
    approval_service.guard(db, auth, request, "execution.erase",
                           {"execution_external_id": ex.external_id},
                           approval_id=approval_id, reason=reason)
    result = retention_service.erase_execution(db, tenant_id, ex,
                                               actor=auth["key_name"], reason=reason)
    request.app.state.metrics.bump("executions_erased", 1)
    return result
