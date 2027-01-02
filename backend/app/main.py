"""AegisTrace FastAPI application factory."""

from __future__ import annotations

import contextlib
import logging
import time
import uuid
from collections.abc import AsyncIterator

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse
from sqlalchemy import select, text

from backend.app.api import admin as admin_api
from backend.app.api import approvals as approvals_api
from backend.app.api import evidence as evidence_api
from backend.app.api import investigations as investigations_api
from backend.app.api import oidc as oidc_api
from backend.app.api import reports as reports_api
from backend.app.api import saml as saml_api
from backend.app.api import scim as scim_api
from backend.app.api import security as security_api
from backend.app.api import users as users_api
from backend.app.api import webauthn as webauthn_api
from backend.app.api.v1 import router as v1_router
from backend.app.core.config import get_settings
from backend.app.core.crypto import load_or_create_key, public_key_pem
from backend.app.core.db import make_engine, make_session_factory
from backend.app.core.logging import (
    configure_logging,
    format_traceparent,
    parse_traceparent,
    request_id_var,
    span_id_var,
    new_trace_context,
    trace_id_var,
)
from backend.app.core.metrics import Metrics
from backend.app.core.security import RateLimiter, generate_api_key, hash_api_key, key_prefix
from backend.app.domain import models
from backend.app.evidence import keys as key_service
from backend.app.observability.otel import OTelExporter, sanitize_endpoint

logger = logging.getLogger("aegistrace")
VERSION = "0.11.0"


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    configure_logging(settings.log_json, settings.log_level)
    if settings.database_url.startswith("sqlite:///"):
        db_path = settings.database_url.removeprefix("sqlite:///")
        import os
        os.makedirs(db_path.rsplit("/", 1)[0], exist_ok=True)

    engine = make_engine(settings.database_url)
    models.Base.metadata.create_all(engine)
    factory = make_session_factory(engine)

    # bootstrap: default tenant + admin key + default policy + signing-key registry
    bootstrap_key: str | None = None
    tenant_names: dict[uuid.UUID, str] = {}
    with factory() as db:
        tenant = db.execute(select(models.Tenant).where(models.Tenant.name == "local")).scalar_one_or_none()
        if tenant is None:
            tenant = models.Tenant(name="local", plan=settings.default_plan, settings={})
            db.add(tenant)
            db.flush()
            logger.warning("=" * 60)
            if settings.bootstrap_key:
                bootstrap_key = settings.bootstrap_key
            else:
                bootstrap_key = generate_api_key()
            db.add(models.ApiKey(
                tenant_id=tenant.id, name="bootstrap-admin",
                key_hash=hash_api_key(bootstrap_key), prefix=key_prefix(bootstrap_key),
                role=models.Role.ADMIN,
            ))
            db.add(models.Policy(tenant_id=tenant.id, name="default", rules={}, is_default=True))
            db.commit()
            if not settings.bootstrap_key:
                # Shown once on stdout/stderr for first-run setup only; not written through
                # the structured logger so the generated key is never captured by log collectors.
                import sys
                sys.stderr.write(
                    "BOOTSTRAP ADMIN API KEY (store it now; shown once): "
                    f"{bootstrap_key}\n"
                )
                sys.stderr.flush()
            logger.warning("=" * 60)
        else:
            db.commit()
        key_service.ensure_registry(db, settings)
        db.commit()
        tenant_names[tenant.id] = tenant.name
        for t in db.execute(select(models.Tenant)).scalars().all():
            tenant_names[t.id] = t.name

    app.state.engine = engine
    app.state.session_factory = factory
    app.state.settings = settings
    app.state.models = models
    app.state.metrics = Metrics()
    app.state.rate_limiter = RateLimiter(settings.rate_limit_per_minute)
    app.state.rate_limit_backend = settings.rate_limit_backend
    app.state.rate_limit_per_minute = settings.rate_limit_per_minute
    app.state.login_limiter = RateLimiter(settings.login_rate_limit_per_minute)
    app.state.ai_summary_limiter = RateLimiter(settings.ai_summary_rate_per_minute)
    app.state.oidc_cache = {}
    app.state.signer_cache = {}
    app.state.tenant_names = tenant_names

    # Resolve the active signing key from the registry (handles startup and rotation).
    # Load the configured/initial key once to guarantee filesystem existence, then bind
    # the active registry key so rotated keys are honoured after restarts too.
    from backend.app.evidence import signer as signer_mod
    try:
        _boot_signer = signer_mod.build_signer(settings)
        if isinstance(_boot_signer, signer_mod.LocalEd25519Signer):
            _boot_key = load_or_create_key(settings.signing_key_path)
            _boot_signer = signer_mod.LocalEd25519Signer(_boot_key, key_id=settings.key_id)
    except Exception:
        logger.exception("could not build configured signer; falling back to local key")
        _boot_key = load_or_create_key(settings.signing_key_path)
        _boot_signer = _boot_key
    app.state.signer = _boot_signer
    app.state.signing_key = _boot_signer
    app.state.public_key_pem = public_key_pem(_boot_signer)
    app.state.key_id = settings.key_id
    with factory() as db:
        try:
            active_key, active_key_id = key_service.get_active_signer(
                db, settings, app.state.signer_cache)
            app.state.signing_key = active_key
            app.state.public_key_pem = public_key_pem(active_key)
            app.state.key_id = active_key_id
        except Exception:  # pragma: no cover - fall back to configured boot key
            logger.exception("could not resolve active signing key from registry; using configured key")

    worker = None
    if settings.ingest_async and settings.ingest_worker_enabled:
        from backend.app.collect.queue import IngestWorker
        worker = IngestWorker(factory, settings)
        worker.start()
        app.state.ingest_worker = worker
        logger.info("ingestion queue worker started (poll=%.2fs)", settings.ingest_async_poll_seconds)

    # Optional OpenTelemetry OTLP/HTTP JSON export (card 004). Completely disabled when
    # AEGISTRACE_OTEL_ENDPOINT is unset: no background task, no network calls.
    exporter: OTelExporter | None = None
    if settings.otel_endpoint:
        exporter = OTelExporter(
            endpoint=settings.otel_endpoint,
            service_name=settings.otel_service_name,
            service_version=VERSION,
            headers=settings.otel_headers,
            export_interval_seconds=settings.otel_export_interval_seconds,
            max_buffer=settings.otel_max_buffer,
            metrics=app.state.metrics,
        )
        app.state.otel_exporter = exporter
        if settings.otel_headers and not settings.otel_endpoint.lower().startswith("https://"):
            logger.warning(
                "OpenTelemetry endpoint %s is not HTTPS but otel_headers are configured; "
                "collector headers will be sent over plaintext",
                sanitize_endpoint(settings.otel_endpoint),
            )
        await exporter.start()
        logger.info(
            "OpenTelemetry OTLP export enabled (endpoint=%s interval=%.2fs max_buffer=%d)",
            sanitize_endpoint(exporter.endpoint), exporter.interval_seconds, exporter.max_buffer,
        )

    logger.info("AegisTrace backend %s started (db=%s)", VERSION, settings.database_url.split("@")[-1])
    try:
        yield
    finally:
        if exporter is not None:
            try:
                # cancels the background flush task, pushes a final batch, closes the client
                await exporter.stop()
            except Exception:  # pragma: no cover - shutdown must never fail
                logger.exception("OpenTelemetry exporter shutdown failed")
        if worker is not None:
            worker.stop()
        engine.dispose()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="AegisTrace API",
        version=VERSION,
        description="Continuous AI execution attestation, runtime threat detection, "
                    "causal blast-radius analysis and verifiable execution evidence.",
        lifespan=lifespan,
    )
    # Set by lifespan when AEGISTRACE_OTEL_ENDPOINT is configured; stays None otherwise.
    app.state.otel_exporter = None
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = "default-src 'none'"
        response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
        if request.url.scheme == "https":
            response.headers["Strict-Transport-Security"] = "max-age=63072000; includeSubDomains"
        return response

    @app.middleware("http")
    async def request_context(request: Request, call_next):
        """W3C trace-context propagation, request ids and one access log line."""
        parsed = parse_traceparent(request.headers.get("traceparent"))
        trace_id, incoming_span = parsed if parsed else new_trace_context()
        parent_span_id = incoming_span if parsed else None
        span_id = uuid.uuid4().hex[:16]
        request_id = (request.headers.get("x-request-id") or uuid.uuid4().hex)[:64]
        t_request = request_id_var.set(request_id)
        t_trace = trace_id_var.set(trace_id)
        t_span = span_id_var.set(span_id)
        started = time.perf_counter()
        started_ns = time.time_ns()
        response = None
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
        except Exception:
            status_code = 500
            try:
                app.state.metrics.bump("http_requests_errors_total", 1)
            except Exception:
                pass
            raise
        finally:
            duration_ms = round((time.perf_counter() - started) * 1000, 2)
            end_ns = time.time_ns()
            try:
                app.state.metrics.bump("http_requests_total", 1)
                app.state.metrics.observe_duration(status_code, duration_ms)
            except Exception:
                pass
            # Optional OTel export: append the span to the exporter's bounded buffer only
            # (non-blocking); probe/scrape paths are skipped inside record_http_span.
            exporter = getattr(app.state, "otel_exporter", None)
            if exporter is not None:
                try:
                    scope_route = request.scope.get("route")
                    exporter.record_http_span(
                        trace_id=trace_id,
                        span_id=span_id,
                        parent_span_id=parent_span_id,
                        method=request.method,
                        path=request.url.path,
                        route=getattr(scope_route, "path", None),
                        status_code=status_code,
                        start_ns=started_ns,
                        end_ns=end_ns,
                    )
                except Exception:  # pragma: no cover - export must never break requests
                    pass
            if getattr(settings, "log_requests", True) and request.url.path not in ("/healthz", "/readyz"):
                logger.info("http_request", extra={"extra_fields": {
                    "method": request.method, "path": request.url.path,
                    "status": status_code, "duration_ms": duration_ms,
                }})
            request_id_var.reset(t_request)
            trace_id_var.reset(t_trace)
            span_id_var.reset(t_span)
        if response is not None:
            response.headers["X-Request-ID"] = request_id
            response.headers["traceparent"] = format_traceparent(trace_id, span_id)
        return response

    app.include_router(v1_router)
    app.include_router(security_api.router)
    app.include_router(evidence_api.router)
    app.include_router(investigations_api.router)
    app.include_router(admin_api.router)
    app.include_router(approvals_api.router)
    app.include_router(reports_api.router)
    app.include_router(users_api.router)
    app.include_router(oidc_api.router)
    app.include_router(webauthn_api.router)
    app.include_router(saml_api.router)
    app.include_router(scim_api.router)

    @app.get("/healthz", include_in_schema=False)
    async def healthz() -> JSONResponse:
        return JSONResponse({"status": "ok", "version": VERSION})

    @app.get("/readyz", include_in_schema=False)
    async def readyz() -> JSONResponse:
        try:
            with app.state.session_factory() as db:
                db.execute(text("SELECT 1"))
        except Exception:  # pragma: no cover - never leak internals to anonymous callers
            return JSONResponse({"status": "not-ready", "reason": "database"}, status_code=503)
        # verify that a signing key object is loaded in memory (or from the configured file)
        missing = []
        if getattr(app.state, "signing_key", None) is None:
            missing.append("signing_key")
        if getattr(app.state, "signer_cache", None) is None:
            missing.append("signer_cache")
        if missing:
            return JSONResponse(
                {"status": "not-ready", "reason": "signing", "missing": missing},
                status_code=503,
            )
        return JSONResponse({
            "status": "ready",
            "version": VERSION,
            "key_id": getattr(app.state, "key_id", None),
            "database": "ok",
        })

    @app.get("/metrics", include_in_schema=False)
    async def metrics(request: Request) -> PlainTextResponse:
        api_key = request.headers.get("X-API-Key", "")
        if not api_key:
            return PlainTextResponse("unauthorized", status_code=401)
        with app.state.session_factory() as db:
            from sqlalchemy import func as _func, select as _select
            row = db.execute(
                _select(models.ApiKey).where(models.ApiKey.key_hash == hash_api_key(api_key))
            ).scalar_one_or_none()
        if row is None or row.role != models.Role.ADMIN:
            return PlainTextResponse("forbidden", status_code=403)
        extra_lines = []
        try:
            with app.state.session_factory() as db:
                from backend.app.collect import queue as _queue
                depth = _queue.queue_depth(db)
                pending_approvals = int(db.execute(
                    _select(_func.count()).select_from(models.PendingAction).where(
                        models.PendingAction.tenant_id == row.tenant_id,
                        models.PendingAction.status == models.ApprovalStatus.PENDING,
                    )
                ).scalar_one() or 0)
            extra_lines = [
                "# TYPE aegistrace_ingest_queue_depth gauge",
                f"aegistrace_ingest_queue_depth {depth}",
                "# TYPE aegistrace_pending_approvals gauge",
                f"aegistrace_pending_approvals {pending_approvals}",
            ]
        except Exception:  # pragma: no cover
            pass
        extra = ("\n".join(extra_lines) + "\n") if extra_lines else ""
        return PlainTextResponse(app.state.metrics.render() + extra)

    return app


app = create_app()
