"""SCIM 2.0 provisioning API (card 003).

Standards-shaped SCIM 2.0 (RFC 7643/7644) for user and group lifecycle from an
enterprise IdP. Requires ``AEGISTRACE_SCIM_ENABLED=true`` and the Enterprise
``sso`` entitlement; authenticated with an admin API key (``X-API-Key`` or
``Authorization: Bearer at_...``) or admin console session. Tenant scoping is
derived from the authenticated principal — cross-tenant access is impossible.

Endpoints (``/scim/v2``):
  GET    /ServiceProviderConfig       capability discovery
  GET    /Users                       list (simple filter on userName)
  POST   /Users                       provision a user (201)
  GET    /Users/{id}                  read
  PATCH  /Users/{id}                  PatchOp (active, displayName, userName, role)
  DELETE /Users/{id}                  deactivate (soft delete + revoke sessions)
  GET/POST /Groups, GET/DELETE /Groups/{id}
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.api.common import audit_record
from backend.app.api.deps import get_auth, get_db, require_role, tenant_uuid
from backend.app.core import entitlements
from backend.app.domain import models
from backend.app.domain.enums import Role, UserStatus
from backend.app.identity import service as identity

router = APIRouter(prefix="/scim/v2", tags=["scim"])

_SCIM_USER_SCHEMA = "urn:ietf:params:scim:schemas:core:2.0:User"
_SCIM_GROUP_SCHEMA = "urn:ietf:params:scim:schemas:core:2.0:Group"
_SCIM_LIST_SCHEMA = "urn:ietf:params:scim:api:messages:2.0:ListResponse"
_SCIM_ERROR_SCHEMA = "urn:ietf:params:scim:api:messages:2.0:Error"
_MEDIA = "application/scim+json"


def _err(status: int, detail: str, scim_type: str | None = None) -> JSONResponse:
    body = {"schemas": [_SCIM_ERROR_SCHEMA], "status": str(status), "detail": detail}
    if scim_type:
        body["scimType"] = scim_type
    return JSONResponse(body, status_code=status, media_type=_MEDIA)


def _guard(request: Request, db: Session, auth: dict) -> uuid.UUID:
    settings = request.app.state.settings
    if not getattr(settings, "scim_enabled", False):
        raise HTTPException(status_code=404,
                            detail="SCIM provisioning is not enabled (set AEGISTRACE_SCIM_ENABLED=true)")
    require_role(auth, minimum=Role.ADMIN)
    tenant_id = tenant_uuid(auth)
    tenant = db.get(models.Tenant, tenant_id)
    if not entitlements.feature_enabled(tenant, "sso"):
        raise HTTPException(status_code=402,
                            detail="SCIM provisioning requires the Enterprise plan")
    return tenant_id


def _base(request: Request) -> str:
    return str(request.base_url).rstrip("/") + "/scim/v2"


def _user_resource(u: models.User, base: str) -> dict:
    return {
        "schemas": [_SCIM_USER_SCHEMA],
        "id": str(u.id),
        "externalId": u.subject,
        "userName": u.email,
        "displayName": u.name or u.email.split("@")[0],
        "name": {"formatted": u.name or ""},
        "emails": [{"value": u.email, "primary": True, "type": "work"}],
        "active": u.status == UserStatus.ACTIVE,
        "roles": [{"value": u.role.value, "primary": True}],
        "meta": {
            "resourceType": "User",
            "created": u.created_at.isoformat() if u.created_at else None,
            "location": f"{base}/Users/{u.id}",
        },
    }


def _group_resource(g: models.ScimGroup, base: str) -> dict:
    return {
        "schemas": [_SCIM_GROUP_SCHEMA],
        "id": str(g.id),
        "externalId": g.external_id,
        "displayName": g.display_name,
        "members": [{"value": m} for m in (g.member_ids or [])],
        "meta": {
            "resourceType": "Group",
            "created": g.created_at.isoformat() if g.created_at else None,
            "location": f"{base}/Groups/{g.id}",
        },
    }


class ScimEmail(BaseModel):
    value: str
    primary: bool = True


class ScimUserIn(BaseModel):
    schemas: list[str] | None = None
    externalId: str | None = None
    userName: str = Field(min_length=3, max_length=240)
    displayName: str | None = None
    name: dict | None = None
    emails: list[ScimEmail] | None = None
    active: bool = True
    roles: list[dict] | None = None


class ScimGroupIn(BaseModel):
    schemas: list[str] | None = None
    externalId: str | None = None
    displayName: str = Field(min_length=1, max_length=200)
    members: list[dict] = []


class ScimPatchIn(BaseModel):
    schemas: list[str] | None = None
    Operations: list[dict] = []


def _role_from_body(roles: list[dict] | None) -> Role:
    if roles:
        raw = str(roles[0].get("value", "viewer")).lower()
        if raw in ("admin", "operator"):
            return Role(raw)
    return Role.VIEWER


def _get_user(db: Session, tenant_id: uuid.UUID, ident: str) -> models.User:
    try:
        user = db.get(models.User, uuid.UUID(ident))
    except ValueError:
        user = None
    if user is None or user.tenant_id != tenant_id:
        raise HTTPException(status_code=404, detail="User not found")
    return user


@router.get("/ServiceProviderConfig", tags=["scim"])
def service_provider_config():
    return {
        "schemas": ["urn:ietf:params:scim:schemas:core:2.0:ServiceProviderConfig"],
        "patch": {"supported": True},
        "bulk": {"supported": False, "maxOperations": 0, "maxPayloadSize": 0},
        "filter": {"supported": True, "maxResults": 200},
        "changePassword": {"supported": False},
        "sort": {"supported": False},
        "etag": {"supported": False},
        "authenticationSchemes": [{"type": "oauthbearertoken", "name": "API key / session"}],
    }


@router.get("/Users", tags=["scim"])
def list_users(request: Request, filter: str | None = None, startIndex: int = 1,
               count: int = 100, db: Session = Depends(get_db),
               auth: dict = Depends(get_auth)):
    tenant_id = _guard(request, db, auth)
    rows = db.execute(
        select(models.User).where(models.User.tenant_id == tenant_id)
        .order_by(models.User.created_at.asc())
    ).scalars().all()
    if filter:
        needle = filter.split("eq", 1)[-1].strip().strip('"').lower() if "eq" in filter else filter.lower()
        rows = [u for u in rows if needle in u.email.lower()]
    total = len(rows)
    start = max(1, startIndex) - 1
    page = rows[start:start + max(0, min(count, 200))]
    base = _base(request)
    return {
        "schemas": [_SCIM_LIST_SCHEMA],
        "totalResults": total,
        "startIndex": start + 1,
        "itemsPerPage": len(page),
        "Resources": [_user_resource(u, base) for u in page],
    }


@router.post("/Users", tags=["scim"])
def create_user(body: ScimUserIn, request: Request, db: Session = Depends(get_db),
                auth: dict = Depends(get_auth)):
    tenant_id = _guard(request, db, auth)
    email = identity.normalize_email(body.userName)
    if identity.find_user_by_email(db, email) is not None:
        raise HTTPException(status_code=409, detail="userName already exists")
    display = body.displayName or (body.name or {}).get("formatted") or ""
    role = _role_from_body(body.roles)
    user = models.User(
        tenant_id=tenant_id, email=email, name=display[:120], role=role,
        password_hash=None, auth_provider=models.AuthProvider.SAML,
        subject=body.externalId, status=UserStatus.ACTIVE if body.active else UserStatus.DISABLED,
    )
    db.add(user)
    db.flush()
    audit_record(db, auth, "user.create", "user", str(user.id),
                 {"email": email, "role": role.value, "via": "scim"})
    db.flush()
    return JSONResponse(_user_resource(user, _base(request)), status_code=201, media_type=_MEDIA)


@router.get("/Users/{ident}", tags=["scim"])
def get_user(ident: str, request: Request, db: Session = Depends(get_db),
             auth: dict = Depends(get_auth)):
    tenant_id = _guard(request, db, auth)
    return _user_resource(_get_user(db, tenant_id, ident), _base(request))


def _last_active_admin_guard(db: Session, user: models.User, new_status: UserStatus | None = None,
                             new_role: Role | None = None):
    """Mirror users.py: never disable/demote the last active admin via SCIM."""
    if user.role == Role.ADMIN and user.status == UserStatus.ACTIVE:
        if new_status == UserStatus.DISABLED or (new_role is not None and new_role != Role.ADMIN):
            if identity.active_admin_users(db, user.tenant_id, exclude_id=user.id) == 0:
                return _err(422, "cannot disable or demote the last active admin user", "mutability")
    return None


@router.patch("/Users/{ident}", tags=["scim"])
def patch_user(ident: str, body: ScimPatchIn, request: Request,
               db: Session = Depends(get_db), auth: dict = Depends(get_auth)):
    tenant_id = _guard(request, db, auth)
    user = _get_user(db, tenant_id, ident)
    changes: dict = {}
    for op in body.Operations:
        path = str(op.get("path") or "").lower()
        value = op.get("value")
        if path == "active":
            active = bool(value)
            guard = _last_active_admin_guard(db, user, new_status=UserStatus.ACTIVE if active else UserStatus.DISABLED)
            if guard is not None:
                return guard
            user.status = UserStatus.ACTIVE if active else UserStatus.DISABLED
            changes["active"] = active
            if not active:
                changes["sessions_revoked"] = identity.revoke_user_sessions(db, user.id)
        elif path == "displayname" and isinstance(value, str):
            user.name = value[:120]
            changes["displayName"] = user.name
        elif path == "username" and isinstance(value, str):
            new_email = identity.normalize_email(value)
            other = identity.find_user_by_email(db, new_email)
            if other is not None and other.id != user.id:
                return _err(409, "userName already exists", "uniqueness")
            user.email = new_email
            changes["userName"] = new_email
        elif path == "" and isinstance(value, dict):
            if "active" in value:
                active = bool(value["active"])
                guard = _last_active_admin_guard(db, user, new_status=UserStatus.ACTIVE if active else UserStatus.DISABLED)
                if guard is not None:
                    return guard
                user.status = UserStatus.ACTIVE if active else UserStatus.DISABLED
                changes["active"] = active
                if not active:
                    changes["sessions_revoked"] = identity.revoke_user_sessions(db, user.id)
            if "displayName" in value:
                user.name = str(value["displayName"])[:120]
                changes["displayName"] = user.name
            if "roles" in value and isinstance(value["roles"], list):
                role = _role_from_body(value["roles"])
                guard = _last_active_admin_guard(db, user, new_role=role)
                if guard is not None:
                    return guard
                user.role = role
                changes["role"] = role.value
    audit_record(db, auth, "user.update", "user", str(user.id), {"via": "scim", **changes})
    db.flush()
    return JSONResponse(_user_resource(user, _base(request)), media_type=_MEDIA)


@router.delete("/Users/{ident}", tags=["scim"])
def delete_user(ident: str, request: Request, db: Session = Depends(get_db),
                auth: dict = Depends(get_auth)):
    tenant_id = _guard(request, db, auth)
    user = _get_user(db, tenant_id, ident)
    guard = _last_active_admin_guard(db, user, new_status=UserStatus.DISABLED)
    if guard is not None:
        return guard
    user.status = UserStatus.DISABLED
    revoked = identity.revoke_user_sessions(db, user.id)
    audit_record(db, auth, "user.disable", "user", str(user.id),
                 {"via": "scim", "sessions_revoked": revoked})
    db.flush()
    return JSONResponse({"ok": True, "deactivated": str(user.id), "sessions_revoked": revoked},
                        media_type=_MEDIA)


@router.get("/Groups", tags=["scim"])
def list_groups(request: Request, db: Session = Depends(get_db),
                auth: dict = Depends(get_auth)):
    tenant_id = _guard(request, db, auth)
    rows = db.execute(
        select(models.ScimGroup).where(models.ScimGroup.tenant_id == tenant_id)
        .order_by(models.ScimGroup.created_at.asc())
    ).scalars().all()
    base = _base(request)
    return {
        "schemas": [_SCIM_LIST_SCHEMA], "totalResults": len(rows),
        "startIndex": 1, "itemsPerPage": len(rows),
        "Resources": [_group_resource(g, base) for g in rows],
    }


@router.post("/Groups", tags=["scim"])
def create_group(body: ScimGroupIn, request: Request, db: Session = Depends(get_db),
                 auth: dict = Depends(get_auth)):
    tenant_id = _guard(request, db, auth)
    group = models.ScimGroup(
        tenant_id=tenant_id, display_name=body.displayName[:200],
        external_id=body.externalId,
        member_ids=[str(m.get("value")) for m in body.members if isinstance(m, dict) and m.get("value")][:500],
    )
    db.add(group)
    db.flush()
    audit_record(db, auth, "scim.group_create", "scim_group", str(group.id),
                 {"displayName": group.display_name, "members": len(group.member_ids)})
    return JSONResponse(_group_resource(group, _base(request)), status_code=201, media_type=_MEDIA)


@router.get("/Groups/{ident}", tags=["scim"])
def get_group(ident: str, request: Request, db: Session = Depends(get_db),
              auth: dict = Depends(get_auth)):
    tenant_id = _guard(request, db, auth)
    try:
        group = db.get(models.ScimGroup, uuid.UUID(ident))
    except ValueError:
        group = None
    if group is None or group.tenant_id != tenant_id:
        raise HTTPException(status_code=404, detail="Group not found")
    return _group_resource(group, _base(request))


@router.delete("/Groups/{ident}", tags=["scim"])
def delete_group(ident: str, request: Request, db: Session = Depends(get_db),
                 auth: dict = Depends(get_auth)):
    tenant_id = _guard(request, db, auth)
    try:
        group = db.get(models.ScimGroup, uuid.UUID(ident))
    except ValueError:
        group = None
    if group is None or group.tenant_id != tenant_id:
        raise HTTPException(status_code=404, detail="Group not found")
    db.delete(group)
    audit_record(db, auth, "scim.group_delete", "scim_group", ident, {})
    db.flush()
    return JSONResponse({"ok": True, "deleted": ident}, media_type=_MEDIA)
