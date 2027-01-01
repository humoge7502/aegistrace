"""Pluggable execution-evidence signer boundary (card 005).

Every signing path in AegisTrace (certificates, DSSE envelopes, checkpoints,
evidence bundles) accepts any object implementing the small duck-typed
``Signer`` protocol used throughout the codebase:

    signer.sign(payload: bytes) -> bytes          # raw Ed25519 signature
    signer.public_key() -> Ed25519PublicKey       # cryptography public key object

Why a protocol instead of a heavy SDK dependency: the same call sites work with
a local PEM-backed private key, an in-memory PEM supplied via the environment
(typical for secret-manager / vault injection), or an external KMS / HSM /
Sigstore adapter implemented by the operator (e.g. AWS KMS ``Sign`` with
``ED25519`` or a PKCS#11 bridge). In the external case the private key never
enters the AegisTrace process; the adapter returns signatures and exposes the
public key so the registry can publish verification material.

Trust assumptions:
- The Signer boundary proves *what AegisTrace recorded*, not that the client
  host was uncompromised.
- With an external signer the registry's ``public_pem`` is seeded from the
  signer's public key at startup; verification stays offline against that public
  key (``aegistrace-verify``) independent of the HSM/KMS being reachable.
- External adapters are responsible for key access control, audit logging and
  rotation; AegisTrace never handles or persists their private key material.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Protocol, runtime_checkable

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

from backend.app.core.crypto import load_or_create_key


@runtime_checkable
class Signer(Protocol):
    """Minimal signing interface accepted by every evidence signing call site."""

    key_id: str | None
    algorithm: str

    def sign(self, payload: bytes) -> bytes:  # pragma: no cover - protocol
        ...

    def public_key(self) -> Ed25519PublicKey:  # pragma: no cover - protocol
        ...

    def public_key_pem(self) -> bytes:  # pragma: no cover - protocol
        ...


def _pub_pem(pub: Ed25519PublicKey) -> bytes:
    return pub.public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )


def load_private_key_pem(raw: bytes | str) -> Ed25519PrivateKey:
    """Parse an Ed25519 private key PEM (bytes or str, PKCS#8 or raw)."""
    data = raw.encode("utf-8") if isinstance(raw, str) else raw
    key = serialization.load_pem_private_key(data, password=None)
    if not isinstance(key, Ed25519PrivateKey):
        raise ValueError("configured signer key is not Ed25519")
    return key


class LocalEd25519Signer:
    """Local file-backed Ed25519 signer (default mode)."""

    algorithm = "ed25519"

    def __init__(self, key: Ed25519PrivateKey, key_id: str | None = None) -> None:
        self._key = key
        self.key_id = key_id

    @classmethod
    def from_path(cls, path, key_id: str | None = None) -> LocalEd25519Signer:
        return cls(load_or_create_key(path), key_id=key_id)

    def sign(self, payload: bytes) -> bytes:
        return self._key.sign(payload)

    def public_key(self) -> Ed25519PublicKey:
        return self._key.public_key()

    def public_key_pem(self) -> bytes:
        return _pub_pem(self.public_key())


class PemEd25519Signer(LocalEd25519Signer):
    """Ed25519 signer whose private key PEM is injected (env / secret manager)."""

    @classmethod
    def from_pem(cls, pem: str | bytes, key_id: str | None = None) -> PemEd25519Signer:
        return cls(load_private_key_pem(pem), key_id=key_id)


class ExternalKeySigner:
    """Adapter boundary for a KMS / HSM / Sigstore-backed Ed25519 signer.

    ``sign_fn`` takes raw payload bytes and returns the raw 64-byte Ed25519
    signature. The private key never enters this process: operators plug in a
    cloud KMS client (AWS KMS ``Sign`` with ``ED25519``), a PKCS#11 HSM bridge,
    or a Sigstore/Fulcio keyless adapter here (or supply PEM via
    ``AEGISTRACE_SIGNER_KEY_PEM`` for vault-injected deployments).
    """

    algorithm = "ed25519"

    def __init__(self, *, key_id: str, public_key: Ed25519PublicKey,
                 sign_fn: Callable[[bytes], bytes]) -> None:
        if not isinstance(public_key, Ed25519PublicKey):
            raise ValueError("external signer public key must be Ed25519")
        self.key_id = key_id
        self._public_key = public_key
        self._sign_fn = sign_fn

    def sign(self, payload: bytes) -> bytes:
        sig = self._sign_fn(payload)
        if not isinstance(sig, (bytes, bytearray)) or len(sig) != 64:
            raise ValueError("external signer returned a malformed Ed25519 signature")
        return bytes(sig)

    def public_key(self) -> Ed25519PublicKey:
        return self._public_key

    def public_key_pem(self) -> bytes:
        return _pub_pem(self._public_key)


class SignerConfigError(ValueError):
    """Signer mode is misconfigured (fail closed at startup/signing)."""


def build_signer(settings, *, sign_fn: Callable[[bytes], bytes] | None = None) -> Signer:
    """Resolve the configured signer from settings.

    Modes:
      - ``local``    file-backed Ed25519 key at ``settings.signing_key_path``
      - ``pem``      PEM supplied via ``settings.signer_key_pem`` (injected secret)
      - ``external`` alias for ``pem`` when no ``sign_fn`` is injected; with
                     ``sign_fn`` returns an :class:`ExternalKeySigner` that
                     delegates signing to the KMS/HSM adapter.
    """
    mode = (getattr(settings, "signer_mode", "local") or "local").strip().lower()
    key_id = getattr(settings, "key_id", None)
    if mode == "local":
        return LocalEd25519Signer.from_path(settings.signing_key_path, key_id=key_id)
    if mode not in ("pem", "external"):
        raise SignerConfigError(
            f"unsupported AEGISTRACE_SIGNER_MODE '{mode}' (expected local, pem, or external)")
    pem = getattr(settings, "signer_key_pem", None)
    if not pem:
        raise SignerConfigError(
            "external/pem signer mode requires AEGISTRACE_SIGNER_KEY_PEM (injected PEM) "
            "or a programmatic ExternalKeySigner adapter")
    if mode == "external" and sign_fn is not None:
        key = load_private_key_pem(pem) if isinstance(pem, (str, bytes)) and "PRIVATE" in str(pem)[:64] else None
        if key is not None:
            return ExternalKeySigner(key_id=key_id or "external", public_key=key.public_key(),
                                     sign_fn=sign_fn)
    return PemEd25519Signer.from_pem(pem, key_id=key_id)


def make_external_signer(*, key_id: str, public_key_pem: bytes | str,
                         sign_fn: Callable[[bytes], bytes]) -> ExternalKeySigner:
    """Construct an ExternalKeySigner from a public PEM and a KMS/HSM sign callable."""
    data = public_key_pem.encode("utf-8") if isinstance(public_key_pem, str) else public_key_pem
    pub = serialization.load_pem_public_key(data)
    if not isinstance(pub, Ed25519PublicKey):
        raise ValueError("external signer public key is not Ed25519")
    return ExternalKeySigner(key_id=key_id, public_key=pub, sign_fn=sign_fn)
