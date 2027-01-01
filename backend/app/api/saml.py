"""SAML 2.0 SSO endpoints (card 003).

Deployment-level config (``AEGISTRACE_SAML_ENABLED=true`` plus IdP entity id,
SSO URL and X.509 signing certificate PEM). Like OIDC, ``sso`` is an Enterprise
plan entitlement: provisioning a new user on a non-Enterprise tenant returns 402.

Flow:
  1. GET  /api/v1/auth/saml/metadata   -> SP metadata XML (public)
  2. GET  /api/v1/auth/saml/config     -> public enabled/provider summary
  3. GET  /api/v1/auth/saml/start      -> {authorization_url, request_id}
  4. POST /api/v1/auth/saml/acs        -> form SAMLResponse +/- RelayState
                                          -> {session_token, user, ...}
"""

from __future__ import annotations

from datetime import timedelta
from urllib.parse import parse_qs

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import PlainTextResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.api.common import audit_record
from backend.app.api.deps import get_db, login_rate_ok
from backend.app.core import entitlements, saml
from backend.app.domain import models
from backend.app.domain.enums import AuthProvider, Role, UserStatus
from backend.app.identity import service as identity
from backend.app.identity.service import normalize_email, now_utc, user_dict

router = APIRouter(prefix="/api/v1", tags=["identity"])

_STATE_TTL_MINUTES = 10
_MAX_RESPONSE_BYTES = 1_000_000


def _enabled(settings) -> bool:
    return bool(
        settings.saml_enabled
        and settings.saml_idp_entity_id
        and settings.saml_idp_sso_url
        and settings.saml_idp_x509_cert
    )


def _require_enabled(settings) -> None:
    if not _enabled(settings):
        raise HTTPException(status_code=409,
                            detail="SAML is not configured (set AEGISTRACE_SAML_ENABLED, "
                                   "AEGISTRACE_SAML_IDP_ENTITY_ID, AEGISTRACE_SAML_IDP_SSO_URL "
                                   "and AEGISTRACE_SAML_IDP_X509_CERT)")


@router.get("/auth/saml/config", tags=["identity"])
def saml_config(request: Request):
    settings = request.app.state.settings
    enabled = _enabled(settings)
    return {
        "enabled": enabled,
        "idp_entity_id": settings.saml_idp_entity_id if enabled else None,
        "sp_entity_id": settings.saml_sp_entity_id,
        "acs_url": settings.saml_acs_url,
        "metadata_url": "/api/v1/auth/saml/metadata",
    }


@router.get("/auth/saml/metadata", tags=["identity"])
def saml_metadata(request: Request) -> PlainTextResponse:
    settings = request.app.state.settings
    xml = saml.sp_metadata_xml(
        entity_id=settings.saml_sp_entity_id,
        acs_url=settings.saml_acs_url,
        slo_url=settings.saml_sp_slo_url,
    )
    return PlainTextResponse(xml, media_type="application/samlmetadata+xml")


@router.get("/auth/saml/start", tags=["identity"])
def saml_start(request: Request, relay_state: str | None = None,
               db: Session = Depends(get_db)):
    settings = request.app.state.settings
    _require_enabled(settings)
    request_id = saml.new_request_id()
    db.add(models.SamlState(
        request_id=request_id,
        relay_state=(relay_state or "")[:400] or None,
        expires_at=now_utc() + timedelta(minutes=_STATE_TTL_MINUTES),
    ))
    db.flush()
    url = saml.build_authn_request(
        idp_sso_url=settings.saml_idp_sso_url,
        sp_entity_id=settings.saml_sp_entity_id,
        acs_url=settings.saml_acs_url,
        request_id=request_id,
        relay_state=relay_state,
    )
    return {"authorization_url": url, "request_id": request_id}


def _provision_tenant(db: Session) -> models.Tenant:
    tenant = db.execute(
        select(models.Tenant).order_by(models.Tenant.created_at.asc(), models.Tenant.id.asc())
    ).scalars().first()
    if tenant is None:
        raise HTTPException(status_code=409, detail="no tenant exists for SSO provisioning")
    return tenant


async def _read_form(request: Request) -> dict[str, str]:
    content_type = (request.headers.get("content-type") or "").lower()
    form: dict[str, str] = {}
    if "application/json" in content_type:
        try:
            payload = await request.json()
        except Exception:
            raise HTTPException(status_code=400, detail="malformed SAML callback JSON")
        if isinstance(payload, dict):
            form = {str(k): str(v) for k, v in payload.items() if v is not None}
    else:
        raw = await request.body()
        if len(raw) > _MAX_RESPONSE_BYTES:
            raise HTTPException(status_code=413, detail="SAML response is too large")
        if raw:
            parsed = parse_qs(raw.decode("utf-8", errors="replace"), keep_blank_values=True)
            form = {k: v[0] for k, v in parsed.items() if v}
    return form


@router.post("/auth/saml/acs", tags=["identity"])
async def saml_acs(request: Request, db: Session = Depends(get_db)):
    """Assertion Consumer Service: verify the signed SAMLResponse, then sign in."""
    if not login_rate_ok(request):
        raise HTTPException(status_code=429, detail="too many login attempts; try again later")
    settings = request.app.state.settings
    _require_enabled(settings)

    form = await _read_form(request)
    saml_response = form.get("SAMLResponse")
    if not saml_response:
        raise HTTPException(status_code=400, detail="missing SAMLResponse")
    try:
        import base64
        xml_bytes = base64.b64decode(saml_response, validate=True)
    except Exception:
        raise HTTPException(status_code=400, detail="SAMLResponse is not valid base64")
    if len(xml_bytes) > _MAX_RESPONSE_BYTES:
        raise HTTPException(status_code=413, detail="SAML response is too large")

    # Validate any RelayState against a previously issued request (if present in the store).
    relay = form.get("RelayState")
    if relay:
        candidate = db.get(models.SamlState, relay)
        if candidate is not None and candidate.relay_state is not None:
            relay = candidate.relay_state

    try:
        result = saml.parse_and_verify_response(
            xml_bytes,
            idp_x509_cert=settings.saml_idp_x509_cert,
            expected_issuer=settings.saml_idp_entity_id,
            sp_entity_id=settings.saml_sp_entity_id,
            acs_url=settings.saml_acs_url,
            clock_skew_seconds=settings.saml_clock_skew_seconds,
        )
    except saml.SamlError as exc:
        raise HTTPException(status_code=401, detail=f"SAML sign-in rejected: {exc}")

    # Single-use assertion replay guard: record/consume the assertion ID.
    assertion_id = result["assertion_id"]
    if db.get(models.SamlState, f"assertion:{assertion_id}") is not None:
        raise HTTPException(status_code=401, detail="SAML assertion has already been used")
    try:
        db.add(models.SamlState(
            request_id=f"assertion:{assertion_id}"[:120],
            relay_state=None,
            expires_at=now_utc() + timedelta(hours=24),
        ))
        db.flush()
    except Exception:
        db.rollback()
        raise HTTPException(status_code=401, detail="SAML assertion has already been used")

    raw_email = saml.extract_email(result)
    if not raw_email or "@" not in raw_email:
        raise HTTPException(status_code=400, detail="identity provider did not assert an email")
    email = normalize_email(raw_email)
    if settings.saml_allowed_domains:
        allowed = {d.lower().lstrip("@") for d in settings.saml_allowed_domains}
        if email.rsplit("@", 1)[1] not in allowed:
            raise HTTPException(status_code=403, detail="email domain is not allowed for SSO")
    subject = str(result.get("name_id") or "")
    attrs = result.get("attributes") or {}
    display_name = ""
    for key in ("displayName", "name", "cn", "givenName"):
        if attrs.get(key):
            display_name = attrs[key][0]
            break
    display_name = (display_name or email.split("@")[0])[:120]

    user = identity.find_user_by_email(db, email)
    if user is None:
        if not settings.saml_auto_provision:
            raise HTTPException(status_code=403, detail="no AegisTrace account for this identity")
        tenant = _provision_tenant(db)
        if not entitlements.feature_enabled(tenant, "sso"):
            raise HTTPException(status_code=402,
                                detail="SSO requires the Enterprise plan (admin: POST /api/v1/admin/plan)")
        try:
            role = Role(settings.saml_default_role)
        except ValueError:
            role = Role.VIEWER
        if role == Role.AGENT:
            role = Role.VIEWER
        user = models.User(
            tenant_id=tenant.id, email=email, name=display_name, role=role,
            password_hash=None, auth_provider=AuthProvider.SAML, subject=subject,
            status=UserStatus.ACTIVE,
        )
        db.add(user)
        db.flush()
        audit_record(db, {"tenant_id": tenant.id, "key_name": "saml"},
                     "user.create", "user", str(user.id),
                     {"email": email, "role": role.value, "via": "saml"})
    else:
        tenant = db.get(models.Tenant, user.tenant_id)
        if tenant is None or not entitlements.feature_enabled(tenant, "sso"):
            raise HTTPException(status_code=402, detail="SSO requires the Enterprise plan")
        if user.status != UserStatus.ACTIVE:
            raise HTTPException(status_code=401, detail="account is disabled")
        if user.auth_provider == AuthProvider.SAML and user.subject and subject \
                and user.subject != subject:
            raise HTTPException(status_code=403, detail="identity subject does not match account")
        if user.auth_provider == AuthProvider.SAML and subject and not user.subject:
            user.subject = subject
        if display_name and not user.name:
            user.name = display_name

    token, session = identity.create_session(
        db, user, ttl_hours=settings.session_ttl_hours,
        user_agent=request.headers.get("user-agent", ""))
    audit_record(db, {"tenant_id": user.tenant_id, "key_name": f"user:{user.email}"},
                 "auth.login", "user", str(user.id), {"method": "saml"})
    db.flush()
    return {
        "session_token": token,
        "token_type": "session",
        "expires_at": session.expires_at.isoformat(),
        "user": user_dict(user),
        "tenant_id": str(user.tenant_id),
        "auth_method": "saml",
        "relay_state": relay,
    }
