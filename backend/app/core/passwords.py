"""Password hashing and verification for local console users.

Uses scrypt (stdlib `hashlib.scrypt`) with a per-password random salt. Storage
format: `scrypt$<n>$<r>$<p>$<salt_b64>$<hash_b64>`. Verification parses the stored
parameters so cost can be raised later without invalidating existing hashes.
No third-party dependency; constant-time comparison via `hmac.compare_digest`.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets

N = 2 ** 14
R = 8
P = 1
DKLEN = 32
SALT_BYTES = 16
MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_LENGTH = 256


class WeakPassword(ValueError):
    pass


def validate_password_strength(password: str) -> None:
    if not isinstance(password, str):
        raise WeakPassword("password must be a string")
    if len(password) < MIN_PASSWORD_LENGTH:
        raise WeakPassword(f"password must be at least {MIN_PASSWORD_LENGTH} characters")
    if len(password) > MAX_PASSWORD_LENGTH:
        raise WeakPassword(f"password must be at most {MAX_PASSWORD_LENGTH} characters")


def generate_password(length: int = 20) -> str:
    """URL-safe random password for admin-created users / resets (shown once)."""
    return secrets.token_urlsafe(length)[:length]


def _derive(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=DKLEN)


def hash_password(password: str) -> str:
    validate_password_strength(password)
    salt = secrets.token_bytes(SALT_BYTES)
    digest = _derive(password, salt, N, R, P)
    return "scrypt${}${}${}${}${}".format(
        N, R, P,
        base64.b64encode(salt).decode("ascii"),
        base64.b64encode(digest).decode("ascii"),
    )


def verify_password(password: str, stored: str | None) -> bool:
    """Constant-time verification; malformed/None stored hashes always fail."""
    if not stored or not isinstance(password, str):
        return False
    try:
        scheme, n_s, r_s, p_s, salt_b64, hash_b64 = stored.split("$")
        if scheme != "scrypt":
            return False
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(hash_b64)
        actual = _derive(password, salt, int(n_s), int(r_s), int(p_s))
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False
