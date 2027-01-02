"""Data retention enforcement + authorised erasure of execution data.

Retention (per tenant, `tenant.settings.retention_days` or the global
`AEGISTRACE_RETENTION_DAYS`):
  - deletes raw events older than the cutoff from the front of the hash chain and
    advances the tenant's `event_chain_floor_{seq,hash}` anchor, so the retained
    suffix stays verifiable.
  - deletes long-expired identity artefacts too: console sessions that expired more
    than 30 days ago, and expired single-use OIDC state rows.
  - does NOT delete executions, certificates, audit rows or trust decisions by
    default (evidence integrity for investigations outranks storage savings).

Erasure (GDPR Art. 17 / DPDP deletion request, admin action, audited):
  - deletes all data for one execution including its raw events; the erased
    chain sequence numbers are recorded in `erasure_log` and chain verification
    accepts gaps only for those recorded sequences.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.domain import models
from backend.app.evidence import chain as chain_service


def _as_utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def retention_days_for(tenant: models.Tenant, default_days: int) -> int:
    settings = tenant.settings or {}
    val = settings.get("retention_days")
    if isinstance(val, int) and val > 0:
        return val
    return default_days


def enforce_retention_for_tenant(session: Session, tenant: models.Tenant, default_days: int,
                                 now: datetime | None = None, dry_run: bool = False) -> dict:
    now = _as_utc(now or models.utcnow())
    days = retention_days_for(tenant, default_days)
    cutoff = now - timedelta(days=days)
    rows = session.execute(
        select(models.RawEvent).where(
            models.RawEvent.tenant_id == tenant.id,
            models.RawEvent.received_at < cutoff,
        ).order_by(models.RawEvent.chain_seq.asc())
    ).scalars().all()
    chained = [r for r in rows if r.chain_seq is not None]
    newest = max(chained, key=lambda r: r.chain_seq) if chained else None
    session_grace = now - timedelta(days=30)
    stale_sessions = session.execute(
        select(models.UserSession).where(
            models.UserSession.tenant_id == tenant.id,
            models.UserSession.expires_at < session_grace,
        )
    ).scalars().all()
    summary = {
        "tenant_id": str(tenant.id), "retention_days": days, "cutoff": cutoff.isoformat(),
        "candidate_events": len(rows), "deleted_events": 0,
        "expired_sessions_candidate": len(stale_sessions), "deleted_sessions": 0,
        "floor_seq": tenant.event_chain_floor_seq or 0,
        "dry_run": dry_run,
    }
    if dry_run:
        return summary
    if newest is not None and newest.chain_seq > (tenant.event_chain_floor_seq or 0):
        tenant.event_chain_floor_seq = newest.chain_seq
        tenant.event_chain_floor_hash = newest.entry_hash or models.GENESIS_HASH
        summary["floor_seq"] = newest.chain_seq
    for r in rows:
        session.delete(r)
    for s in stale_sessions:
        session.delete(s)
    summary["deleted_events"] = len(rows)
    summary["deleted_sessions"] = len(stale_sessions)
    session.flush()
    return summary


def run_retention(session: Session, *, tenant_id: uuid.UUID | None = None,
                  now: datetime | None = None, dry_run: bool = False,
                  actor: str = "system") -> dict:
    """Run retention across all tenants (or one). Caller commits."""
    settings = get_settings()
    q = select(models.Tenant)
    if tenant_id is not None:
        q = q.where(models.Tenant.id == tenant_id)
    tenants = session.execute(q).scalars().all()
    results = []
    for t in tenants:
        res = enforce_retention_for_tenant(session, t, settings.retention_days, now=now, dry_run=dry_run)
        results.append(res)
        if not dry_run and res["deleted_events"]:
            chain_service.append_audit(
                session, t.id, actor=actor, action="retention.enforced",
                object_kind="tenant", object_id=str(t.id),
                detail={"deleted_events": res["deleted_events"],
                        "retention_days": res["retention_days"], "cutoff": res["cutoff"]},
            )
    now_utc = _as_utc(now or models.utcnow())
    expired_states = session.execute(
        select(models.OidcState).where(models.OidcState.expires_at < now_utc)
    ).scalars().all()
    # Expired identity ceremony artefacts (v0.11.0): abandoned WebAuthn challenges and
    # SAML request/assertion-replay rows otherwise accumulate forever. Assertion-replay
    # markers are kept 24h past expiry (their expires_at is already +24h).
    expired_challenges = session.execute(
        select(models.WebAuthnChallenge).where(models.WebAuthnChallenge.expires_at < now_utc)
    ).scalars().all()
    expired_saml = session.execute(
        select(models.SamlState).where(models.SamlState.expires_at < now_utc)
    ).scalars().all()
    deleted_states = deleted_challenges = deleted_saml = 0
    if not dry_run:
        for st in expired_states:
            session.delete(st)
        for ch in expired_challenges:
            session.delete(ch)
        for sm in expired_saml:
            session.delete(sm)
        deleted_states, deleted_challenges, deleted_saml = (
            len(expired_states), len(expired_challenges), len(expired_saml))
        session.flush()
    return {"dry_run": dry_run, "tenants": results,
            "deleted_total": sum(r["deleted_events"] for r in results),
            "deleted_sessions_total": sum(r["deleted_sessions"] for r in results),
            "expired_oidc_states": len(expired_states) if dry_run else deleted_states,
            "expired_webauthn_challenges": len(expired_challenges) if dry_run else deleted_challenges,
            "expired_saml_states": len(expired_saml) if dry_run else deleted_saml}


def erase_execution(session: Session, tenant_id: uuid.UUID, execution: models.Execution,
                    *, actor: str, reason: str = "") -> dict:
    """Irreversibly erase one execution and its derived records (audited)."""
    raw_rows = session.execute(
        select(models.RawEvent).where(
            models.RawEvent.tenant_id == tenant_id,
            models.RawEvent.execution_external_id == execution.external_id)
    ).scalars().all()
    erased_seqs = sorted(int(r.chain_seq) for r in raw_rows if r.chain_seq is not None)
    outputs = session.execute(
        select(models.Output).where(models.Output.tenant_id == tenant_id,
                                     models.Output.execution_id == execution.id)
    ).scalars().all()
    output_ids = [o.id for o in outputs]

    counts: dict[str, int] = {}

    def _del(rows) -> int:
        n = 0
        for r in rows:
            session.delete(r)
            n += 1
        return n

    counts["raw_events"] = _del(raw_rows)
    counts["outputs"] = _del(outputs)
    counts["edges"] = _del(session.execute(
        select(models.Edge).where(models.Edge.tenant_id == tenant_id,
                                   models.Edge.execution_id == execution.id)
    ).scalars().all())
    counts["integrity_events"] = _del(session.execute(
        select(models.IntegrityEvent).where(
            models.IntegrityEvent.tenant_id == tenant_id,
            models.IntegrityEvent.execution_id == execution.id)
    ).scalars().all())
    counts["detections"] = _del(session.execute(
        select(models.Detection).where(models.Detection.tenant_id == tenant_id,
                                        models.Detection.execution_id == execution.id)
    ).scalars().all())
    from backend.app.domain.enums import NodeKind
    decisions = session.execute(
        select(models.TrustDecision).where(
            models.TrustDecision.tenant_id == tenant_id,
            models.TrustDecision.subject_kind == NodeKind.EXECUTION,
            models.TrustDecision.subject_id == execution.id)
    ).scalars().all()
    if output_ids:
        decisions += list(session.execute(
            select(models.TrustDecision).where(
                models.TrustDecision.tenant_id == tenant_id,
                models.TrustDecision.subject_kind == NodeKind.OUTPUT,
                models.TrustDecision.subject_id.in_(output_ids))
        ).scalars().all())
    counts["trust_decisions"] = _del(decisions)
    counts["certificates"] = _del(session.execute(
        select(models.Certificate).where(models.Certificate.tenant_id == tenant_id,
                                          models.Certificate.execution_id == execution.id)
    ).scalars().all())
    if output_ids:
        counts["quarantine_actions"] = _del(session.execute(
            select(models.QuarantineAction).where(
                models.QuarantineAction.tenant_id == tenant_id,
                models.QuarantineAction.target_id.in_(output_ids))
        ).scalars().all())
    external_id = execution.external_id
    session.delete(execution)
    session.flush()
    counts["executions"] = 1

    session.add(models.ErasureLog(
        tenant_id=tenant_id, target_kind="execution", target_ref=external_id,
        erased_event_seqs=erased_seqs, erased_counts=counts, actor=actor, reason=reason,
    ))
    session.flush()
    chain_service.append_audit(
        session, tenant_id, actor=actor, action="execution.erased",
        object_kind="execution", object_id=external_id,
        detail={"reason": reason, "counts": counts, "erased_event_seqs": len(erased_seqs)},
    )
    return {"erased": True, "external_id": external_id, "counts": counts,
            "erased_event_seqs": len(erased_seqs)}


def run_retention_job(database_url: str | None = None, *, dry_run: bool = False) -> dict:
    """Standalone entry point for cron/scheduled retention enforcement."""
    from backend.app.core.db import make_engine, make_session_factory
    settings = get_settings()
    engine = make_engine(database_url or settings.database_url)
    factory = make_session_factory(engine)
    try:
        with factory() as db:
            result = run_retention(db, dry_run=dry_run, actor="retention-job")
            db.commit()
            return result
    finally:
        engine.dispose()
