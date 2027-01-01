"""Signing-key registry and lifecycle (Ed25519).

Private keys never enter the database, logs or API responses. The registry stores
only public PEMs and the *filename* of the private key on disk. Rotation retires
the previous active key (old signatures still verify); revocation marks a key as
distrusted (anything it signed no longer verifies).
"""

from __future__ import annotations

import secrets
from datetime import datetime, timezone

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.config import Settings
from backend.app.core.crypto import load_or_create_key, public_key_pem
from backend.app.domain import models
from backend.app.domain.enums import KeyStatus


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _pub_str(key: Ed25519PrivateKey) -> str:
    return public_key_pem(key).decode("ascii")


def _injected_pem(settings: Settings) -> str | None:
    mode = (getattr(settings, "signer_mode", "local") or "local").strip().lower()
    if mode in ("pem", "external"):
        return getattr(settings, "signer_key_pem", None)
    return None


def ensure_registry(session: Session, settings: Settings) -> models.SigningKey:
    """Register the configured/initial key in the registry (idempotent)."""
    row = session.get(models.SigningKey, settings.key_id)
    if row is not None:
        return row
    injected = _injected_pem(settings)
    if injected:
        from backend.app.evidence.signer import load_private_key_pem
        key = load_private_key_pem(injected)
        private_file = None
    else:
        key = load_or_create_key(settings.signing_key_path)
        private_file = settings.signing_key_path.name
    row = models.SigningKey(
        key_id=settings.key_id,
        algorithm="ed25519",
        public_pem=_pub_str(key),
        private_key_file=private_file,
        status=KeyStatus.ACTIVE,
    )
    session.add(row)
    session.flush()
    return row


def active_key_row(session: Session) -> models.SigningKey | None:
    return session.execute(
        select(models.SigningKey)
        .where(models.SigningKey.status == KeyStatus.ACTIVE)
        .order_by(models.SigningKey.created_at.desc(), models.SigningKey.key_id.desc())
    ).scalars().first()


def _key_path(settings: Settings, row: models.SigningKey):
    keys_dir = settings.signing_key_path.parent
    if row.private_key_file:
        return keys_dir / row.private_key_file
    if row.key_id == settings.key_id:
        return settings.signing_key_path
    return keys_dir / f"{row.key_id}.pem"


def load_private_key(settings: Settings, row: models.SigningKey) -> Ed25519PrivateKey:
    injected = _injected_pem(settings)
    if row.private_key_file is None and row.key_id == settings.key_id and injected:
        from backend.app.evidence.signer import load_private_key_pem
        key = load_private_key_pem(injected)
        if public_key_pem(key).decode("ascii") != row.public_pem:
            raise ValueError(f"injected signer key does not match registered key {row.key_id}")
        return key
    path = _key_path(settings, row)
    if not path.exists():
        raise FileNotFoundError(f"private key for {row.key_id} is not present on this host")
    raw = path.read_bytes()
    key = serialization.load_pem_private_key(raw, password=None)
    if not isinstance(key, Ed25519PrivateKey):
        raise ValueError(f"signing key {row.key_id} is not Ed25519")
    return key


def get_active_signer(session: Session, settings: Settings, cache: dict | None = None):
    """Return (private_key, key_id) for the active registry key.

    `cache` maps key_id -> private key object so repeated signings on a hot path
    do not re-read the PEM file. Rotation changes the active key_id, which
    naturally misses the cache."""
    row = active_key_row(session)
    if row is None:
        row = ensure_registry(session, settings)
    key = None
    if cache is not None:
        key = cache.get(row.key_id)
    if key is None:
        key = load_private_key(settings, row)
        if cache is not None:
            cache[row.key_id] = key
    return key, row.key_id


def rotate_key(session: Session, settings: Settings, actor: str = "admin") -> models.SigningKey:
    now = _utcnow()
    for old in session.execute(
        select(models.SigningKey).where(models.SigningKey.status == KeyStatus.ACTIVE)
    ).scalars().all():
        old.status = KeyStatus.RETIRED
        old.retired_at = now

    key_id = f"at-key-{now.strftime('%Y%m%d%H%M%S')}-{secrets.token_hex(3)}"
    new_key = Ed25519PrivateKey.generate()
    pem = new_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    keys_dir = settings.signing_key_path.parent
    keys_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{key_id}.pem"
    path = keys_dir / filename
    path.write_bytes(pem)
    try:
        path.chmod(0o600)
    except OSError:  # pragma: no cover - Windows best effort
        pass

    row = models.SigningKey(
        key_id=key_id, algorithm="ed25519", public_pem=_pub_str(new_key),
        private_key_file=filename, status=KeyStatus.ACTIVE,
    )
    session.add(row)
    session.flush()
    return row


def revoke_key(session: Session, key_id: str, reason: str) -> models.SigningKey | None:
    row = session.get(models.SigningKey, key_id)
    if row is None:
        return None
    row.status = KeyStatus.REVOKED
    row.revoked_at = _utcnow()
    row.revoked_reason = reason
    return row


def resolve_public_key(session: Session, key_id: str) -> bytes | None:
    row = session.get(models.SigningKey, key_id)
    if row is None:
        return None
    return row.public_pem.encode("ascii")


def key_state(session: Session, key_id: str) -> str | None:
    row = session.get(models.SigningKey, key_id)
    return row.status.value if row else None


def list_keys(session: Session) -> list[dict]:
    rows = session.execute(
        select(models.SigningKey).order_by(models.SigningKey.created_at.desc())
    ).scalars().all()
    return [key_dict(r, include_public=False) for r in rows]


def key_dict(row: models.SigningKey, include_public: bool = True) -> dict:
    d = {
        "key_id": row.key_id,
        "algorithm": row.algorithm,
        "status": row.status.value,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "retired_at": row.retired_at.isoformat() if row.retired_at else None,
        "revoked_at": row.revoked_at.isoformat() if row.revoked_at else None,
        "revoked_reason": row.revoked_reason,
    }
    if include_public:
        d["public_key_pem"] = row.public_pem
    return d
