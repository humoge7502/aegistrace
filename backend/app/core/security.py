"""API-key authentication, rate limiting, and redaction helpers."""

from __future__ import annotations

import base64
import hashlib
import os
import re
import secrets
import threading
import time
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

# --- API keys ---------------------------------------------------------------

KEY_PREFIX = "at"


def generate_api_key() -> str:
    return f"{KEY_PREFIX}_{secrets.token_urlsafe(32)}"


def key_prefix(key: str) -> str:
    return key[:10]


def hash_api_key(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


# --- redaction (defense in depth; the SDK already hashes by default) --------

CONTENT_KEYS = {"content", "text", "body", "message", "messages", "prompt", "documents",
                "document", "args", "arguments", "input", "output_text", "value"}

_SECRET_PATTERNS = [
    re.compile(r"(?i)(api[_-]?key|secret|token|password|passwd|authorization)\s*[:=]\s*\S+"),
    re.compile(r"sk-[A-Za-z0-9_-]{16,}"),  # OpenAI-style keys
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
]


def looks_like_secret(value: str) -> bool:
    return any(p.search(value) for p in _SECRET_PATTERNS)


def hash_content_value(value: str) -> str:
    return "sha256:" + hashlib.sha256(value.encode("utf-8")).hexdigest()


def redact_strings(obj: object) -> object:
    """Replace secret-looking strings with a marker (used on metadata, not content)."""
    if isinstance(obj, str):
        if looks_like_secret(obj):
            return "[REDACTED]"
        return obj
    if isinstance(obj, dict):
        return {k: redact_strings(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [redact_strings(v) for v in obj]
    return obj


# --- rate limiting (single-instance token bucket per API key) ----------------

class TokenBucket:
    def __init__(self, per_minute: int) -> None:
        self.capacity = max(1, per_minute)
        self.tokens = float(self.capacity)
        self.refill_rate = self.capacity / 60.0
        self.updated = time.monotonic()
        self._lock = threading.Lock()

    def allow(self) -> bool:
        with self._lock:
            now = time.monotonic()
            self.tokens = min(self.capacity, self.tokens + (now - self.updated) * self.refill_rate)
            self.updated = now
            if self.tokens >= 1.0:
                self.tokens -= 1.0
                return True
            return False


class RateLimiter:
    MAX_BUCKETS = 10_000  # unauthenticated key strings must not grow memory unbounded

    def __init__(self, per_minute: int) -> None:
        self.per_minute = per_minute
        self._buckets: dict[str, TokenBucket] = {}
        self._lock = threading.Lock()

    def allow(self, subject: str) -> bool:
        with self._lock:
            bucket = self._buckets.get(subject)
            if bucket is None:
                if len(self._buckets) >= self.MAX_BUCKETS:
                    # Evict only the oldest ~10% (FIFO/LRU-ish) instead of clearing all
                    # buckets (clearing all resets rate limits for every active client
                    # simultaneously — a DoS bypass vector).
                    evict_n = max(1, self.MAX_BUCKETS // 10)
                    for _ in range(evict_n):
                        oldest = next(iter(self._buckets))
                        self._buckets.pop(oldest, None)
                bucket = TokenBucket(self.per_minute)
                self._buckets[subject] = bucket
            else:
                # Move to end to approximate LRU ordering under dict insertion order
                self._buckets.pop(subject)
                self._buckets[subject] = bucket
        return bucket.allow()


# --- symmetric at-rest encryption (TOTP secrets) -----------------------------
# AES-256-GCM with a random 96-bit nonce per payload. Ciphertext format:
#   enc:v1:<urlsafe-b64(nonce[12] || ciphertext || tag[16])>
# Key precedence: explicit base64 32-byte env key, else a persisted dev fallback
# file (backend/keys/totp.key, created once with 0600 best-effort perms).

ENC_PREFIX = "enc:v1:"
TOTP_KEY_FILENAME = "totp.key"
_AAD_V1 = b"aegistrace:totp-secret:v1"


class SecretCryptoError(ValueError):
    """Ciphertext malformed or failed authentication."""


def _decode_b64_key(raw: str) -> bytes:
    try:
        key = base64.b64decode(raw.strip(), validate=True)
    except Exception as exc:
        raise ValueError("AEGISTRACE_TOTP_ENCRYPTION_KEY must be base64-encoded 32 bytes") from exc
    if len(key) != 32:
        raise ValueError("AEGISTRACE_TOTP_ENCRYPTION_KEY must decode to exactly 32 bytes")
    return key


def _fallback_key_file(settings=None) -> Path:
    if settings is None:
        try:
            from backend.app.core.config import get_settings
            settings = get_settings()
        except Exception:
            settings = None
    if settings is not None and getattr(settings, "signing_key_path", None):
        return Path(settings.signing_key_path).resolve().parent / TOTP_KEY_FILENAME
    return Path(__file__).resolve().parents[2] / "keys" / TOTP_KEY_FILENAME


def load_totp_encryption_key(settings=None) -> bytes:
    """Return the 32-byte AES-256-GCM key for TOTP secret encryption at rest."""
    configured = None
    if settings is not None:
        configured = getattr(settings, "totp_encryption_key", None)
    if not configured:
        configured = os.environ.get("AEGISTRACE_TOTP_ENCRYPTION_KEY")
    if configured:
        return _decode_b64_key(configured)
    path = _fallback_key_file(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        return _decode_b64_key(path.read_text(encoding="utf-8"))
    key = secrets.token_bytes(32)
    path.write_text(base64.b64encode(key).decode("ascii") + "\n", encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:  # pragma: no cover - Windows chmod is best-effort
        pass
    return key


def encrypt_secret(plaintext: str, key: bytes | None = None) -> str:
    """Encrypt a UTF-8 secret into `enc:v1:<b64(nonce||ct)>`."""
    if key is None:
        key = load_totp_encryption_key()
    data = plaintext.encode("utf-8")
    nonce = os.urandom(12)
    ct = AESGCM(key).encrypt(nonce, data, _AAD_V1)
    return ENC_PREFIX + base64.urlsafe_b64encode(nonce + ct).decode("ascii")


def decrypt_secret(token: str, key: bytes | None = None) -> str:
    """Decrypt an `enc:v1:` token; raises SecretCryptoError on tamper/wrong key."""
    if not token.startswith(ENC_PREFIX):
        raise SecretCryptoError("not an encrypted secret")
    if key is None:
        key = load_totp_encryption_key()
    try:
        raw = base64.urlsafe_b64decode(token[len(ENC_PREFIX):].encode("ascii"))
    except Exception as exc:
        raise SecretCryptoError("malformed ciphertext") from exc
    if len(raw) < 12 + 16:
        raise SecretCryptoError("ciphertext too short")
    nonce, ct = raw[:12], raw[12:]
    try:
        return AESGCM(key).decrypt(nonce, ct, _AAD_V1).decode("utf-8")
    except (InvalidTag, UnicodeDecodeError, ValueError) as exc:
        raise SecretCryptoError("secret decryption failed") from exc


def is_encrypted_secret(value: str | None) -> bool:
    return bool(value) and value.startswith(ENC_PREFIX)
