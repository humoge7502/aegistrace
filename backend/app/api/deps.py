"""FastAPI dependencies: DB session, API-key auth, RBAC, rate limiting."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import Depends, Header, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.ratelimit import db_rate_limit_allow
from backend.app.core.security import hash_api_key
from backend.app.domain.enums import Role

ROLE_ORDER = {Role.VIEWER: 0, Role.AGENT: 1, Role.OPERATOR: 2, Role.ADMIN: 3}
LAST_USED_TOUCH_INTERVAL = timedelta(seconds=60)


def _rate_limit_ok(request: Request, subject: str) -> bool:
    """Token bucket by default; shared fixed-window counters when rate_limit_backend=db."""
    if getattr(request.app.state, "rate_limit_backend", "memory") == "db":
        try:
            return db_rate_limit_allow(
                request.app.state.session_factory, subject,
                int(getattr(request.app.state, "rate_limit_per_minute", 600)))
        except Exception:  # pragma: no cover - counter glitch must not lock out auth
            pass
    return request.app.state.rate_limiter.allow(subject)


def login_rate_ok(request: Request) -> bool:
    """Per-client-IP limit for unauthenticated login attempts (password + OIDC callback)."""
    host = getattr(getattr(request, "client", None), "host", None) or "unknown"
    subject = f"login:{host}"
    if getattr(request.app.state, "rate_limit_backend", "memory") == "db":
        try:
            per_minute = int(getattr(request.app.state.settings, "login_rate_limit_per_minute", 20))
            return db_rate_limit_allow(request.app.state.session_factory, subject, per_minute)
        except Exception:  # pragma: no cover - counter glitch must not block login checks
            pass
    limiter = getattr(request.app.state, "login_limiter", None)
    if limiter is None:
        return True
    return limiter.allow(subject)


def ai_summary_rate_ok(request: Request, tenant_id: str) -> bool:
    """Per-tenant limit for the paid outbound AI-summary provider call."""
    subject = f"ai-summary:{tenant_id}"
    per_minute = int(getattr(request.app.state.settings, "ai_summary_rate_per_minute", 12))
    if getattr(request.app.state, "rate_limit_backend", "memory") == "db":
        try:
            return db_rate_limit_allow(request.app.state.session_factory, subject, per_minute)
        except Exception:  # pragma: no cover - counter glitch must not block authenticated work
            pass
    limiter = getattr(request.app.state, "ai_summary_limiter", None)
    if limiter is None:
        return True
    return limiter.allow(subject)


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def get_db(request: Request):
    factory = request.app.state.session_factory
    db = factory()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def _session_auth(request: Request, db: Session, token: str) -> dict[str, Any]:
    """Authenticate a console session token (`ats_...`): server-side, expiring, revocable."""
    if not _rate_limit_ok(request, hash_api_key(token)[:16]):
        raise HTTPException(status_code=429, detail="rate limit exceeded")
    from backend.app.identity import service as identity
    resolved = identity.resolve_session(db, token)
    if resolved is None:
        raise HTTPException(status_code=401, detail="invalid or expired session")
    user, session = resolved
    return {"tenant_id": user.tenant_id, "role": Role(user.role),
            "key_name": f"user:{user.email}", "key_id": None,
            "user_id": str(user.id), "session_id": str(session.id),
            "auth_type": "session"}


def get_auth(
    request: Request,
    db: Session = Depends(get_db),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    """Authenticate via X-API-Key (or Bearer): machine API key or console session."""
    key_raw = x_api_key
    if key_raw is None and authorization and authorization.lower().startswith("bearer "):
        key_raw = authorization.split(" ", 1)[1]
    if not key_raw:
        raise HTTPException(status_code=401, detail="missing API key")

    if key_raw.startswith("ats_"):
        return _session_auth(request, db, key_raw)

    if not _rate_limit_ok(request, hash_api_key(key_raw)[:16]):
        raise HTTPException(status_code=429, detail="rate limit exceeded")

    row = db.execute(
        select(request.app.state.models.ApiKey).where(
            request.app.state.models.ApiKey.key_hash == hash_api_key(key_raw))
    ).scalar_one_or_none()
    if row is None or row.revoked_at is not None:
        raise HTTPException(status_code=401, detail="invalid or revoked API key")
    now = datetime.now(timezone.utc)
    if row.expires_at is not None and _aware(row.expires_at) <= now:
        raise HTTPException(status_code=401, detail="API key expired")

    # touch last_used_at at most once per minute per key (avoids a write per request)
    if row.last_used_at is None or now - _aware(row.last_used_at) > LAST_USED_TOUCH_INTERVAL:
        row.last_used_at = now

    return {"tenant_id": row.tenant_id, "role": Role(row.role), "key_name": row.name,
            "key_id": row.id, "user_id": None, "session_id": None, "auth_type": "api_key"}


def require_role(auth: dict, allowed: set[Role] | None = None, minimum: Role | None = None) -> None:
    if minimum is not None:
        if ROLE_ORDER[auth["role"]] < ROLE_ORDER[minimum]:
            raise HTTPException(status_code=403, detail=f"requires role {minimum.value} or above")
        return
    if allowed is not None and auth["role"] not in allowed:
        raise HTTPException(status_code=403, detail="insufficient role")


def tenant_uuid(auth: dict) -> uuid.UUID:
    return auth["tenant_id"]
