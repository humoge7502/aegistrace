"""Event ingestion dispatcher: raw events (hash-chained) -> graph -> deviations
-> detections -> trust decisions.

One transaction per batch; a bad event fails the batch with a 422 naming the
index (clients can resend; RawEvent is append-only for replay). `on_error="continue"`
gives per-event savepoint isolation instead. Events carrying an `event_id` are
idempotent per tenant.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.certs import service as cert_service
from backend.app.collect.schemas import EventIn
from backend.app.core.config import get_settings
from backend.app.core.security import CONTENT_KEYS, hash_content_value, redact_strings
from backend.app.core.usage import bump_usage
from backend.app.detect import engine as detect_engine
from backend.app.domain import models
from backend.app.domain.enums import (
    EdgeKind,
    EventKind,
    ExecutionStatus,
    IntegrityKind,
    NodeKind,
    Severity,
    TrustState,
)
from backend.app.evidence import chain as chain_service
from backend.app.graph import service as graph
from backend.app.trust import engine as trust


def sanitize_payload(payload: dict, allow_content: bool) -> dict:
    """Defense in depth (ADR-005): secret-pattern strings are always redacted;
    raw content under CONTENT_KEYS is hashed unless the operator has explicitly
    enabled AEGISTRACE_ALLOW_CONTENT. Already-hashed values pass through."""
    def clean(node):
        if isinstance(node, str):
            return node if node.startswith("sha256:") else hash_content_value(node)
        if isinstance(node, dict):
            return {k: clean(v) for k, v in node.items()}
        if isinstance(node, list):
            return [clean(v) for v in node]
        return node

    def walk(node):
        if isinstance(node, dict):
            return {k: clean(v) if k in CONTENT_KEYS else walk(v) for k, v in node.items()}
        if isinstance(node, list):
            return [walk(v) for v in node]
        return node

    out = redact_strings(payload)
    if allow_content:
        return out
    return walk(out)


def parse_event_ts(ts: str | None, skew_seconds: int) -> datetime | None:
    """Validate a client-supplied ISO-8601 timestamp. Past timestamps are allowed
    (offline buffered events); timestamps too far in the future are rejected."""
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        raise ValueError("invalid event timestamp (expected ISO-8601)")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    now = datetime.now(timezone.utc)
    if dt > now + timedelta(seconds=max(0, skew_seconds)):
        raise ValueError("event timestamp is too far in the future")
    return dt


def process_event(session: Session, tenant_id: uuid.UUID, event: EventIn,
                  signing_key=None, key_id: str | None = None,
                  tenant_name: str = "unknown") -> dict:
    """Apply one event; returns a small acknowledgement dict."""
    settings = get_settings()
    tenant = session.get(models.Tenant, tenant_id)
    tenant_settings = (tenant.settings if tenant is not None else None) or {}
    allow_content = tenant_settings.get("allow_content")
    if allow_content is None:
        allow_content = settings.allow_content

    # idempotency: a repeated event_id is acknowledged without re-applying
    if event.event_id:
        existing = session.execute(
            select(models.RawEvent.id).where(
                models.RawEvent.tenant_id == tenant_id,
                models.RawEvent.event_id == event.event_id,
            )
        ).first()
        if existing is not None:
            return {"deduplicated": True, "event_id": event.event_id, "kind": event.kind}

    event_ts = parse_event_ts(event.ts, settings.event_timestamp_skew_seconds)
    payload = sanitize_payload(event.payload or {}, allow_content)
    kind = EventKind(event.kind)

    raw = chain_service.append_raw_event(
        session, tenant_id,
        kind=kind,
        execution_external_id=event.execution_external_id,
        payload=payload,
        event_id=event.event_id,
        schema_version=event.schema_version or "1",
        event_ts=event_ts,
    )

    if kind == EventKind.EXECUTION_STARTED:
        result = _on_execution_started(session, tenant_id, event, payload)
    elif kind in (EventKind.STEP_ENDED, EventKind.STEP_STARTED):
        result = _on_step(session, tenant_id, event, payload, ended=(kind == EventKind.STEP_ENDED))
    elif kind == EventKind.COMPONENT_OBSERVED:
        result = _on_component_observed(session, tenant_id, event, payload)
    elif kind == EventKind.COMPONENT_DEPENDENCY:
        result = _on_component_dependency(session, tenant_id, event, payload)
    elif kind == EventKind.OUTPUT_PRODUCED:
        result = _on_output(session, tenant_id, event, payload)
    elif kind == EventKind.PROMPT_PINNED:
        result = _on_prompt(session, tenant_id, event, payload)
    elif kind == EventKind.EXECUTION_FINISHED:
        result = _on_execution_finished(session, tenant_id, event, payload,
                                        signing_key, key_id, tenant_name)
    else:  # pragma: no cover - guarded by schema
        raise ValueError(f"unhandled event kind {kind}")
    session.flush()
    result = dict(result)
    result["chain_seq"] = raw.chain_seq
    if event.event_id:
        result["event_id"] = event.event_id
    return result


def _require_execution(session: Session, tenant_id: uuid.UUID, event: EventIn) -> models.Execution:
    if not event.execution_external_id:
        raise ValueError("execution_external_id required for this event kind")
    ex = graph.get_execution_by_external(session, tenant_id, event.execution_external_id)
    if ex is None:
        raise ValueError(f"unknown execution {event.execution_external_id} (send execution.started first)")
    return ex


def _select_baseline(session: Session, tenant_id: uuid.UUID, agent_ref: str,
                     environment: str | None) -> models.Baseline | None:
    candidates = session.execute(
        select(models.Baseline).where(
            models.Baseline.tenant_id == tenant_id,
            models.Baseline.agent_ref == agent_ref,
            models.Baseline.active.is_(True),
        ).order_by(models.Baseline.created_at.desc())
    ).scalars().all()
    if environment:
        for b in candidates:
            if b.environment == environment:
                return b
        for b in candidates:
            if b.environment is None:
                return b
        return None
    for b in candidates:
        if b.environment is None:
            return b
    return None


def _on_execution_started(session: Session, tenant_id: uuid.UUID, event: EventIn, payload: dict) -> dict:
    external_id = event.execution_external_id or payload.get("run_id")
    if not external_id:
        raise ValueError("execution.started requires execution_external_id")
    agent_ref = payload.get("agent_ref", "unknown-agent")
    agent_version = payload.get("agent_version")
    environment = payload.get("environment")
    existing = graph.get_execution_by_external(session, tenant_id, external_id)
    if existing is not None:
        return {"execution_id": str(existing.id), "deduplicated": True}
    baseline = _select_baseline(session, tenant_id, agent_ref, environment)
    ex = models.Execution(
        tenant_id=tenant_id,
        external_id=external_id,
        baseline_id=baseline.id if baseline else None,
        agent_ref=agent_ref,
        agent_version=agent_version,
        environment=environment,
        project=payload.get("project"),
        trace_id=payload.get("trace_id"),
        parent_external_id=payload.get("parent_execution_id") or payload.get("parent_run_id"),
        meta={"prompt_hashes": {}, "rerun_of": payload.get("rerun_of")},
    )
    user_ref = payload.get("user_ref") or payload.get("user_id_hash") or payload.get("user")
    if user_ref:
        ex.meta = {**(ex.meta or {}), "user": str(user_ref)}
    session.add(ex)
    session.flush()
    bump_usage(session, tenant_id, executions_started=1)

    # pre-register expected components (with expected digests) from the baseline
    if baseline is not None:
        digests = baseline.doc.get("component_digests", {})
        for step in baseline.doc.get("steps", []):
            target = step.get("target")
            if not target:
                continue
            comp = graph.upsert_component(
                session, tenant_id,
                kind=graph._component_kind_for_step(step.get("kind", "custom")),
                name=target, version=step.get("version"),
                digest_observed=None,
            )
            expected = digests.get(target) or step.get("digest")
            if expected and not comp.digest_expected:
                comp.digest_expected = expected
    return {"execution_id": str(ex.id), "baseline_id": str(baseline.id) if baseline else None,
            "baseline_found": baseline is not None}


def _on_step(session: Session, tenant_id: uuid.UUID, event: EventIn, payload: dict, ended: bool) -> dict:
    # only step.ended contributes to the observed path; step.started is stored
    # in the raw log only (prevents double-recording and premature accounting)
    _require_execution(session, tenant_id, event)
    if not ended:
        return {"recorded": False, "reason": "step.started kept in raw log only; send step.ended to record"}
    ex = _require_execution(session, tenant_id, event)
    graph.record_step(session, tenant_id, ex, payload)
    return {"recorded": True, "steps": len(ex.steps)}


def _on_component_observed(session: Session, tenant_id: uuid.UUID, event: EventIn, payload: dict) -> dict:
    comp = graph.upsert_component(
        session, tenant_id,
        kind=payload.get("kind", "external_service"),
        name=payload.get("name") or payload.get("target") or "unknown",
        version=payload.get("version"),
        digest_observed=payload.get("digest"),
        meta=payload.get("meta"),
    )
    if event.execution_external_id:
        ex = _require_execution(session, tenant_id, event)
        session.add(models.Edge(
            tenant_id=tenant_id,
            src_kind=NodeKind.EXECUTION, src_id=ex.id,
            dst_kind=NodeKind.COMPONENT, dst_id=comp.id,
            kind=EdgeKind.STEP, execution_id=ex.id,
        ))
    deps = payload.get("depends_on") or (payload.get("meta") or {}).get("depends_on")
    linked = 0
    if isinstance(deps, list):
        for dep in deps[:100]:
            if isinstance(dep, dict) and (dep.get("name") or dep.get("target")):
                target = graph.upsert_component(
                    session, tenant_id,
                    kind=dep.get("kind", "dependency"),
                    name=dep.get("name") or dep.get("target"),
                    version=dep.get("version"),
                    digest_observed=dep.get("digest"),
                )
                graph.record_dependency(session, tenant_id, comp, target)
                linked += 1
    return {"component_id": str(comp.id), "dependencies_linked": linked}


def _on_component_dependency(session: Session, tenant_id: uuid.UUID, event: EventIn, payload: dict) -> dict:
    """Declared component-to-component dependency edge (e.g. tool -> package,
    agent -> model). Creates the DEPENDS_ON edge used by blast-radius traversals."""
    src = payload.get("source") or payload.get("from")
    dst = payload.get("target") or payload.get("to") or payload.get("depends_on")
    if not isinstance(src, dict) or not isinstance(dst, dict):
        raise ValueError("component.dependency requires source and target objects")
    if not (src.get("name") and dst.get("name")):
        raise ValueError("component.dependency source/target require a name")
    source = graph.upsert_component(
        session, tenant_id, kind=src.get("kind", "agent"), name=src["name"],
        version=src.get("version"), digest_observed=src.get("digest"), meta=src.get("meta"),
    )
    target = graph.upsert_component(
        session, tenant_id, kind=dst.get("kind", "dependency"), name=dst["name"],
        version=dst.get("version"), digest_observed=dst.get("digest"), meta=dst.get("meta"),
    )
    edge = graph.record_dependency(session, tenant_id, source, target, relation=payload.get("relation"))
    return {"source_id": str(source.id), "target_id": str(target.id), "edge_id": str(edge.id)}


def _on_output(session: Session, tenant_id: uuid.UUID, event: EventIn, payload: dict) -> dict:
    ex = _require_execution(session, tenant_id, event)
    out = graph.record_output(session, tenant_id, ex, payload)
    bump_usage(session, tenant_id, outputs_produced=1)
    return {"output_id": str(out.id), "digest": out.digest}


def _on_prompt(session: Session, tenant_id: uuid.UUID, event: EventIn, payload: dict) -> dict:
    ex = _require_execution(session, tenant_id, event)
    role = payload.get("role", "user")
    digest = payload.get("hash")
    if not digest:
        raise ValueError("prompt.pinned requires hash")
    meta = dict(ex.meta or {})
    hashes = dict(meta.get("prompt_hashes", {}))
    hashes[role] = digest
    meta["prompt_hashes"] = hashes
    ex.meta = meta
    return {"pinned": role}


def _resolve_signer(session: Session, signing_key, key_id: str | None):
    if signing_key is not None and key_id:
        return signing_key, key_id
    from backend.app.evidence import keys as key_service
    return key_service.get_active_signer(session, get_settings())


def _on_execution_finished(session: Session, tenant_id: uuid.UUID, event: EventIn, payload: dict,
                           signing_key, key_id: str | None, tenant_name: str) -> dict:
    external_id = event.execution_external_id or payload.get("execution_external_id")
    if not external_id:
        raise ValueError("execution.finished requires execution_external_id (envelope or payload)")
    ex = graph.get_execution_by_external(session, tenant_id, external_id)
    if ex is None:
        raise ValueError(f"unknown execution {external_id}")
    if ex.finished_at is not None:
        return {"execution_id": str(ex.id), "trust_state": ex.trust_state.value,
                "deviations": 0, "certificate": None, "deduplicated": True}
    if payload.get("status") == "failed":
        ex.status = ExecutionStatus.FAILED

    baseline = session.get(models.Baseline, ex.baseline_id) if ex.baseline_id else None
    policy = trust.get_default_policy(session, tenant_id)
    graph.finish_execution(session, tenant_id, ex)

    deviations: list[dict] = []
    if baseline is not None and ex.status != ExecutionStatus.FAILED:
        deviations = graph.compare_baseline(baseline.doc, baseline.mode.value, ex)

    event_ids: list[uuid.UUID] = []
    for d in deviations:
        ie = models.IntegrityEvent(
            tenant_id=tenant_id, execution_id=ex.id,
            kind=IntegrityKind(d["kind"]),
            severity=Severity(d["severity"]),
            title=d["title"], expected=d.get("expected"), observed=d.get("observed"),
            evidence={"fingerprint": ex.fingerprint},
        )
        session.add(ie)
        session.flush()
        event_ids.append(ie.id)

    # runtime threat detections (alert-only unless the tenant policy enforces them)
    detections = detect_engine.run_detections(session, tenant_id, ex,
                                              baseline.doc if baseline else None)
    if detections:
        bump_usage(session, tenant_id, detections_created=len(detections))
    detection_summaries = [
        {"id": str(d.id), "severity": d.severity.value, "confidence": d.confidence,
         "rule_id": d.rule_id, "title": d.title}
        for d in detections
    ]

    def _issue_cert(target_execution: models.Execution, state: TrustState, reason: str, evidence: dict):
        sk, kid = _resolve_signer(session, signing_key, key_id)
        return cert_service.issue_certificate(
            session, tenant_id, target_execution, state, reason, evidence,
            signing_key=sk, key_id=kid, tenant_name=tenant_name,
        )

    state = trust.decide_execution(
        session, tenant_id, ex, deviations, event_ids,
        policy_rules=policy.rules, baseline=baseline, cert_issuer=_issue_cert,
        detections=detection_summaries,
    )
    cert_serial = None
    if state in (TrustState.TRUSTED, TrustState.RE_CERTIFIED):
        cert = session.execute(
            select(models.Certificate).where(
                models.Certificate.tenant_id == tenant_id,
                models.Certificate.execution_id == ex.id,
            ).order_by(models.Certificate.issued_at.desc())
        ).scalars().first()
        cert_serial = cert.serial if cert else None
    return {"execution_id": str(ex.id), "trust_state": state.value,
            "deviations": len(deviations), "detections": len(detections),
            "certificate": cert_serial}
