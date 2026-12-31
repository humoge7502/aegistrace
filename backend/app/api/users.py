"""Users & sessions API — team management, password login, server-side sessions.

Human identities are separate from machine API keys: console users authenticate
with email + password (or OIDC SSO) and receive a server-side session token
(`ats_...`, stored hashed, revocable, expiring). Both token kinds are accepted by
`get_auth`; sessions carry the user's role.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.api.common import audit_record
from backend.app.api.deps import get_auth, get_db, require_role, tenant_uuid
from backend.app.core.passwords import (
    WeakPassword,
    generate_password,
    validate_password_strength,
    verify_password,
)
from backend.app.domain import models
from backend.app.domain.enums import Role, UserStatus
from backend.app.identity import service as identity

router = APIRouter(prefix="/api/v1", tags=["identity"])

_USER_ROLES = r"^(admin|operator|viewer)$"


class UserCreateIn(BaseModel):
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=240)
    name: str = Field(default="", max_length=120)
    role: str = Field(pattern=_USER_ROLES)
    password: str | None = Field(default=None, min_length=12, max_length=256)


class UserUpdateIn(BaseModel):
    name: str | None = Field(default=None, max_length=120)
    role: str | None = Field(default=None, pattern=_USER_ROLES)
    status: str | None = Field(default=None, pattern=r"^(active|disabled)$")


class PasswordResetIn(BaseModel):
    password: str | None = Field(default=None, min_length=12, max_length=256)


class LoginIn(BaseModel):
    email: str = Field(min_length=3, max_length=240)
    password: str = Field(min_length=1, max_length=256)


class ChangePasswordIn(BaseModel):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=12, max_length=256)


def _get_user(db: Session, tenant_id: uuid.UUID, ident: str) -> models.User:
    try:
        user = db.get(models.User, uuid.UUID(ident))
    except ValueError:
        raise HTTPException(status_code=404, detail="user not found")
    if user is None or user.tenant_id != tenant_id:
        raise HTTPException(status_code=404, detail="user not found")
    return user


def _audit_auth(user: models.User) -> dict:
    """Minimal auth-like context for audit rows performed on behalf of a user."""
    return {"tenant_id": user.tenant_id, "key_name": f"user:{user.email}"}


def _login_limited(request: Request) -> bool:
    limiter = getattr(request.app.state, "login_limiter", None)
    if limiter is None:
        return True
    host = getattr(getattr(request, "client", None), "host", None) or "unknown"
    return limiter.allow(f"login:{host}")


# --- user administration (admin only) ------------------------------------------------------


@router.post("/users", tags=["identity"])
def create_user(body: UserCreateIn, db: Session = Depends(get_db), auth: dict = Depends(get_auth)):
    require_role(auth, minimum=Role.ADMIN)
    tenant_id = tenant_uuid(auth)
    email = identity.normalize_email(body.email)
    if identity.find_user_by_email(db, email) is not None:
        raise HTTPException(status_code=409, detail="a user with this email already exists")
    try:
        user, initial = identity.create_local_user(
            db, tenant_id, email=email, name=body.name, role=Role(body.role),
            password=body.password)
    except WeakPassword as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    audit_record(db, auth, "user.create", "user", str(user.id),
                 {"email": user.email, "role": user.role.value})
    db.flush()
    return {**identity.user_dict(user), "initial_password": initial}


@router.get("/users", tags=["identity"])
def list_users(db: Session = Depends(get_db), auth: dict = Depends(get_auth)):
    require_role(auth, minimum=Role.ADMIN)
    rows = db.execute(
        select(models.User).where(models.User.tenant_id == tenant_uuid(auth))
        .order_by(models.User.created_at.asc())
    ).scalars().all()
    return [identity.user_dict(u) for u in rows]


@router.patch("/users/{ident}", tags=["identity"])
def update_user(ident: str, body: UserUpdateIn, db: Session = Depends(get_db),
                auth: dict = Depends(get_auth)):
    require_role(auth, minimum=Role.ADMIN)
    tenant_id = tenant_uuid(auth)
    user = _get_user(db, tenant_id, ident)
    changes: dict = {}
    if body.name is not None:
        user.name = body.name
        changes["name"] = body.name
    if body.role is not None:
        new_role = Role(body.role)
        if user.role == Role.ADMIN and new_role != Role.ADMIN:
            if identity.active_admin_users(db, tenant_id, exclude_id=user.id) == 0:
                raise HTTPException(status_code=422,
                                    detail="cannot demote the last active admin user")
        if new_role != user.role:
            user.role = new_role
            changes["role"] = new_role.value
    if body.status is not None:
        new_status = UserStatus(body.status)
        if new_status == UserStatus.DISABLED:
            if auth.get("user_id") == str(user.id):
                raise HTTPException(status_code=422, detail="cannot disable your own account")
            if user.role == Role.ADMIN and identity.active_admin_users(
                    db, tenant_id, exclude_id=user.id) == 0:
                raise HTTPException(status_code=422,
                                    detail="cannot disable the last active admin user")
        if new_status != user.status:
            user.status = new_status
            changes["status"] = new_status.value
            if new_status == UserStatus.DISABLED:
                changes["sessions_revoked"] = identity.revoke_user_sessions(db, user.id)
    audit_record(db, auth, "user.update", "user", str(user.id), changes)
    db.flush()
    return identity.user_dict(user)


@router.post("/users/{ident}/password", tags=["identity"])
def reset_password(ident: str, body: PasswordResetIn, db: Session = Depends(get_db),
                   auth: dict = Depends(get_auth)):
    require_role(auth, minimum=Role.ADMIN)
    tenant_id = tenant_uuid(auth)
    user = _get_user(db, tenant_id, ident)
    raw = body.password
    if raw is None:
        raw = generate_password()
    try:
        validate_password_strength(raw)
    except WeakPassword as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    identity.set_password(user, raw)
    revoked = identity.revoke_user_sessions(db, user.id)
    audit_record(db, auth, "user.password_reset", "user", str(user.id),
                 {"sessions_revoked": revoked})
    db.flush()
    return {**identity.user_dict(user), "initial_password": raw if body.password is None else None,
            "sessions_revoked": revoked}


# --- login / logout / session management ---------------------------------------------------


@router.post("/auth/login", tags=["identity"])
def login(body: LoginIn, request: Request, db: Session = Depends(get_db)):
    """Email + password login → server-side session token (ats_...)."""
    if not _login_limited(request):
        raise HTTPException(status_code=429, detail="too many login attempts; try again later")
    user = identity.authenticate_password(db, body.email, body.password)
    if user is None:
        raise HTTPException(status_code=401, detail="invalid email or password")
    settings = request.app.state.settings
    token, session = identity.create_session(
        db, user, ttl_hours=settings.session_ttl_hours,
        user_agent=request.headers.get("user-agent", ""))
    audit_record(db, _audit_auth(user), "auth.login", "user", str(user.id), {"method": "password"})
    db.flush()
    return {
        "session_token": token,
        "token_type": "session",
        "expires_at": session.expires_at.isoformat(),
        "user": identity.user_dict(user),
        "tenant_id": str(user.tenant_id),
        "auth_method": "password",
    }


@router.post("/auth/logout", tags=["identity"])
def logout(db: Session = Depends(get_db), auth: dict = Depends(get_auth)):
    """Revoke the current session (API-key callers are unaffected)."""
    revoked = False
    session_id = auth.get("session_id")
    if session_id:
        session = db.get(models.UserSession, uuid.UUID(session_id))
        if session is not None and session.revoked_at is None:
            identity.revoke_session(session)
            revoked = True
            audit_record(db, auth, "auth.logout", "user", str(session.user_id), {})
            db.flush()
    return {"ok": True, "revoked": revoked, "auth_type": auth.get("auth_type")}


@router.get("/auth/me", tags=["identity"])
def whoami(db: Session = Depends(get_db), auth: dict = Depends(get_auth)):
    out = {
        "auth_type": auth.get("auth_type", "api_key"),
        "role": auth["role"].value,
        "key_name": auth["key_name"],
        "tenant_id": str(auth["tenant_id"]),
        "user_id": auth.get("user_id"),
        "session_id": auth.get("session_id"),
    }
    if auth.get("session_id"):
        session = db.get(models.UserSession, uuid.UUID(auth["session_id"]))
        if session is not None:
            out["session_expires_at"] = session.expires_at.isoformat()
    return out


@router.get("/auth/sessions", tags=["identity"])
def list_sessions(user_id: str | None = None, db: Session = Depends(get_db),
                  auth: dict = Depends(get_auth)):
    """Active (unrevoked, unexpired) sessions for the tenant (admin only)."""
    require_role(auth, minimum=Role.ADMIN)
    stmt = select(models.UserSession).where(
        models.UserSession.tenant_id == tenant_uuid(auth),
        models.UserSession.revoked_at.is_(None),
        models.UserSession.expires_at > models.utcnow(),
    )
    if user_id:
        try:
            stmt = stmt.where(models.UserSession.user_id == uuid.UUID(user_id))
        except ValueError:
            raise HTTPException(status_code=400, detail="invalid user_id")
    rows = db.execute(stmt.order_by(models.UserSession.created_at.desc()).limit(200)).scalars().all()
    emails = {}
    for s in rows:
        u = db.get(models.User, s.user_id)
        emails[s.id] = u.email if u else None
    return [identity.session_dict(s, emails.get(s.id)) for s in rows]


@router.delete("/auth/sessions/{ident}", tags=["identity"])
def revoke_session_by_id(ident: str, db: Session = Depends(get_db), auth: dict = Depends(get_auth)):
    require_role(auth, minimum=Role.ADMIN)
    try:
        session = db.get(models.UserSession, uuid.UUID(ident))
    except ValueError:
        raise HTTPException(status_code=404, detail="session not found")
    if session is None or session.tenant_id != tenant_uuid(auth):
        raise HTTPException(status_code=404, detail="session not found")
    identity.revoke_session(session)
    user = db.get(models.User, session.user_id)
    audit_record(db, auth, "auth.session.revoke", "user_session", str(session.id),
                 {"user": user.email if user else None})
    db.flush()
    return identity.session_dict(session, user.email if user else None)


@router.post("/auth/me/password", tags=["identity"])
def change_own_password(body: ChangePasswordIn, db: Session = Depends(get_db),
                        auth: dict = Depends(get_auth)):
    """Change the signed-in user's password; other sessions are revoked."""
    if auth.get("auth_type") != "session" or not auth.get("user_id"):
        raise HTTPException(status_code=422,
                            detail="password change requires a signed-in user session")
    user = db.get(models.User, uuid.UUID(auth["user_id"]))
    if user is None:
        raise HTTPException(status_code=404, detail="user not found")
    if not verify_password(body.current_password, user.password_hash):
        raise HTTPException(status_code=400, detail="current password is incorrect")
    try:
        validate_password_strength(body.new_password)
    except WeakPassword as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    identity.set_password(user, body.new_password)
    except_id = uuid.UUID(auth["session_id"]) if auth.get("session_id") else None
    revoked = identity.revoke_user_sessions(db, user.id, except_session_id=except_id)
    audit_record(db, auth, "user.password_change", "user", str(user.id),
                 {"other_sessions_revoked": revoked})
    db.flush()
    return {"ok": True, "other_sessions_revoked": revoked}
