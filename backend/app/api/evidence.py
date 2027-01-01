"""Evidence Centre API — signing keys, evidence bundles, chain verification."""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.api.common import READ_ROLES, audit_record, get_execution
from backend.app.api.deps import get_auth, get_db, require_role, tenant_uuid
from backend.app.domain import models
from backend.app.domain.enums import KeyStatus, Role
from backend.app.evidence import bundle as bundle_service
from backend.app.evidence import chain as chain_service
from backend.app.evidence import checkpoint as checkpoint_service
from backend.app.evidence import keys as key_service
from backend.app.governance import approvals as approval_service

router = APIRouter(prefix="/api/v1", tags=["evidence"])


# --- signing keys -----------------------------------------------------------------


@router.get("/keys/public", tags=["evidence"])
def list_public_keys(db: Session = Depends(get_db)):
    """Public verification keys. Unauthenticated by design: verification material
    is public, and independent verification must not require console access."""
    rows = db.execute(
        select(models.SigningKey).where(models.SigningKey.status != KeyStatus.REVOKED)
        .order_by(models.SigningKey.created_at.desc())
    ).scalars().all()
    return {"keys": [key_service.key_dict(r, include_public=True) for r in rows]}


@router.get("/keys", tags=["evidence"])
def list_keys(db: Session = Depends(get_db), auth: dict = Depends(get_auth)):
    require_role(auth, allowed=READ_ROLES)
    rows = db.execute(
        select(models.SigningKey).order_by(models.SigningKey.created_at.desc())
    ).scalars().all()
    return [key_service.key_dict(r, include_public=True) for r in rows]


@router.post("/keys/rotate", tags=["evidence"])
def rotate_key(request: Request, approval_id: str | None = None,
               db: Session = Depends(get_db), auth: dict = Depends(get_auth)):
    """Retire the active signing key and activate a fresh one. Old certificates
    keep verifying (retired ≠ revoked)."""
    require_role(auth, minimum=Role.ADMIN)
    active = key_service.active_key_row(db)
    approval_service.guard(db, auth, request, "signing_key.rotate",
                           {"action": "rotate", "from_key_id": active.key_id if active else None},
                           approval_id=approval_id)
    settings = request.app.state.settings
    new_row = key_service.rotate_key(db, settings, actor=auth["key_name"])
    audit_record(db, auth, "signing_key.rotate", "signing_key", new_row.key_id,
                 {"algorithm": new_row.algorithm})
    request.app.state.signer_cache.pop(new_row.key_id, None)
    # refresh active key material on the app so subsequent issuances use it immediately
    from backend.app.core.crypto import public_key_pem
    active_key, active_key_id = key_service.get_active_signer(
        db, settings, request.app.state.signer_cache)
    request.app.state.signing_key = active_key
    request.app.state.public_key_pem = public_key_pem(active_key)
    request.app.state.key_id = active_key_id
    db.flush()
    return key_service.key_dict(new_row, include_public=True)


@router.post("/keys/{key_id}/revoke", tags=["evidence"])
def revoke_key(key_id: str, request: Request, approval_id: str | None = None,
               reason: str = Body(default="", embed=True),
               db: Session = Depends(get_db), auth: dict = Depends(get_auth)):
    require_role(auth, minimum=Role.ADMIN)
    row = db.get(models.SigningKey, key_id)
    if row is None:
        raise HTTPException(status_code=404, detail="signing key not found")
    if row.status == KeyStatus.REVOKED:
        return key_service.key_dict(row)
    if row.status == KeyStatus.ACTIVE:
        raise HTTPException(status_code=422,
                            detail="rotate to a new active key before revoking this key")
    approval_service.guard(db, auth, request, "signing_key.revoke", {"key_id": key_id},
                           approval_id=approval_id, reason=reason)
    row = key_service.revoke_key(db, key_id, reason or "revoked by admin")
    audit_record(db, auth, "signing_key.revoke", "signing_key", key_id, {"reason": reason})
    db.flush()
    return key_service.key_dict(row)


# --- evidence bundle + chain verification ---------------------------------------------


@router.get("/executions/{ident}/evidence", tags=["evidence"])
def execution_evidence(ident: str, db: Session = Depends(get_db), auth: dict = Depends(get_auth)):
    """Export a self-contained, signed evidence bundle for offline verification."""
    require_role(auth, allowed=READ_ROLES)
    tenant_id = tenant_uuid(auth)
    ex = get_execution(db, tenant_id, ident)
    tenant = db.get(models.Tenant, tenant_id)
    return bundle_service.build_evidence_bundle(db, tenant_id, ex,
                                                tenant.name if tenant else "unknown")


@router.get("/evidence/chain/verify", tags=["evidence"])
def verify_chains(db: Session = Depends(get_db), auth: dict = Depends(get_auth)):
    require_role(auth, allowed=READ_ROLES)
    return chain_service.verify_all_chains(db, tenant_uuid(auth))


@router.get("/evidence/chain/checkpoint", tags=["evidence"])
def chain_checkpoint(request: Request, db: Session = Depends(get_db),
                     auth: dict = Depends(get_auth)):
    """Signed checkpoint of the tenant's current chain heads (DSSE envelope).

    Capture periodically and store outside the database (WORM/append-only) so later
    rewrites of rows *and* chain head become detectable during an audit."""
    require_role(auth, allowed=READ_ROLES)
    tenant_id = tenant_uuid(auth)
    tenant = db.get(models.Tenant, tenant_id)
    if tenant is None:
        raise HTTPException(status_code=404, detail="tenant not found")
    key, key_id = key_service.get_active_signer(db, request.app.state.settings)
    return checkpoint_service.build_checkpoint(db, tenant, tenant.name, key, key_id)


@router.get("/evidence/chain/verify-full", tags=["evidence"])
def verify_chains_detailed(db: Session = Depends(get_db), auth: dict = Depends(get_auth)):
    """Detailed verification including chain continuity and key registry status."""
    require_role(auth, allowed=READ_ROLES)
    result = chain_service.verify_all_chains(db, tenant_uuid(auth))
    keys = db.execute(
        select(models.SigningKey).order_by(models.SigningKey.created_at.desc())
    ).scalars().all()
    result["signing_keys"] = [key_service.key_dict(k, include_public=True) for k in keys]
    return result


@router.get("/audit/verify", tags=["evidence"])
def verify_audit(db: Session = Depends(get_db), auth: dict = Depends(get_auth)):
    require_role(auth, minimum=Role.ADMIN)
    return chain_service.verify_audit_chain(db, tenant_uuid(auth))
