"""Identity services: console users and server-side sessions."""

from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.passwords import hash_password, verify_password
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
        "created_at": u.created_at.isoformat() if u.created_at else None,
        "last_login_at": u.last_login_at.isoformat() if u.last_login_at else None,
    }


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
