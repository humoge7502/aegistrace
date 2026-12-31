"""Minimal OpenID Connect relying-party helpers (no third-party JWT dependency).

Implements what the SSO flow needs:
- discovery document + JWKS retrieval (via httpx; cached by the API layer)
- PKCE (S256) verifier/challenge generation
- ID token verification for RS256 and ES256 against a JWKS (signature, iss, aud,
  exp/nbf, nonce)
- authorization-code token exchange (client_secret_post)

This is a standards-shaped implementation (OIDC Core 1.0 authorization code flow),
not a general JWT library: only the algorithms listed above are accepted, and any
verification failure is a hard failure.
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import time

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

ALLOWED_ALGS = {"RS256", "ES256"}
CLOCK_SKEW_SECONDS = 60
HTTP_TIMEOUT = 10.0


class OidcError(RuntimeError):
    """Any OIDC flow/verification failure (never leak token contents)."""


def b64url_decode(segment: str) -> bytes:
    pad = "=" * (-len(segment) % 4)
    try:
        return base64.urlsafe_b64decode(segment + pad)
    except Exception as exc:  # noqa: BLE001 - malformed base64url is a verification failure
        raise OidcError("malformed base64url segment") from exc


def b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def new_pkce() -> tuple[str, str]:
    """Return (code_verifier, code_challenge=S256(verifier))."""
    verifier = secrets.token_urlsafe(64)[:96]
    challenge = b64url_encode(hashlib.sha256(verifier.encode("ascii")).digest())
    return verifier, challenge


def _jwk_to_key(jwk: dict):
    kty = jwk.get("kty")
    if kty == "RSA":
        n = int.from_bytes(b64url_decode(jwk["n"]), "big")
        e = int.from_bytes(b64url_decode(jwk["e"]), "big")
        return rsa.RSAPublicNumbers(e, n).public_key()
    if kty == "EC":
        if jwk.get("crv") != "P-256":
            raise OidcError(f"unsupported EC curve: {jwk.get('crv')}")
        x = int.from_bytes(b64url_decode(jwk["x"]), "big")
        y = int.from_bytes(b64url_decode(jwk["y"]), "big")
        return ec.EllipticCurvePublicNumbers(x, y, ec.SECP256R1()).public_key()
    raise OidcError(f"unsupported JWK key type: {kty}")


def _select_jwk(jwks: dict, kid: str | None, alg: str) -> dict:
    keys = [k for k in (jwks.get("keys") or []) if isinstance(k, dict)]
    if kid:
        for k in keys:
            if k.get("kid") == kid:
                return k
        raise OidcError("no matching JWK for token kid")
    candidates = [k for k in keys if k.get("use", "sig") == "sig"]
    if len(candidates) == 1:
        return candidates[0]
    raise OidcError("token has no kid and JWKS is ambiguous")


def _verify_signature(public_key, alg: str, signature: bytes, signing_input: bytes) -> bool:
    try:
        if alg == "RS256":
            public_key.verify(signature, signing_input, padding.PKCS1v15(), hashes.SHA256())
        elif alg == "ES256":
            if len(signature) != 64:
                return False
            r = int.from_bytes(signature[:32], "big")
            s = int.from_bytes(signature[32:], "big")
            public_key.verify(encode_dss_signature(r, s), signing_input, ec.ECDSA(hashes.SHA256()))
        else:
            return False
        return True
    except InvalidSignature:
        return False
    except Exception:  # noqa: BLE001 - any malformed signature is a failure
        return False


def verify_id_token(token: str, jwks: dict, *, issuer: str, audience: str,
                    nonce: str | None = None, now: float | None = None) -> dict:
    """Verify an OIDC ID token (JWS compact) and return its claims."""
    if not token or not isinstance(token, str):
        raise OidcError("missing id_token")
    parts = token.split(".")
    if len(parts) != 3:
        raise OidcError("id_token is not a JWS compact serialization")
    header_b64, payload_b64, sig_b64 = parts
    try:
        header = json.loads(b64url_decode(header_b64).decode("utf-8"))
        claims = json.loads(b64url_decode(payload_b64).decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise OidcError("id_token header/payload is not JSON") from exc
    alg = header.get("alg")
    if alg not in ALLOWED_ALGS:
        raise OidcError(f"unsupported id_token alg: {alg}")
    jwk = _select_jwk(jwks, header.get("kid"), alg)
    try:
        public_key = _jwk_to_key(jwk)
    except (KeyError, ValueError) as exc:
        raise OidcError("malformed JWK") from exc
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    if not _verify_signature(public_key, alg, b64url_decode(sig_b64), signing_input):
        raise OidcError("id_token signature verification failed")

    ts = time.time() if now is None else now
    token_issuer = str(claims.get("iss") or "")
    if token_issuer.rstrip("/") != issuer.rstrip("/"):
        raise OidcError("id_token issuer mismatch")
    aud = claims.get("aud")
    aud_list = aud if isinstance(aud, list) else [aud]
    if audience not in aud_list:
        raise OidcError("id_token audience mismatch")
    exp = claims.get("exp")
    if not isinstance(exp, (int, float)) or exp <= ts:
        raise OidcError("id_token expired")
    nbf = claims.get("nbf")
    if isinstance(nbf, (int, float)) and nbf > ts + CLOCK_SKEW_SECONDS:
        raise OidcError("id_token not yet valid")
    if nonce is not None and claims.get("nonce") != nonce:
        raise OidcError("id_token nonce mismatch")
    return claims


def fetch_discovery(issuer: str) -> dict:
    url = issuer.rstrip("/") + "/.well-known/openid-configuration"
    try:
        with httpx.Client(timeout=HTTP_TIMEOUT) as client:
            resp = client.get(url)
    except httpx.HTTPError as exc:
        raise OidcError(f"OIDC discovery request failed: {type(exc).__name__}") from exc
    if resp.status_code != 200:
        raise OidcError(f"OIDC discovery returned HTTP {resp.status_code}")
    try:
        doc = resp.json()
    except ValueError as exc:
        raise OidcError("OIDC discovery document is not JSON") from exc
    for required in ("issuer", "authorization_endpoint", "token_endpoint", "jwks_uri"):
        if not isinstance(doc.get(required), str):
            raise OidcError(f"OIDC discovery document missing {required}")
    return doc


def fetch_jwks(jwks_uri: str) -> dict:
    try:
        with httpx.Client(timeout=HTTP_TIMEOUT) as client:
            resp = client.get(jwks_uri)
    except httpx.HTTPError as exc:
        raise OidcError(f"JWKS request failed: {type(exc).__name__}") from exc
    if resp.status_code != 200:
        raise OidcError(f"JWKS endpoint returned HTTP {resp.status_code}")
    try:
        return resp.json()
    except ValueError as exc:
        raise OidcError("JWKS document is not JSON") from exc


def exchange_code(token_endpoint: str, *, code: str, redirect_uri: str, client_id: str,
                  client_secret: str | None, code_verifier: str) -> dict:
    data = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
        "client_id": client_id,
        "code_verifier": code_verifier,
    }
    if client_secret:
        data["client_secret"] = client_secret
    try:
        with httpx.Client(timeout=HTTP_TIMEOUT) as client:
            resp = client.post(token_endpoint, data=data,
                               headers={"Accept": "application/json"})
    except httpx.HTTPError as exc:
        raise OidcError(f"token endpoint request failed: {type(exc).__name__}") from exc
    if resp.status_code != 200:
        raise OidcError(f"token endpoint returned HTTP {resp.status_code}")
    try:
        body = resp.json()
    except ValueError as exc:
        raise OidcError("token endpoint response is not JSON") from exc
    if not isinstance(body.get("id_token"), str):
        raise OidcError("token endpoint response has no id_token")
    return body
