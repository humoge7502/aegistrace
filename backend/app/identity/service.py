"""Identity services: console users and server-side sessions."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.passwords import hash_password, verify_password
from backend.app.core import totp as totp_core
from backend.app.domain import models
from backend.app.domain.enums import AuthProvider, UserStatus

SESSION_TOKEN_PREFIX = "ats_"
_LAST_SEEN_TOUCH_INTERVAL = timedelta(seconds=60)

# Pre-computed dummy hash so unknown-email logins still pay the scrypt cost.
_DUMMY_HASH = hash_password("timing-equalisation-dummy-password")


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def normalize_email(email: str) -> str:
    return email.strip().lower()


def user_dict(u: models.User) -> dict:
    return {
        "id": str(u.id),
        "email": u.email,
        "name": u.name,
        "role": u.role.value,
        "auth_provider": u.auth_provider.value,
        "status": u.status.value,
        "has_password": u.password_hash is not None,
        "mfa_enabled": bool(u.totp_enabled),
        "mfa_pending": bool(u.totp_secret and not u.totp_enabled),
        "created_at": u.created_at.isoformat() if u.created_at else None,
        "last_login_at": u.last_login_at.isoformat() if u.last_login_at else None,
    }


def passkey_dict(p: models.UserPasskey) -> dict:
    return {
        "id": str(p.id),
        "credential_id": p.credential_id,
        "name": p.name,
        "transports": p.transports or [],
        "aaguid": p.aaguid,
        "backed_up": bool(p.backed_up),
        "sign_count": int(p.sign_count or 0),
        "created_at": p.created_at.isoformat() if p.created_at else None,
        "last_used_at": p.last_used_at.isoformat() if p.last_used_at else None,
    }


def list_user_passkeys(db: Session, user_id: uuid.UUID) -> list[models.UserPasskey]:
    return list(db.execute(
        select(models.UserPasskey).where(models.UserPasskey.user_id == user_id)
        .order_by(models.UserPasskey.created_at.asc())
    ).scalars().all())


def session_dict(s: models.UserSession, email: str | None = None) -> dict:
    return {
        "id": str(s.id),
        "user_id": str(s.user_id),
        "email": email,
        "created_at": s.created_at.isoformat() if s.created_at else None,
        "expires_at": s.expires_at.isoformat() if s.expires_at else None,
        "revoked_at": s.revoked_at.isoformat() if s.revoked_at else None,
        "last_seen_at": s.last_seen_at.isoformat() if s.last_seen_at else None,
        "user_agent": s.user_agent,
    }


def active_admin_users(db: Session, tenant_id: uuid.UUID,
                       exclude_id: uuid.UUID | None = None) -> int:
    rows = db.execute(
        select(models.User).where(
            models.User.tenant_id == tenant_id,
            models.User.role == models.Role.ADMIN,
            models.User.status == UserStatus.ACTIVE,
        )
    ).scalars().all()
    return sum(1 for u in rows if u.id != exclude_id)


def find_user_by_email(db: Session, email: str) -> models.User | None:
    return db.execute(
        select(models.User).where(models.User.email == normalize_email(email))
    ).scalar_one_or_none()


def create_local_user(db: Session, tenant_id: uuid.UUID, *, email: str, name: str,
                      role: models.Role, password: str | None) -> tuple[models.User, str | None]:
    """Create a local user. Returns (user, initial_password_or_None)."""
    from backend.app.core.passwords import generate_password, validate_password_strength
    email_n = normalize_email(email)
    raw_password: str | None = None
    if password is None:
        raw_password = generate_password()
        password = raw_password
    else:
        validate_password_strength(password)
    user = models.User(
        tenant_id=tenant_id, email=email_n, name=name, role=role,
        password_hash=hash_password(password), auth_provider=AuthProvider.LOCAL,
        status=UserStatus.ACTIVE,
    )
    db.add(user)
    db.flush()
    return user, raw_password


def set_password(user: models.User, password: str) -> None:
    user.password_hash = hash_password(password)
    user.auth_provider = AuthProvider.LOCAL


def authenticate_password(db: Session, email: str, password: str) -> models.User | None:
    """Verify email + password. Uniform failure for unknown, wrong-password, disabled."""
    user = find_user_by_email(db, email)
    if user is None or not user.password_hash:
        verify_password(password, _DUMMY_HASH)  # keep timing comparable
        return None
    if not verify_password(password, user.password_hash):
        return None
    if user.status != UserStatus.ACTIVE:
        return None
    return user


# --- per-account lockout -----------------------------------------------------------------


def user_is_locked(user: models.User, now: datetime | None = None) -> bool:
    if user.locked_until is None:
        return False
    return _aware(user.locked_until) > (now or now_utc())


def record_login_failure(db: Session, user: models.User, *, max_failures: int,
                         lockout_minutes: int) -> None:
    """Count a failed password/MFA attempt; lock the account at the threshold.
    Caller must commit before raising so the counter survives the request rollback."""
    user.failed_login_count = int(user.failed_login_count or 0) + 1
    if user.failed_login_count >= max(1, max_failures):
        user.locked_until = now_utc() + timedelta(minutes=max(1, lockout_minutes))
        user.failed_login_count = 0
    db.flush()


def clear_login_failures(user: models.User) -> None:
    user.failed_login_count = 0
    user.locked_until = None


# --- TOTP MFA recovery codes ---------------------------------------------------------------


def _recovery_hash(code: str) -> str:
    normalized = "".join(ch for ch in code.strip().lower() if ch.isalnum())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def generate_recovery_codes(user: models.User, count: int = 8) -> list[str]:
    """Create single-use recovery codes, store only SHA-256 hashes, return plaintext once."""
    plain: list[str] = []
    entries: list[dict] = []
    for _ in range(count):
        raw = secrets.token_hex(5).upper()  # 10 hex chars
        code = f"{raw[:5]}-{raw[5:]}"
        plain.append(code)
        entries.append({"hash": _recovery_hash(code), "used": False})
    user.recovery_codes = entries
    return plain


def consume_recovery_code(user: models.User, code: str) -> bool:
    """Mark a matching unused recovery code as used. Returns True on success."""
    if not code or not user.recovery_codes:
        return False
    candidate = _recovery_hash(code)
    entries = [dict(e) for e in user.recovery_codes if isinstance(e, dict)]
    for entry in entries:
        if not entry.get("used") and hmac.compare_digest(str(entry.get("hash", "")), candidate):
            entry["used"] = True
            user.recovery_codes = entries  # reassign so SQLAlchemy persists the JSON change
            return True
    return False


def clear_mfa(user: models.User) -> None:
    user.totp_secret = None
    user.totp_enabled = False
    user.totp_last_used_step = None
    user.recovery_codes = []


def set_totp_secret(user: models.User, plaintext_secret: str, settings=None) -> None:
    """Persist a TOTP secret encrypted at rest (`enc:v1:...`)."""
    user.totp_secret = totp_core.encrypt_secret(plaintext_secret, settings=settings)


def get_totp_secret(user: models.User, settings=None) -> str | None:
    """Return the decrypted TOTP secret for verification (legacy plaintext accepted)."""
    return totp_core.decrypt_secret(user.totp_secret, settings=settings)


def create_session(db: Session, user: models.User, *, ttl_hours: int,
                   user_agent: str = "") -> tuple[str, models.UserSession]:
    token = SESSION_TOKEN_PREFIX + secrets.token_urlsafe(32)
    session = models.UserSession(
        tenant_id=user.tenant_id, user_id=user.id,
        token_hash=hashlib.sha256(token.encode("utf-8")).hexdigest(),
        user_agent=(user_agent or "")[:240],
        expires_at=now_utc() + timedelta(hours=max(1, int(ttl_hours))),
    )
    db.add(session)
    user.last_login_at = now_utc()
    db.flush()
    return token, session


def resolve_session(db: Session, token: str) -> tuple[models.User, models.UserSession] | None:
    """Return (user, session) for a valid, unexpired, unrevoked session token."""
    if not token.startswith(SESSION_TOKEN_PREFIX):
        return None
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    session = db.execute(
        select(models.UserSession).where(models.UserSession.token_hash == token_hash)
    ).scalar_one_or_none()
    if session is None or session.revoked_at is not None:
        return None
    now = now_utc()
    if _aware(session.expires_at) <= now:
        return None
    user = db.get(models.User, session.user_id)
    if user is None or user.status != UserStatus.ACTIVE:
        return None
    if session.last_seen_at is None or now - _aware(session.last_seen_at) > _LAST_SEEN_TOUCH_INTERVAL:
        session.last_seen_at = now
    return user, session


def revoke_session(session: models.UserSession) -> None:
    if session.revoked_at is None:
        session.revoked_at = now_utc()


def revoke_user_sessions(db: Session, user_id: uuid.UUID,
                         except_session_id: uuid.UUID | None = None) -> int:
    rows = db.execute(
        select(models.UserSession).where(
            models.UserSession.user_id == user_id,
            models.UserSession.revoked_at.is_(None),
        )
    ).scalars().all()
    n = 0
    for s in rows:
        if except_session_id is not None and s.id == except_session_id:
            continue
        s.revoked_at = now_utc()
        n += 1
    return n
