"""OIDC SSO endpoints — authorization code flow with PKCE (confidential client).

Deployment-level configuration (`AEGISTRACE_OIDC_ISSUER`, `..._CLIENT_ID`,
`..._CLIENT_SECRET`, `..._REDIRECT_URI`). `sso` is an Enterprise-plan entitlement:
existing local users and auto-provisioned users are rejected with 402 when their
tenant's plan does not include SSO.

Flow:
  1. `GET  /api/v1/auth/oidc/start`    -> {authorization_url, state} (browser redirects)
  2. IdP redirects to the console callback with ?code=&state=
  3. `POST /api/v1/auth/oidc/callback` -> {session_token, user, ...} (same shape as password login)
"""

from __future__ import annotations

import secrets
import time
from datetime import timedelta
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.api.common import audit_record
from backend.app.api.deps import get_db
from backend.app.core import entitlements, oidc
from backend.app.domain import models
from backend.app.domain.enums import AuthProvider, Role, UserStatus
from backend.app.identity import service as identity
from backend.app.identity.service import now_utc, normalize_email, user_dict

router = APIRouter(prefix="/api/v1", tags=["identity"])

_STATE_TTL_MINUTES = 10
_METADATA_TTL_SECONDS = 300


class OidcCallbackIn(BaseModel):
    code: str = Field(min_length=1, max_length=4000)
    state: str = Field(min_length=1, max_length=200)


def _enabled(settings) -> bool:
    return bool(settings.oidc_issuer and settings.oidc_client_id and settings.oidc_redirect_uri)


def _require_enabled(settings) -> None:
    if not _enabled(settings):
        raise HTTPException(status_code=409,
                            detail="OIDC is not configured (set AEGISTRACE_OIDC_ISSUER, "
                                   "AEGISTRACE_OIDC_CLIENT_ID and AEGISTRACE_OIDC_REDIRECT_URI)")


def _cache(request: Request) -> dict:
    cache = getattr(request.app.state, "oidc_cache", None)
    if cache is None:
        cache = {}
        request.app.state.oidc_cache = cache
    return cache


def _discovery(request: Request, settings) -> dict:
    cache = _cache(request)
    if cache.get("doc") and time.time() - cache.get("doc_at", 0) < _METADATA_TTL_SECONDS:
        return cache["doc"]
    try:
        doc = oidc.fetch_discovery(settings.oidc_issuer)
    except oidc.OidcError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    cache.update({"doc": doc, "doc_at": time.time()})
    cache.pop("jwks", None)
    return doc


def _jwks(request: Request, settings) -> dict:
    cache = _cache(request)
    if cache.get("jwks") and time.time() - cache.get("jwks_at", 0) < _METADATA_TTL_SECONDS:
        return cache["jwks"]
    doc = _discovery(request, settings)
    try:
        jwks = oidc.fetch_jwks(doc["jwks_uri"])
    except oidc.OidcError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    cache.update({"jwks": jwks, "jwks_at": time.time()})
    return jwks


def _login_limited(request: Request) -> bool:
    limiter = getattr(request.app.state, "login_limiter", None)
    if limiter is None:
        return True
    host = getattr(getattr(request, "client", None), "host", None) or "unknown"
    return limiter.allow(f"login:{host}")


@router.get("/auth/oidc/config", tags=["identity"])
def oidc_config(request: Request):
    """Public SSO availability (never exposes the client secret)."""
    settings = request.app.state.settings
    enabled = _enabled(settings)
    return {
        "enabled": enabled,
        "issuer": settings.oidc_issuer if enabled else None,
        "client_id": settings.oidc_client_id if enabled else None,
        "redirect_uri": settings.oidc_redirect_uri if enabled else None,
        "scopes": settings.oidc_scopes if enabled else None,
    }


@router.get("/auth/oidc/start", tags=["identity"])
def oidc_start(request: Request, db: Session = Depends(get_db)):
    settings = request.app.state.settings
    _require_enabled(settings)
    doc = _discovery(request, settings)
    state = secrets.token_urlsafe(24)
    nonce = secrets.token_urlsafe(24)
    verifier, challenge = oidc.new_pkce()
    db.add(models.OidcState(
        state=state, nonce=nonce, code_verifier=verifier,
        redirect_uri=settings.oidc_redirect_uri,
        expires_at=now_utc() + timedelta(minutes=_STATE_TTL_MINUTES),
    ))
    db.flush()
    params = urlencode({
        "response_type": "code",
        "client_id": settings.oidc_client_id,
        "redirect_uri": settings.oidc_redirect_uri,
        "scope": settings.oidc_scopes,
        "state": state,
        "nonce": nonce,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    })
    return {"authorization_url": f"{doc['authorization_endpoint']}?{params}", "state": state}


def _provision_tenant(db: Session, settings) -> models.Tenant:
    """JIT-provisioned SSO users join the deployment's oldest tenant (the bootstrap org)."""
    tenant = db.execute(
        select(models.Tenant).order_by(models.Tenant.created_at.asc(), models.Tenant.id.asc())
    ).scalars().first()
    if tenant is None:
        raise HTTPException(status_code=409, detail="no tenant exists for SSO provisioning")
    return tenant


@router.post("/auth/oidc/callback", tags=["identity"])
def oidc_callback(body: OidcCallbackIn, request: Request, db: Session = Depends(get_db)):
    if not _login_limited(request):
        raise HTTPException(status_code=429, detail="too many login attempts; try again later")
    settings = request.app.state.settings
    _require_enabled(settings)

    state_row = db.get(models.OidcState, body.state)
    if state_row is None:
        raise HTTPException(status_code=400, detail="invalid or already-used OIDC state")
    expires = state_row.expires_at
    if expires.tzinfo is None:  # SQLite returns naive datetimes; stored values are UTC
        expires = expires.replace(tzinfo=now_utc().tzinfo)
    if expires <= now_utc():
        db.delete(state_row)
        db.flush()
        raise HTTPException(status_code=400, detail="OIDC state expired; restart sign-in")
    # single-use state: delete before any network/exchange work
    redirect_uri = state_row.redirect_uri
    nonce = state_row.nonce
    verifier = state_row.code_verifier
    db.delete(state_row)
    db.flush()
    # consume the state durably so a failed exchange cannot be replayed with the same state
    db.commit()

    doc = _discovery(request, settings)
    try:
        tokens = oidc.exchange_code(
            doc["token_endpoint"], code=body.code, redirect_uri=redirect_uri,
            client_id=settings.oidc_client_id, client_secret=settings.oidc_client_secret,
            code_verifier=verifier,
        )
        claims = oidc.verify_id_token(
            tokens["id_token"], _jwks(request, settings),
            issuer=settings.oidc_issuer, audience=settings.oidc_client_id, nonce=nonce,
        )
    except oidc.OidcError as exc:
        raise HTTPException(status_code=401, detail=f"SSO sign-in rejected: {exc}")

    raw_email = claims.get("email") or claims.get("preferred_username")
    if not raw_email or "@" not in str(raw_email):
        raise HTTPException(status_code=400, detail="identity provider did not assert an email")
    email = normalize_email(str(raw_email))
    if claims.get("email_verified") is False:
        raise HTTPException(status_code=403, detail="email is not verified by the identity provider")
    if settings.oidc_allowed_domains:
        allowed = {d.lower().lstrip("@") for d in settings.oidc_allowed_domains}
        if email.rsplit("@", 1)[1] not in allowed:
            raise HTTPException(status_code=403, detail="email domain is not allowed for SSO")
    subject = str(claims.get("sub") or "")
    display_name = str(claims.get("name") or email.split("@")[0])[:120]

    user = identity.find_user_by_email(db, email)
    if user is None:
        if not settings.oidc_auto_provision:
            raise HTTPException(status_code=403, detail="no AegisTrace account for this identity")
        tenant = _provision_tenant(db, settings)
        if not entitlements.feature_enabled(tenant, "sso"):
            raise HTTPException(status_code=402,
                                detail="SSO requires the Enterprise plan (admin: POST /api/v1/admin/plan)")
        try:
            role = Role(settings.oidc_default_role)
        except ValueError:
            role = Role.VIEWER
        if role == Role.AGENT:
            role = Role.VIEWER
        user = models.User(
            tenant_id=tenant.id, email=email, name=display_name, role=role,
            password_hash=None, auth_provider=AuthProvider.OIDC, subject=subject,
            status=UserStatus.ACTIVE,
        )
        db.add(user)
        db.flush()
        audit_record(db, {"tenant_id": tenant.id, "key_name": "oidc"},
                     "user.create", "user", str(user.id),
                     {"email": email, "role": role.value, "via": "oidc"})
    else:
        tenant = db.get(models.Tenant, user.tenant_id)
        if tenant is None or not entitlements.feature_enabled(tenant, "sso"):
            raise HTTPException(status_code=402,
                                detail="SSO requires the Enterprise plan")
        if user.status != UserStatus.ACTIVE:
            raise HTTPException(status_code=401, detail="account is disabled")
        if user.auth_provider == AuthProvider.OIDC and user.subject and subject \
                and user.subject != subject:
            raise HTTPException(status_code=403, detail="identity subject does not match account")
        if user.auth_provider == AuthProvider.OIDC and subject and not user.subject:
            user.subject = subject
        if display_name and not user.name:
            user.name = display_name

    token, session = identity.create_session(
        db, user, ttl_hours=settings.session_ttl_hours,
        user_agent=request.headers.get("user-agent", ""))
    audit_record(db, {"tenant_id": user.tenant_id, "key_name": f"user:{user.email}"},
                 "auth.login", "user", str(user.id), {"method": "oidc"})
    db.flush()
    return {
        "session_token": token,
        "token_type": "session",
        "expires_at": session.expires_at.isoformat(),
        "user": user_dict(user),
        "tenant_id": str(user.tenant_id),
        "auth_method": "oidc",
    }
