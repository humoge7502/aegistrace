"""RFC 6238 TOTP (HMAC-SHA1, 6 digits, 30-second steps) — stdlib only.

Secrets are 160-bit random values encoded as base32 without padding (the format
authenticator apps consume). Verification accepts ±1 step (±30 s) for clock skew
and compares in constant time. This implements the common subset used by
Google Authenticator / 1Password / Authy; no QR code rendering is done server-side
(clients get an `otpauth://` provisioning URI).
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote

from backend.app.core import security as _sec

DIGITS = 6
PERIOD_SECONDS = 30
SECRET_BYTES = 20
ISSUER = "AegisTrace"


def generate_secret() -> str:
    return base64.b32encode(secrets.token_bytes(SECRET_BYTES)).decode("ascii").rstrip("=")


# --- secret-at-rest encryption helpers (transparent, legacy-plaintext safe) ---

def encrypt_secret(secret: str, settings=None) -> str:
    """Encrypt a TOTP shared secret for storage (`enc:v1:...`)."""
    key = _sec.load_totp_encryption_key(settings)
    return _sec.encrypt_secret(secret, key=key)


def decrypt_secret(value: str | None, settings=None) -> str | None:
    """Decrypt a stored TOTP secret; legacy plaintext values pass through unchanged.

    Encrypted values that cannot be decrypted (wrong key / tampered) return None
    so callers fail closed instead of treating ciphertext as a valid secret.
    """
    if not value:
        return None
    if not _sec.is_encrypted_secret(value):
        return value  # legacy plaintext secret (pre-encryption rows)
    try:
        return _sec.decrypt_secret(value, key=_sec.load_totp_encryption_key(settings))
    except (_sec.SecretCryptoError, ValueError):
        return None


def _resolve_secret(secret: str | None) -> str | None:
    return decrypt_secret(secret)


def _decode_secret(secret: str) -> bytes:
    cleaned = "".join(secret.split()).upper().rstrip("=")
    pad = "=" * (-len(cleaned) % 8)
    return base64.b32decode(cleaned + pad, casefold=True)


def totp_code(secret: str, at_time: float | None = None,
              period: int = PERIOD_SECONDS, digits: int = DIGITS) -> str:
    """Deterministic TOTP code for a secret at a given unix time."""
    resolved = _resolve_secret(secret)
    if resolved is None:
        raise ValueError("TOTP secret unavailable")
    counter = int((time.time() if at_time is None else at_time) // period)
    digest = hmac.new(_decode_secret(resolved), struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = (struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF) % (10 ** digits)
    return str(value).zfill(digits)


def verify_totp_step(secret: str | None, code: str | None, at_time: float | None = None,
                     window: int = 1) -> int | None:
    """Verify a TOTP code within ±window steps; return the matched time-step counter.

    Returns None for malformed or non-matching codes. Callers can store the returned
    step to reject replays of the same code (`totp_last_used_step`).
    Encrypted secrets (`enc:v1:...`) are decrypted transparently; legacy plaintext
    values remain accepted."""
    resolved = _resolve_secret(secret)
    if not resolved or not code:
        return None
    candidate = code.strip().replace(" ", "")
    if len(candidate) != DIGITS or not candidate.isdigit():
        return None
    base = time.time() if at_time is None else at_time
    try:
        for delta in range(-window, window + 1):
            step_time = base + delta * PERIOD_SECONDS
            expected = totp_code(resolved, at_time=step_time)
            if hmac.compare_digest(expected, candidate):
                return int(step_time // PERIOD_SECONDS)
    except (ValueError, TypeError, binascii.Error):
        return None
    return None


def verify_totp(secret: str | None, code: str | None, at_time: float | None = None,
                window: int = 1) -> bool:
    """Verify a TOTP code within ±window steps. Malformed inputs return False."""
    return verify_totp_step(secret, code, at_time=at_time, window=window) is not None


def provisioning_uri(secret: str, account: str, issuer: str = ISSUER) -> str:
    """otpauth:// URI for authenticator apps (render as QR client-side if desired)."""
    label = quote(f"{issuer}:{account}", safe="")
    return (f"otpauth://totp/{label}?secret={secret}&issuer={quote(issuer, safe='')}"
            f"&algorithm=SHA1&digits={DIGITS}&period={PERIOD_SECONDS}")
