"""Per-tenant hash chains for raw provenance events and audit rows.

Each entry stores `chain_seq`, `prev_hash` and `entry_hash`, where

    entry_hash = "sha256:" + sha256(prev_hash + canonical_json(entry_fields))

and `entry_fields` are exactly the persisted, serializable fields of the row.
The tenant row holds the current chain head. Retention pruning advances a floor
anchor (`event_chain_floor_seq`, `event_chain_floor_hash`) so that the retained
suffix remains verifiable after old rows are deleted.

Tamper evidence, not truth: a chain proves the recorded log has not been altered
*by someone without write access to the tenant row* (including its head). An
attacker who can rewrite both the log and the head is out of scope (see
docs/security/evidence-model.md).
"""

from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timezone

from sqlalchemy import select, text, update
from sqlalchemy.orm import Session

from backend.app.core.crypto import canonical_json
from backend.app.domain import models
from backend.app.domain.models import GENESIS_HASH


def _iso_utc(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def chain_hash(prev_hash: str, entry_fields: dict) -> str:
    payload = (prev_hash + "\n").encode("utf-8") + canonical_json(entry_fields)
    return "sha256:" + hashlib.sha256(payload).hexdigest()


def _raw_event_fields(raw: models.RawEvent) -> dict:
    return {
        "tenant_id": str(raw.tenant_id),
        "chain_seq": raw.chain_seq,
        "event_id": raw.event_id,
        "kind": raw.kind.value if hasattr(raw.kind, "value") else raw.kind,
        "execution_external_id": raw.execution_external_id,
        "payload": raw.payload,
        "schema_version": raw.schema_version,
        "event_ts": _iso_utc(raw.event_ts),
        "received_at": _iso_utc(raw.received_at),
    }


def _audit_fields(row: models.AuditLog) -> dict:
    return {
        "tenant_id": str(row.tenant_id),
        "chain_seq": row.chain_seq,
        "actor": row.actor,
        "action": row.action,
        "object_kind": row.object_kind,
        "object_id": row.object_id,
        "detail": row.detail,
        "created_at": _iso_utc(row.created_at),
    }


def _locked_tenant(session: Session, tenant_id: uuid.UUID) -> models.Tenant:
    """Fetch the tenant row while serialising chain appends per tenant.

    PostgreSQL: use a transaction-scoped advisory lock keyed by the tenant id
    (``pg_advisory_xact_lock``) instead of row locks on ``tenants``. Why:
    every child table (``raw_events``, ``audit_log``, ``ingest_jobs``, ...) has a
    foreign key to ``tenants``, so INSERTs acquire ``FOR KEY SHARE`` on the tenant
    row; combined with ``SELECT ... FOR UPDATE`` / concurrent ``UPDATE`` on the same
    row that produces FK-lock deadlocks under concurrent API + worker traffic
    (reproduced on PostgreSQL 16 in the Docker Compose stack). The advisory lock has
    no FK interaction, serialises chain writers cleanly per tenant and releases
    automatically at commit/rollback. The tenant row is then refreshed
    (``populate_existing=True``) to read the latest committed chain head.

    SQLite: flush and issue a no-op UPDATE to force the database write lock before
    reading the chain head (other writers wait per busy_timeout)."""
    dialect = session.get_bind().dialect.name
    if dialect == "postgresql":
        # Flush pending changes to the tenant row (org settings, plan, retention floor,
        # approval toggles) BEFORE refreshing with populate_existing=True; otherwise the
        # refresh discards unflushed edits (regression caught by PostgreSQL CI).
        session.flush()
        session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:tenant_key, 0))"),
            {"tenant_key": str(tenant_id)},
        )
        return session.execute(
            select(models.Tenant).where(models.Tenant.id == tenant_id)
            .execution_options(populate_existing=True)
        ).scalar_one()

    session.flush()
    session.execute(
        update(models.Tenant)
        .where(models.Tenant.id == tenant_id)
        .values(event_chain_seq=models.Tenant.event_chain_seq)
        .execution_options(synchronize_session=False)
    )
    return session.execute(
        select(models.Tenant).where(models.Tenant.id == tenant_id)
        .execution_options(populate_existing=True)
    ).scalar_one()


def append_raw_event(
    session: Session,
    tenant_id: uuid.UUID,
    *,
    kind,
    execution_external_id: str | None,
    payload: dict,
    event_id: str | None = None,
    schema_version: str = "1",
    event_ts: datetime | None = None,
    received_at: datetime | None = None,
) -> models.RawEvent:
    """Append one hash-chained raw event. The caller owns the transaction."""
    tenant = _locked_tenant(session, tenant_id)
    seq = (tenant.event_chain_seq or 0) + 1
    prev = tenant.event_chain_head or GENESIS_HASH
    raw = models.RawEvent(
        tenant_id=tenant_id,
        execution_external_id=execution_external_id,
        event_id=event_id,
        kind=kind,
        payload=payload,
        schema_version=schema_version,
        event_ts=event_ts,
        received_at=received_at or models.utcnow(),
        chain_seq=seq,
        prev_hash=prev,
    )
    raw.entry_hash = chain_hash(prev, _raw_event_fields(raw))
    tenant.event_chain_seq = seq
    tenant.event_chain_head = raw.entry_hash
    session.add(raw)
    session.flush()
    return raw


def append_audit(
    session: Session,
    tenant_id: uuid.UUID | None,
    *,
    actor: str,
    action: str,
    object_kind: str,
    object_id: str,
    detail: dict | None = None,
    created_at: datetime | None = None,
) -> models.AuditLog:
    """Append a hash-chained audit row (or an unchained row when tenant-less)."""
    row = models.AuditLog(
        tenant_id=tenant_id,
        actor=actor,
        action=action,
        object_kind=object_kind,
        object_id=object_id,
        detail=detail or {},
        created_at=created_at or models.utcnow(),
    )
    if tenant_id is not None:
        tenant = _locked_tenant(session, tenant_id)
        seq = (tenant.audit_chain_seq or 0) + 1
        prev = tenant.audit_chain_head or GENESIS_HASH
        row.chain_seq = seq
        row.prev_hash = prev
        row.entry_hash = chain_hash(prev, _audit_fields(row))
        tenant.audit_chain_seq = seq
        tenant.audit_chain_head = row.entry_hash
    session.add(row)
    session.flush()
    return row


def _erased_seqs(session: Session, tenant_id: uuid.UUID) -> set[int]:
    seqs: set[int] = set()
    for log in session.execute(
        select(models.ErasureLog).where(models.ErasureLog.tenant_id == tenant_id)
    ).scalars().all():
        for s in (log.erased_event_seqs or []):
            try:
                seqs.add(int(s))
            except (TypeError, ValueError):
                pass
    return seqs


def verify_event_chain(session: Session, tenant_id: uuid.UUID) -> dict:
    """Recompute the raw-event chain for a tenant from its floor anchor.

    Two authorised deletion mechanisms are honoured:
    - retention prefix pruning: tenant.event_chain_floor_{seq,hash} anchor;
    - erasure requests: sequence numbers recorded in `erasure_log` (gaps and
      trailing deletions are accepted only for those exact sequences)."""
    tenant = session.get(models.Tenant, tenant_id)
    if tenant is None:
        return {"valid": False, "reason": "tenant not found", "checked": 0}
    floor_seq = tenant.event_chain_floor_seq or 0
    floor_hash = tenant.event_chain_floor_hash or GENESIS_HASH
    erased = _erased_seqs(session, tenant_id)
    rows = session.execute(
        select(models.RawEvent)
        .where(models.RawEvent.tenant_id == tenant_id,
               models.RawEvent.chain_seq.is_not(None),
               models.RawEvent.chain_seq > floor_seq)
        .order_by(models.RawEvent.chain_seq.asc())
    ).scalars().all()

    expected_seq = floor_seq + 1
    expected_prev = floor_hash
    errors: list[dict] = []
    last_hash = floor_hash
    last_seq = floor_seq
    for row in rows:
        recomputed = chain_hash(row.prev_hash or GENESIS_HASH, _raw_event_fields(row))
        if row.chain_seq != expected_seq:
            gap = set(range(expected_seq, row.chain_seq))
            if gap <= erased:
                expected_prev = row.prev_hash  # authorised deletion of the gap
            else:
                errors.append({"seq": row.chain_seq, "error": "sequence gap",
                               "expected_seq": expected_seq,
                               "unauthorised_missing": sorted(gap - erased)[:10]})
            expected_seq = row.chain_seq
        if row.prev_hash != expected_prev:
            errors.append({"seq": row.chain_seq, "error": "prev_hash does not link to prior entry",
                           "expected_prev": expected_prev, "stored_prev": row.prev_hash})
        if row.entry_hash != recomputed:
            errors.append({"seq": row.chain_seq, "error": "entry_hash mismatch (row modified)",
                           "stored": row.entry_hash, "recomputed": recomputed})
        expected_prev = row.entry_hash
        last_hash = row.entry_hash
        last_seq = row.chain_seq
        expected_seq = row.chain_seq + 1

    head_seq = tenant.event_chain_seq or 0
    head_hash = tenant.event_chain_head or GENESIS_HASH
    if head_seq > last_seq:
        tail = set(range(last_seq + 1, head_seq + 1))
        if not (tail <= erased):
            errors.append({"seq": head_seq, "error": "tenant chain head is beyond the last stored entry",
                           "unauthorised_missing": sorted(tail - erased)[:10]})
        head_matches = True  # trailing entries were erased under recorded authorisation
    elif rows:
        head_matches = head_hash == last_hash
        if not head_matches:
            errors.append({"seq": last_seq, "error": "tenant chain head does not match last entry",
                           "head": head_hash, "computed_last": last_hash})
    else:
        head_matches = head_hash == floor_hash or head_seq == floor_seq
    return {
        "valid": not errors,
        "chain": "raw_events",
        "checked": len(rows),
        "floor_seq": floor_seq,
        "head_seq": head_seq,
        "head_hash": head_hash,
        "head_matches": bool(head_matches),
        "erasures_authorised": len(erased),
        "errors": errors[:20],
    }


def verify_audit_chain(session: Session, tenant_id: uuid.UUID) -> dict:
    tenant = session.get(models.Tenant, tenant_id)
    if tenant is None:
        return {"valid": False, "reason": "tenant not found", "checked": 0}
    floor_seq = tenant.audit_chain_floor_seq or 0
    floor_hash = tenant.audit_chain_floor_hash or GENESIS_HASH
    rows = session.execute(
        select(models.AuditLog)
        .where(models.AuditLog.tenant_id == tenant_id,
               models.AuditLog.chain_seq.is_not(None),
               models.AuditLog.chain_seq > floor_seq)
        .order_by(models.AuditLog.chain_seq.asc())
    ).scalars().all()

    expected_seq = floor_seq + 1
    expected_prev = floor_hash
    errors: list[dict] = []
    last_hash = floor_hash
    for row in rows:
        recomputed = chain_hash(row.prev_hash or GENESIS_HASH, _audit_fields(row))
        if row.chain_seq != expected_seq:
            errors.append({"seq": row.chain_seq, "error": "sequence gap",
                           "expected_seq": expected_seq})
            expected_seq = row.chain_seq
        if row.prev_hash != expected_prev:
            errors.append({"seq": row.chain_seq, "error": "prev_hash does not link to prior entry"})
        if row.entry_hash != recomputed:
            errors.append({"seq": row.chain_seq, "error": "entry_hash mismatch (row modified)"})
        expected_prev = row.entry_hash
        last_hash = row.entry_hash
        expected_seq = row.chain_seq + 1

    if rows and tenant.audit_chain_head != last_hash:
        errors.append({"seq": rows[-1].chain_seq, "error": "tenant audit head does not match last entry"})
    return {
        "valid": not errors,
        "chain": "audit_log",
        "checked": len(rows),
        "floor_seq": floor_seq,
        "head_seq": tenant.audit_chain_seq,
        "head_hash": tenant.audit_chain_head,
        "errors": errors[:20],
    }


def verify_all_chains(session: Session, tenant_id: uuid.UUID) -> dict:
    events = verify_event_chain(session, tenant_id)
    audit = verify_audit_chain(session, tenant_id)
    return {"valid": events["valid"] and audit["valid"], "raw_events": events, "audit_log": audit}
