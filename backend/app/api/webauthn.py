"""WebAuthn / passkeys (card 002) — registration, passwordless + second-factor login.

Uses the ``webauthn`` library for CBOR/COSE parsing and full ceremony verification
(challenge, origin, RP ID, user presence, signature). Challenge state is stored
server-side (single-use, short TTL) in ``webauthn_challenges``. Sign counter
replay guard: an authenticator whose ``sign_count`` goes backwards rejects the
login and requires re-enrollment.

Endpoints (``/api/v1``):
  GET    /auth/webauthn/config                  public feature/config probe
  POST   /auth/webauthn/register/options        session user -> creation options
  POST   /auth/webauthn/register/verify         session user -> store credential
  GET    /auth/webauthn/passkeys                session user -> list credentials
  DELETE /auth/webauthn/passkeys/{ident}        session user -> remove credential
  POST   /auth/webauthn/login/options           public -> request options
  POST   /auth/webauthn/login/verify            public -> session token
"""

from __future__ import annotations

import uuid
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.api.common import audit_record
from backend.app.api.deps import get_auth, get_db, login_rate_ok
from backend.app.domain import models
from backend.app.identity import service as identity
from backend.app.identity.service import now_utc

router = APIRouter(prefix="/api/v1", tags=["identity"])

_CHALLENGE_TTL_MINUTES = 5


class RegisterVerifyIn(BaseModel):
    credential: dict = Field(...)
    name: str = Field(default="passkey", max_length=120)


class LoginVerifyIn(BaseModel):
    credential: dict = Field(...)


def _settings(request: Request):
    return request.app.state.settings


def _rp_and_origin(request: Request) -> tuple[str, str]:
    """Resolve RP ID and expected origin (config first, then request host)."""
    settings = _settings(request)
    host = request.headers.get("host") or "localhost"
    hostname = host.split(":")[0]
    rp_id = settings.webauthn_rp_id or hostname
    origin = settings.webauthn_origin
    if not origin:
        scheme = request.headers.get("x-forwarded-proto") or request.url.scheme or "http"
        port = ""
        if ":" in host:
            port = ":" + host.split(":", 1)[1]
        origin = f"{scheme}://{hostname}{port}"
    return rp_id, origin


def _require_session_user(db: Session, auth: dict) -> models.User:
    if auth.get("auth_type") != "session" or not auth.get("user_id"):
        raise HTTPException(status_code=422, detail="this action requires a signed-in user session")
    user = db.get(models.User, uuid.UUID(auth["user_id"]))
    if user is None:
        raise HTTPException(status_code=404, detail="user not found")
    return user


def _b64url_encode(raw: bytes) -> str:
    import base64
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(value: str) -> bytes:
    import base64
    pad = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + pad)


def _store_challenge(db: Session, *, challenge: str, kind: str,
                     user_id: uuid.UUID | None, rp_id: str, origin: str) -> None:
    row = models.WebAuthnChallenge(
        challenge=challenge, kind=kind, user_id=user_id, rp_id=rp_id, origin=origin,
        expires_at=now_utc() + timedelta(minutes=_CHALLENGE_TTL_MINUTES),
    )
    db.add(row)
    db.flush()


def _consume_challenge(db: Session, *, challenge: str, kind: str,
                       user_id: uuid.UUID | None = None) -> models.WebAuthnChallenge:
    """Atomically pop a single-use challenge; validates kind, user and expiry."""
    row = db.get(models.WebAuthnChallenge, challenge)
    if row is None or row.kind != kind:
        raise HTTPException(status_code=400, detail="invalid or already-used WebAuthn challenge")
    if user_id is not None and row.user_id != user_id:
        raise HTTPException(status_code=400, detail="WebAuthn challenge does not belong to this user")
    expires = row.expires_at
    if expires.tzinfo is None:  # SQLite returns naive datetimes; stored as UTC
        expires = expires.replace(tzinfo=now_utc().tzinfo)
    db.delete(row)
    db.flush()
    if expires <= now_utc():
        db.commit()
        raise HTTPException(status_code=400, detail="WebAuthn challenge expired; restart the ceremony")
    db.commit()  # consume durably before verification so a failed verify cannot replay
    return row


@router.get("/auth/webauthn/config", tags=["identity"])
def webauthn_config(request: Request):
    rp_id, origin = _rp_and_origin(request)
    return {
        "enabled": True,
        "rp_id": rp_id,
        "rp_name": _settings(request).webauthn_rp_name,
        "origin": origin,
    }


@router.post("/auth/webauthn/register/options", tags=["identity"])
def register_options(request: Request, db: Session = Depends(get_db),
                     auth: dict = Depends(get_auth)):
    """Start passkey enrollment for the signed-in user (session required)."""
    user = _require_session_user(db, auth)
    from webauthn import generate_registration_options, options_to_json
    from webauthn.helpers.structs import (
        AuthenticatorSelectionCriteria,
        PublicKeyCredentialDescriptor,
        ResidentKeyRequirement,
        UserVerificationRequirement,
    )

    settings = _settings(request)
    rp_id, origin = _rp_and_origin(request)
    existing = identity.list_user_passkeys(db, user.id)
    exclude = [PublicKeyCredentialDescriptor(id=_b64url_decode(p.credential_id))
               for p in existing if p.credential_id]
    options = generate_registration_options(
        rp_id=rp_id,
        rp_name=settings.webauthn_rp_name,
        user_id=str(user.id).encode("utf-8"),
        user_name=user.email,
        user_display_name=user.name or user.email,
        exclude_credentials=exclude,
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.PREFERRED,
            user_verification=UserVerificationRequirement.PREFERRED,
        ),
    )
    challenge_b64 = _b64url_encode(options.challenge)
    _store_challenge(db, challenge=challenge_b64, kind="register",
                     user_id=user.id, rp_id=rp_id, origin=origin)
    return {"options": options_to_json(options), "challenge": challenge_b64,
            "rp_id": rp_id, "origin": origin}


@router.post("/auth/webauthn/register/verify", tags=["identity"])
def register_verify(body: RegisterVerifyIn, request: Request, db: Session = Depends(get_db),
                    auth: dict = Depends(get_auth)):
    user = _require_session_user(db, auth)
    from webauthn import verify_registration_response
    from webauthn.helpers.exceptions import InvalidRegistrationResponse

    credential = body.credential
    client_challenge = None
    try:
        import base64, json
        cd = json.loads(base64.urlsafe_b64decode(
            credential["response"]["clientDataJSON"] + "=" * (-len(credential["response"]["clientDataJSON"]) % 4)))
        client_challenge = cd.get("challenge")
    except Exception:
        client_challenge = None
    if not client_challenge:
        raise HTTPException(status_code=400, detail="missing clientDataJSON challenge")
    row = _consume_challenge(db, challenge=client_challenge, kind="register", user_id=user.id)
    try:
        verified = verify_registration_response(
            credential=credential,
            expected_challenge=_b64url_decode(row.challenge),
            expected_rp_id=row.rp_id,
            expected_origin=row.origin,
            require_user_presence=True,
        )
    except InvalidRegistrationResponse as exc:
        raise HTTPException(status_code=400, detail=f"passkey registration rejected: {exc}")
    except Exception as exc:  # noqa: BLE001 - malformed credential
        raise HTTPException(status_code=400, detail=f"passkey registration rejected: {exc}")

    credential_id = _b64url_encode(verified.credential_id)
    if db.execute(select(models.UserPasskey).where(
            models.UserPasskey.credential_id == credential_id)).scalar_one_or_none() is not None:
        raise HTTPException(status_code=409, detail="this passkey is already registered")
    pk_b64 = _b64url_encode(verified.credential_public_key)
    transports = credential.get("transports") or credential.get("response", {}).get("transports") or []
    if not isinstance(transports, list):
        transports = []
    row_pk = models.UserPasskey(
        tenant_id=user.tenant_id, user_id=user.id, credential_id=credential_id,
        public_key=pk_b64, sign_count=int(verified.sign_count or 0),
        transports=transports, name=(body.name or "passkey")[:120],
        aaguid=str(verified.aaguid or "")[:64], backed_up=bool(getattr(verified, "credential_backed_up", False)),
    )
    db.add(row_pk)
    db.flush()
    audit_record(db, auth, "user.passkey_register", "user_passkey", str(row_pk.id),
                 {"credential_id": credential_id, "name": row_pk.name})
    return identity.passkey_dict(row_pk)


@router.get("/auth/webauthn/passkeys", tags=["identity"])
def list_passkeys(db: Session = Depends(get_db), auth: dict = Depends(get_auth)):
    user = _require_session_user(db, auth)
    return [identity.passkey_dict(p) for p in identity.list_user_passkeys(db, user.id)]


@router.delete("/auth/webauthn/passkeys/{ident}", tags=["identity"])
def delete_passkey(ident: str, db: Session = Depends(get_db), auth: dict = Depends(get_auth)):
    user = _require_session_user(db, auth)
    try:
        pk = db.get(models.UserPasskey, uuid.UUID(ident))
    except ValueError:
        raise HTTPException(status_code=404, detail="passkey not found")
    if pk is None or pk.user_id != user.id:
        raise HTTPException(status_code=404, detail="passkey not found")
    db.delete(pk)
    audit_record(db, auth, "user.passkey_delete", "user_passkey", ident, {})
    db.flush()
    return {"ok": True, "deleted": ident}


@router.post("/auth/webauthn/login/options", tags=["identity"])
def login_options(request: Request, email: str | None = None,
                  db: Session = Depends(get_db)):
    """Start passkey sign-in. With an email, only that user's credentials are allowed."""
    from webauthn import generate_authentication_options
    from webauthn.helpers.structs import PublicKeyCredentialDescriptor

    rp_id, origin = _rp_and_origin(request)
    allow = []
    user_id = None
    if email:
        user = identity.find_user_by_email(db, email)
        if user is not None and user.status.value == "active":
            user_id = user.id
            allow = [PublicKeyCredentialDescriptor(id=_b64url_decode(p.credential_id))
                     for p in identity.list_user_passkeys(db, user.id) if p.credential_id]
    options = generate_authentication_options(
        rp_id=rp_id,
        allow_credentials=allow or None,
    )
    challenge_b64 = _b64url_encode(options.challenge)
    _store_challenge(db, challenge=challenge_b64, kind="authenticate",
                     user_id=user_id, rp_id=rp_id, origin=origin)
    return {"options": options.model_dump(mode="json") if hasattr(options, "model_dump")
            else {"challenge": challenge_b64, "rpId": rp_id},
            "challenge": challenge_b64, "rp_id": rp_id, "origin": origin}


@router.post("/auth/webauthn/login/verify", tags=["identity"])
def login_verify(body: LoginVerifyIn, request: Request, db: Session = Depends(get_db)):
    """Verify a WebAuthn assertion and issue a console session token."""
    if not login_rate_ok(request):
        raise HTTPException(status_code=429, detail="too many login attempts; try again later")
    from webauthn import verify_authentication_response
    from webauthn.helpers.exceptions import InvalidAuthenticationResponse

    credential = body.credential
    try:
        import base64, json
        raw_id = credential.get("id") or credential.get("rawId") or ""
        cd_b64 = credential.get("response", {}).get("clientDataJSON", "")
        cd = json.loads(base64.urlsafe_b64decode(cd_b64 + "=" * (-len(cd_b64) % 4)))
        client_challenge = cd.get("challenge")
    except Exception:
        raise HTTPException(status_code=400, detail="malformed WebAuthn assertion")
    if not client_challenge:
        raise HTTPException(status_code=400, detail="missing clientDataJSON challenge")
    cred_id = raw_id
    if not cred_id:
        raise HTTPException(status_code=400, detail="missing credential id")
    passkey = db.execute(select(models.UserPasskey).where(
        models.UserPasskey.credential_id == cred_id)).scalar_one_or_none()
    if passkey is None:
        raise HTTPException(status_code=401, detail="unknown passkey")
    user = db.get(models.User, passkey.user_id)
    if user is None or user.status.value != "active":
        raise HTTPException(status_code=401, detail="account is disabled")
    row = _consume_challenge(db, challenge=client_challenge, kind="authenticate")
    settings = _settings(request)
    try:
        verified = verify_authentication_response(
            credential=credential,
            expected_challenge=_b64url_decode(row.challenge),
            expected_rp_id=row.rp_id,
            expected_origin=row.origin,
            credential_public_key=_b64url_decode(passkey.public_key),
            credential_current_sign_count=int(passkey.sign_count or 0),
            require_user_verification=False,
        )
    except InvalidAuthenticationResponse as exc:
        raise HTTPException(status_code=401, detail=f"passkey authentication rejected: {exc}")
    except Exception as exc:  # noqa: BLE001 - malformed assertion
        raise HTTPException(status_code=401, detail=f"passkey authentication rejected: {exc}")
    new_count = int(verified.new_sign_count or 0)
    if new_count < int(passkey.sign_count or 0):  # replay / cloned-authenticator guard
        raise HTTPException(status_code=401, detail="passkey sign counter went backwards (possible clone)")
    passkey.sign_count = new_count
    passkey.last_used_at = now_utc()
    passkey.backed_up = bool(getattr(verified, "credential_backed_up", passkey.backed_up))
    identity.clear_login_failures(user)
    token, session = identity.create_session(
        db, user, ttl_hours=settings.session_ttl_hours,
        user_agent=request.headers.get("user-agent", ""))
    audit_record(db, {"tenant_id": user.tenant_id, "key_name": f"user:{user.email}"},
                 "auth.login", "user", str(user.id),
                 {"method": "webauthn", "credential_id": passkey.credential_id})
    db.flush()
    return {
        "session_token": token,
        "token_type": "session",
        "expires_at": session.expires_at.isoformat(),
        "user": identity.user_dict(user),
        "tenant_id": str(user.tenant_id),
        "auth_method": "webauthn",
    }
