"""REST API v1 — provenance, graph, trust, certificates, incidents, policies, audit.

Domain routers live alongside: `security.py` (detections), `evidence.py` (keys,
bundles, chain verification), `investigations.py`, `admin.py` (key lifecycle,
org settings, usage, retention, erasure). All four mount their own `/api/v1`
prefix and are registered in `backend/app/main.py`.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.api.common import (
    INGEST_ROLES,
    MUTATE_ROLES,
    READ_ROLES,
    audit_record,
    certificate_dict,
    component_dict,
    execution_dict,
    get_component,
    get_execution,
    incident_dict,
    integrity_event_dict,
    iso,
    output_dict,
)
from backend.app.api.deps import get_auth, get_db, require_role, tenant_uuid
from backend.app.certs import service as cert_service
from backend.app.collect.schemas import (
    ApiKeyCreateIn,
    BaselineIn,
    EventBatchIn,
    IncidentActionIn,
    PolicySimulationIn,
    TrustChangeIn,
)
from backend.app.core import entitlements
from backend.app.core.config import get_settings
from backend.app.core.security import generate_api_key, hash_api_key, key_prefix
from backend.app.core.usage import bump_usage
from backend.app.domain import models
from backend.app.domain.enums import (
    EdgeKind,
    ExecutionStatus,
    FingerprintMode,
    IncidentStatus,
    NodeKind,
    Role,
    TrustState,
)
from backend.app.evidence import keys as key_service
from backend.app.governance import approvals as approval_service
from backend.app.impact import service as impact
from backend.app.policy.engine import effective_rules, simulate as simulate_policy
from backend.app.trust import engine as trust

router = APIRouter(prefix="/api/v1")


# --- ingestion -------------------------------------------------------------------


@router.post("/events/batch", tags=["ingest"])
def ingest_events(
    batch: EventBatchIn,
    request: Request,
    response: Response,
    on_error: str = "strict",
    db: Session = Depends(get_db),
    auth: dict = Depends(get_auth),
):
    require_role(auth, allowed=INGEST_ROLES)
    settings = get_settings()
    tenant_id = tenant_uuid(auth)

    if on_error not in ("strict", "continue"):
        raise HTTPException(status_code=422, detail="on_error must be 'strict' or 'continue'")

    # async queue path: enqueue + 202 (+ backpressure at queue max)
    if settings.ingest_async and request.query_params.get("sync") not in ("1", "true"):
        from backend.app.collect import queue as ingest_queue
        depth = ingest_queue.queue_depth(db)
        if depth >= settings.ingest_queue_max:
            raise HTTPException(status_code=503, detail="ingestion queue is full; retry later",
                                headers={"Retry-After": "5"})
        job = ingest_queue.enqueue_batch(db, tenant_id, [e.model_dump() for e in batch.events],
                                         auth["key_name"])
        audit_record(db, auth, "events.enqueue", "ingest_job", str(job.id),
                     {"events": len(batch.events)})
        request.app.state.metrics.bump("events_queued", len(batch.events))
        response.status_code = 202
        return {"accepted": len(batch.events), "queued": True, "job_id": str(job.id),
                "status": "queued"}

    from backend.app.collect.ingest import process_event
    signer_key, key_id = key_service.get_active_signer(db, settings,
                                                       request.app.state.signer_cache)
    tenant_row = db.get(models.Tenant, tenant_id)
    tenant_name = tenant_row.name if tenant_row else "unknown"

    if on_error == "continue":
        results: list[dict] = []
        errors: list[dict] = []
        for idx, event in enumerate(batch.events):
            try:
                with db.begin_nested():
                    results.append(process_event(db, tenant_id, event, signer_key, key_id, tenant_name))
            except ValueError as e:
                errors.append({"index": idx, "error": str(e)})
        bump_usage(db, tenant_id, events_ingested=len(results))
        audit_record(db, auth, "events.ingest", "event_batch", f"{len(results)}",
                     {"kinds": [e.kind for e in batch.events], "rejected": len(errors)})
        request.app.state.metrics.bump("events_ingested", len(results))
        return {"accepted": len(results), "rejected": len(errors), "errors": errors,
                "results": results}

    results = []
    for idx, event in enumerate(batch.events):
        try:
            results.append(process_event(db, tenant_id, event, signer_key, key_id, tenant_name))
        except ValueError as e:
            raise HTTPException(status_code=422, detail=f"event[{idx}]: {e}")
    bump_usage(db, tenant_id, events_ingested=len(batch.events))
    audit_record(db, auth, "events.ingest", "event_batch", f"{len(batch.events)}",
                 {"kinds": [e.kind for e in batch.events]})
    request.app.state.metrics.bump("events_ingested", len(batch.events))
    return {"accepted": len(results), "results": results}


@router.post("/ingest/otlp/v1/traces", tags=["ingest"])
async def ingest_otlp_traces(
    request: Request,
    db: Session = Depends(get_db),
    auth: dict = Depends(get_auth),
):
    """Optional OTLP/HTTP JSON trace receiver (AG-005).

    Disabled unless ``AEGISTRACE_OTEL_INGEST_ENABLED=true``. Maps GenAI/MCP/tool/retrieval
    spans to standard provenance events and processes them through the normal ingestion
    pipeline (hash chain, baselines, detections, certificates). Returns the OTLP partial
    success shape ``{"partialSuccess": {}}``.
    """
    require_role(auth, allowed=INGEST_ROLES)
    settings = get_settings()
    if not getattr(settings, "otel_ingest_enabled", False):
        raise HTTPException(status_code=404, detail="OTLP span ingestion is not enabled "
                                                    "(set AEGISTRACE_OTEL_INGEST_ENABLED=true)")
    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="OTLP payload must be JSON")
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="OTLP payload must be an object")
    from backend.app.collect.otlp import map_otlp_traces
    from backend.app.collect.schemas import EventIn
    raw_events = map_otlp_traces(payload)
    if not raw_events:
        return {"partialSuccess": {}, "accepted": 0}
    tenant_id = tenant_uuid(auth)
    from backend.app.collect.ingest import process_event
    signer_key, key_id = key_service.get_active_signer(db, settings, request.app.state.signer_cache)
    tenant_row = db.get(models.Tenant, tenant_id)
    tenant_name = tenant_row.name if tenant_row else "unknown"
    accepted = 0
    for idx, raw in enumerate(raw_events):
        ev = EventIn(**raw)
        try:
            with db.begin_nested():
                process_event(db, tenant_id, ev, signer_key, key_id, tenant_name)
            accepted += 1
        except ValueError:
            continue
    bump_usage(db, tenant_id, events_ingested=accepted)
    audit_record(db, auth, "events.ingest.otlp", "otlp_traces", f"{accepted}",
                 {"accepted": accepted, "mapped": len(raw_events)})
    request.app.state.metrics.bump("events_ingested", accepted)
    return {"partialSuccess": {}, "accepted": accepted, "mapped": len(raw_events)}


@router.get("/ingest/jobs/{job_id}", tags=["ingest"])
def get_ingest_job(job_id: str, db: Session = Depends(get_db), auth: dict = Depends(get_auth)):
    require_role(auth, allowed={Role.ADMIN, Role.OPERATOR, Role.AGENT})
    try:
        job = db.get(models.IngestJob, uuid.UUID(job_id))
    except ValueError:
        raise HTTPException(status_code=400, detail="invalid job id")
    if job is None or job.tenant_id != tenant_uuid(auth):
        raise HTTPException(status_code=404, detail="job not found")
    return {"job_id": str(job.id), "status": job.status.value, "attempts": job.attempts,
            "events": len(job.events or []), "result": job.result or {}, "error": job.error,
            "created_at": iso(job.created_at), "started_at": iso(job.started_at),
            "finished_at": iso(job.finished_at)}


# --- baselines ---------------------------------------------------------------------


@router.post("/baselines", tags=["baselines"])
def create_baseline(b: BaselineIn, db: Session = Depends(get_db), auth: dict = Depends(get_auth)):
    require_role(auth, allowed=MUTATE_ROLES)
    if b.mode not in (m.value for m in FingerprintMode):
        raise HTTPException(status_code=422, detail=f"invalid mode {b.mode}")
    doc = {
        "steps": [s.model_dump() for s in b.steps], "allowed": b.allowed,
        "component_digests": b.component_digests, "prompt_hashes": b.prompt_hashes,
    }
    if b.allowed_destinations:
        doc["allowed_destinations"] = b.allowed_destinations
    if b.document_hashes:
        doc["document_hashes"] = b.document_hashes
    row = models.Baseline(
        tenant_id=tenant_uuid(auth), agent_ref=b.agent_ref, agent_version=b.agent_version,
        environment=b.environment, mode=FingerprintMode(b.mode), doc=doc,
    )
    db.add(row)
    db.flush()
    audit_record(db, auth, "baseline.create", "baseline", str(row.id),
                 {"agent_ref": b.agent_ref, "environment": b.environment, "mode": b.mode})
    return {"id": str(row.id), "agent_ref": row.agent_ref, "mode": row.mode.value,
            "environment": row.environment}


@router.get("/baselines", tags=["baselines"])
def list_baselines(db: Session = Depends(get_db), auth: dict = Depends(get_auth)):
    require_role(auth, allowed=READ_ROLES)
    rows = db.execute(
        select(models.Baseline).where(models.Baseline.tenant_id == tenant_uuid(auth))
        .order_by(models.Baseline.created_at.desc())
    ).scalars().all()
    return [{"id": str(b.id), "agent_ref": b.agent_ref, "agent_version": b.agent_version,
             "environment": b.environment, "mode": b.mode.value, "active": b.active,
             "created_at": iso(b.created_at), "doc": b.doc} for b in rows]


# --- executions ----------------------------------------------------------------------


@router.get("/executions", tags=["executions"])
def list_executions(
    limit: int = 50, offset: int = 0,
    agent_ref: str | None = None, trust_state: str | None = None,
    environment: str | None = None, project: str | None = None, status: str | None = None,
    db: Session = Depends(get_db), auth: dict = Depends(get_auth),
):
    require_role(auth, allowed=READ_ROLES)
    q = select(models.Execution).where(models.Execution.tenant_id == tenant_uuid(auth))
    if agent_ref:
        q = q.where(models.Execution.agent_ref == agent_ref)
    if environment:
        q = q.where(models.Execution.environment == environment)
    if project:
        q = q.where(models.Execution.project == project)
    if trust_state:
        try:
            q = q.where(models.Execution.trust_state == TrustState(trust_state))
        except ValueError:
            raise HTTPException(status_code=422, detail=f"invalid trust_state {trust_state}")
    if status:
        try:
            q = q.where(models.Execution.status == ExecutionStatus(status))
        except ValueError:
            raise HTTPException(status_code=422, detail=f"invalid status {status}")
    q = q.order_by(models.Execution.started_at.desc()).offset(max(0, offset)).limit(max(0, min(limit, 200)))
    rows = db.execute(q).scalars().all()
    return [execution_dict(e, include_steps=False) for e in rows]


@router.get("/executions/{ident}", tags=["executions"])
def get_execution_route(ident: str, db: Session = Depends(get_db), auth: dict = Depends(get_auth)):
    require_role(auth, allowed=READ_ROLES)
    ex = get_execution(db, tenant_uuid(auth), ident)
    return execution_dict(ex)


@router.get("/executions/{ident}/passport", tags=["executions"])
def get_passport(ident: str, db: Session = Depends(get_db), auth: dict = Depends(get_auth)):
    """AI Execution Passport: machine-readable summary of everything that influenced
    this execution plus the trust verdict and its evidence."""
    require_role(auth, allowed=READ_ROLES)
    tenant_id = tenant_uuid(auth)
    ex = get_execution(db, tenant_id, ident)

    components = []
    for s in ex.steps or []:
        comp = db.get(models.Component, uuid.UUID(s["component_id"])) if s.get("component_id") else None
        components.append({
            "kind": s.get("kind"), "target": s.get("target"), "digest": s.get("digest"),
            "seq": s.get("seq"),
            "trust_state": comp.trust_state.value if comp else TrustState.UNKNOWN.value,
            "digest_expected": comp.digest_expected if comp else None,
            "digest_observed": comp.digest_observed if comp else None,
            "component_id": s.get("component_id"),
        })

    decisions = db.execute(
        select(models.TrustDecision).where(
            models.TrustDecision.tenant_id == tenant_id,
            models.TrustDecision.subject_kind == NodeKind.EXECUTION,
            models.TrustDecision.subject_id == ex.id,
        ).order_by(models.TrustDecision.created_at.desc())
    ).scalars().all()

    outputs = db.execute(
        select(models.Output).where(models.Output.tenant_id == tenant_id,
                                     models.Output.execution_id == ex.id)
    ).scalars().all()

    cert = db.execute(
        select(models.Certificate).where(
            models.Certificate.tenant_id == tenant_id,
            models.Certificate.execution_id == ex.id,
        ).order_by(models.Certificate.issued_at.desc())
    ).scalars().first()

    integrity_events = db.execute(
        select(models.IntegrityEvent).where(
            models.IntegrityEvent.tenant_id == tenant_id,
            models.IntegrityEvent.execution_id == ex.id,
        ).order_by(models.IntegrityEvent.created_at.desc())
    ).scalars().all()

    detections = db.execute(
        select(models.Detection).where(
            models.Detection.tenant_id == tenant_id,
            models.Detection.execution_id == ex.id,
        ).order_by(models.Detection.created_at.desc())
    ).scalars().all()

    return {
        "passport_version": "1",
        "execution": execution_dict(ex),
        "prompt_hashes": (ex.meta or {}).get("prompt_hashes", {}),
        "components": components,
        "outputs": [output_dict(o) for o in outputs],
        "trust": {
            "state": ex.trust_state.value,
            "decisions": [{
                "state": d.state.value, "reason": d.reason, "evidence": d.evidence,
                "decided_by": d.decided_by, "created_at": iso(d.created_at),
            } for d in decisions],
            "integrity_events": [integrity_event_dict(e) for e in integrity_events],
        },
        "detections": [{
            "id": str(d.id), "rule_id": d.rule_id, "rule_version": d.rule_version,
            "category": d.category, "title": d.title, "severity": d.severity.value,
            "confidence": d.confidence, "basis": d.basis.value, "status": d.status.value,
            "evidence": d.evidence, "created_at": iso(d.created_at),
        } for d in detections],
        "certificate": certificate_dict(cert, include_statement=True) if cert else None,
    }


@router.get("/executions/{ident}/graph", tags=["graph"])
def get_execution_graph(ident: str, db: Session = Depends(get_db), auth: dict = Depends(get_auth)):
    require_role(auth, allowed=READ_ROLES)
    tenant_id = tenant_uuid(auth)
    ex = get_execution(db, tenant_id, ident)

    edges = db.execute(
        select(models.Edge).where(
            models.Edge.tenant_id == tenant_id, models.Edge.execution_id == ex.id)
    ).scalars().all()

    nodes = [{"id": f"execution:{ex.id}", "type": "execution", "label": ex.external_id,
              "trust_state": ex.trust_state.value, "agent_ref": ex.agent_ref}]
    comp_nodes: dict[str, dict] = {}
    unexpected_targets: set[str] = set()
    mismatch_targets: set[str] = set()
    ievents = db.execute(
        select(models.IntegrityEvent).where(
            models.IntegrityEvent.tenant_id == tenant_id,
            models.IntegrityEvent.execution_id == ex.id)
    ).scalars().all()
    for ie in ievents:
        obs = (ie.observed or {})
        if ie.kind.value in ("unexpected_component", "path_deviation") and obs.get("target"):
            unexpected_targets.add(obs["target"])
        if ie.kind.value in ("digest_mismatch", "prompt_mismatch") and obs.get("target"):
            mismatch_targets.add(obs["target"])

    for e in edges:
        if e.kind == EdgeKind.STEP and e.dst_kind == NodeKind.COMPONENT:
            comp = db.get(models.Component, e.dst_id)
            if comp is None:
                continue
            key = f"component:{comp.id}"
            if key not in comp_nodes:
                comp_nodes[key] = {
                    "id": key, "type": "component", "component_kind": comp.kind.value,
                    "label": comp.name, "version": comp.version,
                    "trust_state": comp.trust_state.value,
                    "digest_observed": comp.digest_observed, "digest_expected": comp.digest_expected,
                    "deviation": comp.name in unexpected_targets or comp.name in mismatch_targets,
                }
        elif e.kind == EdgeKind.PRODUCED:
            out = db.get(models.Output, e.dst_id)
            if out is not None:
                nodes.append({"id": f"output:{out.id}", "type": "output", "label": out.external_id,
                              "trust_state": out.trust_state.value, "quarantined": out.quarantined,
                              "digest": out.digest})

    edge_list = []
    for e in sorted(edges, key=lambda x: (x.seq or 0)):
        edge_list.append({
            "src": f"{e.src_kind.value}:{e.src_id}", "dst": f"{e.dst_kind.value}:{e.dst_id}",
            "kind": e.kind.value, "seq": e.seq, "expected": e.expected,
        })
    for node in comp_nodes.values():
        if node["deviation"]:
            for el in edge_list:
                if el["dst"] == node["id"] and el["kind"] == "step":
                    el["expected"] = False

    return {"nodes": nodes + list(comp_nodes.values()), "edges": edge_list,
            "integrity_events": [integrity_event_dict(ie) for ie in ievents]}


@router.get("/executions/{ident}/lineage", tags=["graph"])
def get_execution_lineage(ident: str, db: Session = Depends(get_db), auth: dict = Depends(get_auth)):
    """Reverse provenance for one execution (what contributed to it)."""
    require_role(auth, allowed=READ_ROLES)
    tenant_id = tenant_uuid(auth)
    ex = get_execution(db, tenant_id, ident)
    return impact.execution_lineage(db, tenant_id, ex)


# --- graph traversal + impact ------------------------------------------------------


@router.get("/graph/traverse", tags=["graph"])
def graph_traverse(
    node_kind: str, node_id: str, direction: str = "forward", max_depth: int = 6,
    db: Session = Depends(get_db), auth: dict = Depends(get_auth),
):
    """Forward: what depends on this node. Backward: what influenced this node.
    Each hop carries an explicit confidence and basis (observed vs declared)."""
    require_role(auth, allowed=READ_ROLES)
    tenant_id = tenant_uuid(auth)
    if node_kind not in (n.value for n in NodeKind):
        raise HTTPException(status_code=422, detail=f"invalid node_kind {node_kind}")
    try:
        uid = uuid.UUID(node_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="invalid node_id (UUID required)")
    if node_kind == NodeKind.COMPONENT.value:
        if get_component(db, tenant_id, node_id) is None:  # raises 404
            raise HTTPException(status_code=404, detail="component not found")
    elif node_kind == NodeKind.EXECUTION.value:
        ex = db.get(models.Execution, uid)
        if ex is None or ex.tenant_id != tenant_id:
            raise HTTPException(status_code=404, detail="execution not found")
    elif node_kind == NodeKind.OUTPUT.value:
        out = db.get(models.Output, uid)
        if out is None or out.tenant_id != tenant_id:
            raise HTTPException(status_code=404, detail="output not found")
    return impact.traverse(db, tenant_id, node_kind, uid, direction=direction,
                           max_depth=max(1, min(max_depth, 10)))


@router.get("/impact/components/{ident}", tags=["components"])
def component_blast_radius(
    ident: str, since: str | None = None, until: str | None = None,
    db: Session = Depends(get_db), auth: dict = Depends(get_auth),
):
    """Dedicated blast-radius analysis: confirmed vs possible exposure, temporal
    window, dependent components, outputs, certificates, remediation."""
    require_role(auth, allowed=READ_ROLES)
    tenant_id = tenant_uuid(auth)
    comp = get_component(db, tenant_id, ident)
    return impact.blast_radius(db, tenant_id, comp,
                               since=impact._parse_dt(since), until=impact._parse_dt(until))


# --- components ---------------------------------------------------------------------


@router.get("/components", tags=["components"])
def list_components(kind: str | None = None, limit: int = 500,
                    db: Session = Depends(get_db), auth: dict = Depends(get_auth)):
    require_role(auth, allowed=READ_ROLES)
    q = select(models.Component).where(models.Component.tenant_id == tenant_uuid(auth))
    if kind:
        q = q.where(models.Component.kind == kind)
    rows = db.execute(
        q.order_by(models.Component.created_at.desc()).limit(max(1, min(limit, 1000)))
    ).scalars().all()
    return [component_dict(c) for c in rows]


@router.get("/components/{ident}/impact", tags=["components"])
def component_impact(ident: str, db: Session = Depends(get_db), auth: dict = Depends(get_auth)):
    """'What executions/outputs/certificates depend on this component?' — live view."""
    require_role(auth, allowed=READ_ROLES)
    comp = get_component(db, tenant_uuid(auth), ident)
    return trust.component_impact(db, tenant_uuid(auth), comp)


@router.post("/components/{ident}/trust", tags=["components"])
def change_component_trust(
    ident: str, body: TrustChangeIn,
    request: Request, db: Session = Depends(get_db), auth: dict = Depends(get_auth),
):
    require_role(auth, allowed=MUTATE_ROLES)
    comp = get_component(db, tenant_uuid(auth), ident)
    try:
        state = TrustState(body.state)
    except ValueError:
        raise HTTPException(status_code=422, detail=f"invalid trust state {body.state}")

    if state == TrustState.COMPROMISED:
        since = impact._parse_dt(body.compromised_since)
        result = trust.compromise_component(db, tenant_uuid(auth), comp, body.reason,
                                            compromised_since=since, actor=auth["key_name"])
        audit_record(db, auth, "component.compromised", "component", str(comp.id),
                     {"reason": body.reason, "affected": len(result["affected_executions"])})
        request.app.state.metrics.bump("components_compromised", 1)
        return result
    if state == TrustState.TRUSTED:
        result = trust.recover_component(db, tenant_uuid(auth), comp, body.reason,
                                         new_digest=body.new_digest, actor=auth["key_name"])
        audit_record(db, auth, "component.recovered", "component", str(comp.id),
                     {"reason": body.reason})
        return result
    raise HTTPException(
        status_code=422,
        detail="only COMPROMISED and TRUSTED may be set directly; other states are engine-managed",
    )


# --- integrity events / incidents ---------------------------------------------------------


@router.get("/integrity-events", tags=["integrity"])
def list_integrity_events(limit: int = 100, db: Session = Depends(get_db), auth: dict = Depends(get_auth)):
    require_role(auth, allowed=READ_ROLES)
    rows = db.execute(
        select(models.IntegrityEvent).where(models.IntegrityEvent.tenant_id == tenant_uuid(auth))
        .order_by(models.IntegrityEvent.created_at.desc()).limit(max(0, min(limit, 500)))
    ).scalars().all()
    return [integrity_event_dict(e) for e in rows]


@router.get("/incidents", tags=["incidents"])
def list_incidents(db: Session = Depends(get_db), auth: dict = Depends(get_auth)):
    require_role(auth, allowed=READ_ROLES)
    rows = db.execute(
        select(models.Incident).where(models.Incident.tenant_id == tenant_uuid(auth))
        .order_by(models.Incident.created_at.desc())
    ).scalars().all()
    return [incident_dict(i) for i in rows]


@router.post("/incidents/{ident}/actions", tags=["incidents"])
def incident_action(
    ident: str, body: IncidentActionIn,
    request: Request, db: Session = Depends(get_db), auth: dict = Depends(get_auth),
):
    require_role(auth, allowed=MUTATE_ROLES)
    try:
        inc = db.get(models.Incident, uuid.UUID(ident))
    except ValueError:
        raise HTTPException(status_code=400, detail="invalid incident id")
    if inc is None or inc.tenant_id != tenant_uuid(auth):
        raise HTTPException(status_code=404, detail="incident not found")

    if body.action == "contain":
        inc.status = IncidentStatus.CONTAINED
    elif body.action == "recover":
        inc.status = IncidentStatus.RECOVERING
        if body.new_digest and inc.root_component_id:
            comp = db.get(models.Component, inc.root_component_id)
            if comp is not None:
                comp.digest_expected = body.new_digest
    elif body.action == "resolve":
        inc.status = IncidentStatus.RESOLVED
        inc.resolved_at = models.utcnow()
    elif body.action == "rerun_note":
        inc.evidence = {**inc.evidence, "rerun_note": body.reason}
    audit_record(db, auth, f"incident.{body.action}", "incident", str(inc.id), {"reason": body.reason})
    return incident_dict(inc)


# --- certificates ----------------------------------------------------------------------------


@router.get("/certificates", tags=["certificates"])
def list_certificates(db: Session = Depends(get_db), auth: dict = Depends(get_auth)):
    require_role(auth, allowed=READ_ROLES)
    rows = db.execute(
        select(models.Certificate).where(models.Certificate.tenant_id == tenant_uuid(auth))
        .order_by(models.Certificate.issued_at.desc())
    ).scalars().all()
    return [certificate_dict(c) for c in rows]


@router.get("/certificates/{serial}", tags=["certificates"])
def get_certificate(serial: str, db: Session = Depends(get_db), auth: dict = Depends(get_auth)):
    require_role(auth, allowed=READ_ROLES)
    cert = db.execute(
        select(models.Certificate).where(models.Certificate.tenant_id == tenant_uuid(auth),
                                         models.Certificate.serial == serial)
    ).scalar_one_or_none()
    if cert is None:
        raise HTTPException(status_code=404, detail="certificate not found")
    return certificate_dict(cert, include_statement=True)


@router.post("/certificates/{serial}/verify", tags=["certificates"])
def verify_certificate(serial: str, request: Request, db: Session = Depends(get_db), auth: dict = Depends(get_auth)):
    require_role(auth, allowed=READ_ROLES)
    public_pem = request.app.state.public_key_pem
    result = cert_service.verify_certificate(db, tenant_uuid(auth), serial, public_pem)
    return {
        "valid": result.valid, "reason": result.reason, "serial": serial,
        "status": result.certificate.status.value if result.certificate else None,
        "statement": result.certificate.statement if result.certificate else None,
        "dsse_envelope": (cert_service.dsse_envelope_for(result.certificate)
                          if result.certificate else None),
    }


# --- policies ---------------------------------------------------------------------------------


@router.get("/policies", tags=["policies"])
def list_policies(db: Session = Depends(get_db), auth: dict = Depends(get_auth)):
    require_role(auth, allowed=READ_ROLES)
    rows = db.execute(
        select(models.Policy).where(models.Policy.tenant_id == tenant_uuid(auth))
    ).scalars().all()
    return [{"id": str(p.id), "name": p.name, "rules": p.rules,
             "effective_rules": effective_rules(p.rules), "is_default": p.is_default}
            for p in rows]


VALID_POLICY_RULES: dict[str, set[str] | type] = {
    "critical": {"UNTRUSTED", "DEGRADED", "UNKNOWN"},
    "high": {"UNTRUSTED", "DEGRADED", "UNKNOWN"},
    "medium": {"UNTRUSTED", "DEGRADED", "UNKNOWN"},
    "low": {"UNTRUSTED", "DEGRADED", "UNKNOWN"},
    "no_baseline": {"UNKNOWN", "DEGRADED", "UNTRUSTED"},
    "quarantine_outputs": bool,
    "certify_trusted": bool,
    "compromised_propagation": {"all_history", "from_compromise_time"},
    "enforce_detections": bool,
    "detection_min_confidence": float,
}


def _validate_policy_rules(rules: dict) -> None:
    for key, value in rules.items():
        if key not in VALID_POLICY_RULES:
            raise HTTPException(status_code=422, detail=f"unknown policy rule: {key}")
        allowed = VALID_POLICY_RULES[key]
        if allowed is bool:
            if not isinstance(value, bool):
                raise HTTPException(status_code=422, detail=f"{key} must be a boolean")
        elif allowed is float:
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not (0.0 <= float(value) <= 1.0):
                raise HTTPException(status_code=422, detail=f"{key} must be a number between 0 and 1")
        elif value not in allowed:
            raise HTTPException(status_code=422,
                                detail=f"{key} must be one of {sorted(allowed)}")


def _get_policy(db: Session, tenant_id: uuid.UUID, ident: str) -> models.Policy:
    try:
        pol = db.get(models.Policy, uuid.UUID(ident))
    except ValueError:
        raise HTTPException(status_code=400, detail="invalid policy id")
    if pol is None or pol.tenant_id != tenant_id:
        raise HTTPException(status_code=404, detail="policy not found")
    return pol


@router.put("/policies/{ident}", tags=["policies"])
def update_policy(ident: str, rules: dict, request: Request, approval_id: str | None = None,
                  db: Session = Depends(get_db), auth: dict = Depends(get_auth)):
    require_role(auth, minimum=Role.ADMIN)
    pol = _get_policy(db, tenant_uuid(auth), ident)
    _validate_policy_rules(rules)
    approval_service.guard(db, auth, request, "policy.update",
                           {"policy_id": str(pol.id), "rules": rules},
                           approval_id=approval_id, reason="policy update")
    pol.rules = rules
    next_rev = (db.execute(
        select(func.max(models.PolicyRevision.revision))
        .where(models.PolicyRevision.policy_id == pol.id)
    ).scalar_one() or 0) + 1
    rev = models.PolicyRevision(tenant_id=pol.tenant_id, policy_id=pol.id, revision=next_rev,
                                rules=rules, actor=auth["key_name"])
    db.add(rev)
    audit_record(db, auth, "policy.update", "policy", str(pol.id), {"rules": rules, "revision": next_rev})
    db.flush()
    return {"id": str(pol.id), "name": pol.name, "rules": pol.rules, "revision": next_rev}


@router.get("/policies/{ident}/revisions", tags=["policies"])
def list_policy_revisions(ident: str, db: Session = Depends(get_db), auth: dict = Depends(get_auth)):
    require_role(auth, allowed=READ_ROLES)
    pol = _get_policy(db, tenant_uuid(auth), ident)
    rows = db.execute(
        select(models.PolicyRevision).where(models.PolicyRevision.policy_id == pol.id)
        .order_by(models.PolicyRevision.revision.desc())
    ).scalars().all()
    return [{"revision": r.revision, "rules": r.rules, "actor": r.actor,
             "created_at": iso(r.created_at)} for r in rows]


@router.post("/policies/{ident}/test", tags=["policies"])
def test_policy(ident: str, body: PolicySimulationIn, db: Session = Depends(get_db), auth: dict = Depends(get_auth)):
    """Dry-run policy rules against hypothetical deviations/detections."""
    require_role(auth, allowed=READ_ROLES)
    pol = _get_policy(db, tenant_uuid(auth), ident)
    rules = effective_rules(pol.rules)
    # optional overrides to test a candidate rule set without saving it
    if body.deviations and isinstance(body.deviations[0], dict):
        for d in body.deviations:
            if "severity" not in d:
                raise HTTPException(status_code=422, detail="each deviation needs a severity")
            if d["severity"] not in ("info", "low", "medium", "high", "critical"):
                raise HTTPException(status_code=422, detail=f"invalid severity {d['severity']}")
    return simulate_policy(rules, deviations=body.deviations, detections=body.detections,
                           has_baseline=body.has_baseline, has_steps=body.has_steps)


# --- auth management ---------------------------------------------------------------------------


@router.post("/auth/keys", tags=["auth"])
def create_api_key(body: ApiKeyCreateIn, request: Request, db: Session = Depends(get_db), auth: dict = Depends(get_auth)):
    require_role(auth, minimum=Role.ADMIN)
    tenant_id = tenant_uuid(auth)
    tenant = db.get(models.Tenant, tenant_id)
    active_keys = int(db.execute(
        select(func.count()).select_from(models.ApiKey).where(
            models.ApiKey.tenant_id == tenant_id,
            models.ApiKey.revoked_at.is_(None),
            (models.ApiKey.expires_at.is_(None)) | (models.ApiKey.expires_at > models.utcnow()),
        )
    ).scalar_one() or 0)
    cap_error = entitlements.check_limit(tenant, "api_keys_max", active_keys + 1)
    if cap_error:
        raise HTTPException(status_code=402, detail=cap_error)
    raw = generate_api_key()
    expires_at = None
    if body.expires_in_days:
        expires_at = datetime.now(timezone.utc) + timedelta(days=body.expires_in_days)
    row = models.ApiKey(
        tenant_id=tenant_id, name=body.name, key_hash=hash_api_key(raw),
        prefix=key_prefix(raw), role=Role(body.role), description=body.description,
        expires_at=expires_at,
    )
    db.add(row)
    db.flush()
    audit_record(db, auth, "auth.key.create", "api_key", str(row.id),
                 {"name": body.name, "role": body.role, "expires_in_days": body.expires_in_days})
    return {"id": str(row.id), "key": raw, "prefix": row.prefix, "role": body.role,
            "expires_at": iso(expires_at),
            "note": "store this key now; it is not retrievable later"}


@router.post("/auth/verify", tags=["auth"])
def verify_key(db: Session = Depends(get_db), auth: dict = Depends(get_auth)):
    return {"tenant_id": str(auth["tenant_id"]), "role": auth["role"].value,
            "key_name": auth["key_name"]}


# --- overview -------------------------------------------------------------------------------------


@router.get("/overview", tags=["overview"])
def overview(db: Session = Depends(get_db), auth: dict = Depends(get_auth)):
    require_role(auth, allowed=READ_ROLES)
    tenant_id = tenant_uuid(auth)
    exec_rows = db.execute(
        select(models.Execution.trust_state, func.count())
        .where(models.Execution.tenant_id == tenant_id)
        .group_by(models.Execution.trust_state)
    ).all()
    by_state = {(st.value if hasattr(st, "value") else str(st)): int(n) for st, n in exec_rows}
    executions_total = sum(by_state.values())

    comp_rows = db.execute(
        select(models.Component.trust_state, func.count())
        .where(models.Component.tenant_id == tenant_id)
        .group_by(models.Component.trust_state)
    ).all()
    comp_by_state = {(st.value if hasattr(st, "value") else str(st)): int(n) for st, n in comp_rows}
    components_total = sum(comp_by_state.values())

    incidents = db.execute(
        select(models.Incident).where(models.Incident.tenant_id == tenant_id,
                                      models.Incident.status != IncidentStatus.RESOLVED)
        .order_by(models.Incident.created_at.desc()).limit(20)
    ).scalars().all()
    ievents = db.execute(
        select(models.IntegrityEvent).where(models.IntegrityEvent.tenant_id == tenant_id)
        .order_by(models.IntegrityEvent.created_at.desc()).limit(10)
    ).scalars().all()
    det_rows = db.execute(
        select(models.Detection.severity, func.count())
        .where(models.Detection.tenant_id == tenant_id,
               models.Detection.status == "open")
        .group_by(models.Detection.severity)
    ).all()
    open_detections = sum(int(n) for _s, n in det_rows)
    recent_detections = db.execute(
        select(models.Detection).where(models.Detection.tenant_id == tenant_id)
        .order_by(models.Detection.created_at.desc()).limit(5)
    ).scalars().all()
    return {
        "executions_total": executions_total,
        "executions_by_trust_state": by_state,
        "components_total": components_total,
        "components_by_trust_state": comp_by_state,
        "open_incidents": [incident_dict(i) for i in incidents],
        "recent_integrity_events": [integrity_event_dict(e) for e in ievents],
        "open_detections": open_detections,
        "detections_by_severity_open": {(s.value if hasattr(s, "value") else str(s)): int(n) for s, n in det_rows},
        "recent_detections": [{
            "id": str(d.id), "rule_id": d.rule_id, "category": d.category, "title": d.title,
            "severity": d.severity.value, "confidence": d.confidence, "basis": d.basis.value,
            "status": d.status.value, "created_at": iso(d.created_at),
        } for d in recent_detections],
    }


# --- audit -----------------------------------------------------------------------------------------


@router.get("/audit", tags=["audit"])
def list_audit(limit: int = 100, db: Session = Depends(get_db), auth: dict = Depends(get_auth)):
    require_role(auth, minimum=Role.ADMIN)
    rows = db.execute(
        select(models.AuditLog).where(models.AuditLog.tenant_id == tenant_uuid(auth))
        .order_by(models.AuditLog.created_at.desc()).limit(max(0, min(limit, 500)))
    ).scalars().all()
    return [{"id": str(a.id), "actor": a.actor, "action": a.action, "object_kind": a.object_kind,
             "object_id": a.object_id, "detail": a.detail, "created_at": iso(a.created_at),
             "chain_seq": a.chain_seq, "entry_hash": a.entry_hash}
            for a in rows]
