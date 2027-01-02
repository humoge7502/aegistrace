"""Application configuration.

All settings are environment-driven (12-factor). Secrets are never hard-coded;
the bootstrap dev key is generated and printed once unless explicitly provided.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="AEGISTRACE_", env_file=None)

    # --- storage ---
    database_url: str = f"sqlite:///{(REPO_ROOT / 'backend' / 'data' / 'aegistrace.db').as_posix()}"
    db_pool_size: int = 10
    db_max_overflow: int = 20
    db_pool_timeout: int = 30
    db_pool_recycle: int = 1800
    db_statement_timeout_ms: int = 30000  # PostgreSQL statement_timeout applied per session (0 = off)

    # --- signing ---
    signing_key_path: Path = REPO_ROOT / "backend" / "keys" / "at_ed25519.pem"
    key_id: str = "aegistrace-dev-1"
    # Pluggable signer (card 005): "local" (file-backed key, default), "pem" or
    # "external" (Ed25519 private key PEM injected via AEGISTRACE_SIGNER_KEY_PEM
    # from a secret manager / KMS adapter; private key never persisted to disk).
    signer_mode: str = "local"
    signer_key_pem: str | None = None
    totp_encryption_key: str | None = None  # base64 32-byte AES-256-GCM key; dev fallback persisted at backend/keys/totp.key

    # --- enterprise identity: SAML 2.0 SSO + SCIM 2.0 provisioning (card 003) ---
    saml_enabled: bool = False                     # require explicit enable + IdP metadata
    saml_idp_entity_id: str | None = None          # IdP EntityID expected in <Issuer>
    saml_idp_sso_url: str | None = None            # IdP HTTP-Redirect SSO endpoint
    saml_idp_x509_cert: str | None = None          # IdP signing certificate PEM (signature verification)
    saml_sp_entity_id: str = "https://aegistrace.local/saml/metadata"
    saml_acs_url: str = "http://localhost:3000/api/auth/saml/acs"  # Assertion Consumer Service URL
    saml_sp_slo_url: str | None = None
    saml_allowed_domains: list[str] = []
    saml_auto_provision: bool = True
    saml_default_role: str = "viewer"
    saml_clock_skew_seconds: int = 120
    scim_enabled: bool = False                     # SCIM 2.0 provisioning API gate (Enterprise plan also required)

    # --- bootstrap ---
    bootstrap_key: str | None = None  # if unset, a random dev key is generated and printed

    # --- privacy ---
    allow_content: bool = False  # when False, backend rejects events carrying raw content

    # --- rate limiting (memory = in-process token bucket; db = shared fixed-window counters) ---
    rate_limit_per_minute: int = 600
    rate_limit_backend: str = "memory"  # "memory" (single instance) or "db" (multi-instance safe)

    # --- observability ---
    log_json: bool = False      # JSON log lines with request_id/trace_id
    log_requests: bool = True   # one structured access log line per request
    # Optional OpenTelemetry OTLP/HTTP JSON export (card 004). Disabled when otel_endpoint is unset.
    otel_endpoint: str | None = None            # OTLP/HTTP base URL, e.g. http://127.0.0.1:4318
    otel_service_name: str = "aegistrace"
    otel_export_interval_seconds: float = 15.0  # background flush cadence (clamped by the exporter)
    otel_headers: dict[str, str] = {}           # extra headers sent to the collector (env: JSON object)
    otel_max_buffer: int = 2000                 # bounded span/measurement buffer (oldest dropped)
    # AG-005: optional OTLP/HTTP JSON trace receiver at POST /api/v1/ingest/otlp/v1/traces
    # (maps GenAI/MCP/tool/retrieval spans to provenance events). Disabled by default.
    otel_ingest_enabled: bool = False

    # --- governance ---
    require_approvals: bool = False  # two-person approval for high-risk admin actions (tenant setting overrides)

    # --- human identity: users + sessions + optional OIDC SSO ---
    session_ttl_hours: int = 12
    webauthn_rp_id: str | None = None        # defaults to the request host (or localhost)
    webauthn_rp_name: str = "AegisTrace"
    webauthn_origin: str | None = None       # expected origin, e.g. http://localhost:3000 (defaults from request)
    login_rate_limit_per_minute: int = 20  # per client IP for password / OIDC callback attempts
    login_max_failures: int = 8             # failed password/MFA attempts before a temporary lock
    login_lockout_minutes: int = 15         # lockout duration after login_max_failures
    oidc_issuer: str | None = None          # e.g. https://idp.example.com  (enables OIDC when set with client id)
    oidc_client_id: str | None = None
    oidc_client_secret: str | None = None
    oidc_redirect_uri: str | None = None    # must match the IdP app config, e.g. http://localhost:3000/api/oidc/callback
    oidc_scopes: str = "openid email profile"
    oidc_allowed_domains: list[str] = []    # optional email-domain allow-list (empty = any verified email)
    oidc_auto_provision: bool = True        # create a user on first SSO login
    oidc_default_role: str = "viewer"       # role for auto-provisioned users (admin/operator/viewer)

    # --- AI-assisted investigation (optional; disabled unless endpoint + key are configured) ---
    ai_summary_endpoint: str | None = None  # OpenAI-compatible base URL, e.g. https://api.openai.com/v1
    ai_summary_api_key: str | None = None
    ai_summary_model: str = "gpt-4o-mini"
    ai_summary_timeout_seconds: float = 20.0
    ai_summary_rate_per_minute: int = 12  # per tenant; caps paid outbound AI-summary calls

    # --- CORS ---
    cors_origins: list[str] = ["http://localhost:3000", "http://127.0.0.1:3000"]

    # --- ingestion ---
    ingest_async: bool = False              # when True, POST /events/batch enqueues and returns 202
    ingest_worker_enabled: bool = True      # in-process queue worker (disable when running external workers)
    ingest_async_poll_seconds: float = 0.5
    ingest_queue_max: int = 5_000           # backpressure: max queued jobs before 503
    event_timestamp_skew_seconds: int = 300  # reject client timestamps too far in the future

    # --- detection ---
    detections_enabled: bool = True

    # --- misc ---
    log_level: str = "INFO"
    retention_days: int = 365
    default_plan: str = "community"


@lru_cache
def get_settings() -> Settings:
    return Settings()
