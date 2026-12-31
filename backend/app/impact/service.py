"""Blast-radius and causal-graph traversal.

Semantics (kept explicit so the product never overclaims):
- A **STEP** edge (execution -> component) is an *observed causal edge* recorded
  at ingestion: confidence 1.0.
- A **PRODUCED** edge (execution -> output) is observed: confidence 1.0.
- A **DEPENDS_ON** edge (component -> component) is *declared self-report* by the
  instrumented app or SDK: confidence 0.8 per hop (multiplied along the path).

Exposure classification when a component is flagged:
- `confirmed`: the execution directly used the flagged component (observed edge)
  while it was COMPROMISED, or an execution step's observed digest differed from
  the pinned digest for that component.
- `possible`: the execution used a component that transitively depends on the
  flagged component (declared-dependency hop) — lower confidence.

Temporal exposure window = [min(started_at), max(finished_at)] over affected
executions, optionally constrained by `since`/`until`.
"""

from __future__ import annotations

import uuid
from collections import deque
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.domain import models
from backend.app.domain.enums import EdgeKind, NodeKind, TrustState

HOP_CONFIDENCE = {
    EdgeKind.STEP.value: 1.0,
    EdgeKind.PRODUCED.value: 1.0,
    EdgeKind.DEPENDS_ON.value: 0.8,
}


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None


def _node_str(kind: str, node_id: uuid.UUID | str) -> str:
    return f"{kind}:{node_id}"


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _edge_adjacency(session: Session, tenant_id: uuid.UUID, kind: str, node_id: uuid.UUID,
                    direction: str, depth_max: int = 6) -> dict:
    """BFS over tenant edges. Returns node path info + touched edges."""
    frontier = {(kind, node_id)}
    visited = {(kind, node_id)}
    nodes: dict[str, dict] = {}
    edges_out: dict[str, dict] = {}
    queue = deque([(kind, node_id, 0, 1.0)])

    while queue:
        cur_kind, cur_id, depth, conf = queue.popleft()
        if depth >= depth_max:
            continue
        if direction == "forward":
            rows = session.execute(
                select(models.Edge).where(
                    models.Edge.tenant_id == tenant_id,
                    models.Edge.src_kind == cur_kind,
                    models.Edge.src_id == cur_id,
                )
            ).scalars().all()
            next_side = "dst"
        else:
            rows = session.execute(
                select(models.Edge).where(
                    models.Edge.tenant_id == tenant_id,
                    models.Edge.dst_kind == cur_kind,
                    models.Edge.dst_id == cur_id,
                )
            ).scalars().all()
            next_side = "src"
        for e in rows:
            nk = e.dst_kind if next_side == "dst" else e.src_kind
            nid = e.dst_id if next_side == "dst" else e.src_id
            hop_conf = HOP_CONFIDENCE.get(e.kind.value, 0.5)
            new_conf = round(conf * hop_conf, 4)
            ek = _node_str(e.kind.value, e.id)
            edges_out[ek] = {
                "id": str(e.id), "src": _node_str(e.src_kind.value, e.src_id),
                "dst": _node_str(e.dst_kind.value, e.dst_id),
                "kind": e.kind.value, "seq": e.seq, "expected": e.expected,
                "execution_id": str(e.execution_id) if e.execution_id else None,
                "ts": _iso(e.ts),
            }
            key = _node_str(nk.value, nid)
            existing = nodes.get(key)
            if existing is None or new_conf > existing["confidence"]:
                nodes[key] = {
                    "id": key, "kind": nk.value, "node_id": str(nid),
                    "depth": depth + 1, "confidence": new_conf,
                    "basis": "observed_causal_edge" if e.kind != EdgeKind.DEPENDS_ON else "declared_dependency",
                    "via": _node_str(cur_kind, cur_id),
                }
            if (nk, nid) not in visited:
                visited.add((nk, nid))
                queue.append((nk, nid, depth + 1, new_conf))
    return {"nodes": list(nodes.values()), "edges": list(edges_out.values())}


def _annotate_nodes(session: Session, tenant_id: uuid.UUID, node_list: list[dict]) -> list[dict]:
    comp_ids, exec_ids, out_ids = [], [], []
    for n in node_list:
        try:
            uid = uuid.UUID(n["node_id"])
        except ValueError:
            continue
        if n["kind"] == NodeKind.COMPONENT.value:
            comp_ids.append(uid)
        elif n["kind"] == NodeKind.EXECUTION.value:
            exec_ids.append(uid)
        elif n["kind"] == NodeKind.OUTPUT.value:
            out_ids.append(uid)
    comps = {str(c.id): c for c in session.execute(
        select(models.Component).where(models.Component.tenant_id == tenant_id,
                                       models.Component.id.in_(comp_ids or [uuid.uuid4()]))
    ).scalars().all()}
    execs = {str(e.id): e for e in session.execute(
        select(models.Execution).where(models.Execution.tenant_id == tenant_id,
                                        models.Execution.id.in_(exec_ids or [uuid.uuid4()]))
    ).scalars().all()}
    outs = {str(o.id): o for o in session.execute(
        select(models.Output).where(models.Output.tenant_id == tenant_id,
                                     models.Output.id.in_(out_ids or [uuid.uuid4()]))
    ).scalars().all()}
    for n in node_list:
        if n["kind"] == "component" and n["node_id"] in comps:
            c = comps[n["node_id"]]
            n.update({"label": c.name, "component_kind": c.kind.value,
                      "version": c.version, "trust_state": c.trust_state.value})
        elif n["kind"] == "execution" and n["node_id"] in execs:
            e = execs[n["node_id"]]
            n.update({"label": e.external_id, "trust_state": e.trust_state.value,
                      "agent_ref": e.agent_ref, "started_at": _iso(e.started_at)})
        elif n["kind"] == "output" and n["node_id"] in outs:
            o = outs[n["node_id"]]
            n.update({"label": o.external_id, "trust_state": o.trust_state.value,
                      "quarantined": o.quarantined, "digest": o.digest})
    return node_list


def traverse(session: Session, tenant_id: uuid.UUID, kind: str, node_id: uuid.UUID,
             direction: str = "forward", max_depth: int = 6) -> dict:
    """Generic provenance traversal. direction: 'forward' (what depends on this)
    or 'backward' (what influenced this)."""
    if direction not in ("forward", "backward"):
        raise ValueError("direction must be forward or backward")
    adj = _edge_adjacency(session, tenant_id, kind, node_id, direction, max_depth)
    root = _annotate_nodes(session, tenant_id, [{
        "id": _node_str(kind, node_id), "kind": kind, "node_id": str(node_id), "depth": 0,
        "confidence": 1.0, "basis": "root", "via": None,
    }])
    nodes = root + _annotate_nodes(session, tenant_id, adj["nodes"])
    return {"root": root[0], "direction": direction, "max_depth": max_depth,
            "nodes": nodes, "edges": adj["edges"]}


def execution_lineage(session: Session, tenant_id: uuid.UUID, execution: models.Execution) -> dict:
    """Reverse provenance for one execution: what contributed to it."""
    steps = sorted(execution.steps or [], key=lambda s: s.get("seq", 0))
    baseline = session.get(models.Baseline, execution.baseline_id) if execution.baseline_id else None
    components = []
    for s in steps:
        comp = None
        if s.get("component_id"):
            try:
                comp = session.get(models.Component, uuid.UUID(s["component_id"]))
            except ValueError:
                comp = None
        components.append({
            "seq": s.get("seq"), "kind": s.get("kind"), "target": s.get("target"),
            "digest": s.get("digest"), "version": s.get("version"),
            "component_id": s.get("component_id"),
            "trust_state": comp.trust_state.value if comp else TrustState.UNKNOWN.value,
            "digest_expected": comp.digest_expected if comp else None,
            "digest_observed": comp.digest_observed if comp else None,
            "meta": s.get("meta") or {},
        })
    outputs = session.execute(
        select(models.Output).where(models.Output.tenant_id == tenant_id,
                                     models.Output.execution_id == execution.id)
    ).scalars().all()
    decisions = session.execute(
        select(models.TrustDecision).where(
            models.TrustDecision.tenant_id == tenant_id,
            models.TrustDecision.subject_kind == NodeKind.EXECUTION,
            models.TrustDecision.subject_id == execution.id,
        ).order_by(models.TrustDecision.created_at.asc())
    ).scalars().all()
    baseline_view = None
    if baseline is not None:
        baseline_view = {"id": str(baseline.id), "agent_ref": baseline.agent_ref,
                         "mode": baseline.mode.value, "environment": baseline.environment,
                         "doc": baseline.doc}
    return {
        "execution": {
            "id": str(execution.id), "external_id": execution.external_id,
            "agent_ref": execution.agent_ref, "agent_version": execution.agent_version,
            "status": execution.status.value, "trust_state": execution.trust_state.value,
            "fingerprint": execution.fingerprint,
            "started_at": _iso(execution.started_at), "finished_at": _iso(execution.finished_at),
            "environment": execution.environment, "project": execution.project,
            "trace_id": execution.trace_id, "parent_external_id": execution.parent_external_id,
            "prompt_hashes": (execution.meta or {}).get("prompt_hashes", {}),
        },
        "components": components,
        "outputs": [{"id": str(o.id), "external_id": o.external_id, "digest": o.digest,
                     "trust_state": o.trust_state.value, "quarantined": o.quarantined} for o in outputs],
        "baseline": baseline_view,
        "trust_decisions": [{"state": d.state.value, "reason": d.reason,
                             "evidence": d.evidence, "decided_by": d.decided_by,
                             "created_at": _iso(d.created_at)} for d in decisions],
    }


# --- blast radius -------------------------------------------------------------


_REMEDIATION: dict[str, list[str]] = {
    "model": [
        "Roll back the model/model artifact to the approved version and re-pin its digest.",
        "Re-execute affected workloads (rerun_of) and re-certify outputs.",
        "Review provider-side key/endpoint configuration for unauthorised changes.",
    ],
    "model_artifact": [
        "Restore the artifact from the trusted registry and verify its digest before re-use.",
        "Re-execute affected workloads and re-certify outputs.",
    ],
    "dataset": [
        "Quarantine the dataset version and restore from the last verified snapshot.",
        "Re-index derived corpora and review outputs produced from the poisoned data.",
    ],
    "corpus": [
        "Quarantine the corpus/index and restore from the last verified snapshot.",
        "Re-run retrieval-dependent executions; treat their outputs as untrusted.",
    ],
    "document": [
        "Remove or re-verify the document; re-index and check retrieval logs for its use.",
    ],
    "tool": [
        "Disable the tool integration and rotate its credentials.",
        "Review tool call arguments (metadata) for the exposure window.",
        "Re-execute affected workloads after restoring the verified tool digest.",
    ],
    "mcp_server": [
        "Disconnect the MCP server from all agents; rotate its credentials and transport tokens.",
        "Audit tool calls made through the server during the exposure window.",
        "Restore the verified server build, re-attest its digest, then re-run affected workloads.",
    ],
    "package": [
        "Pin the dependency back to the approved version/digest and rebuild.",
        "Rotate build/release credentials if the substitution indicates supply-chain compromise.",
    ],
    "dependency": [
        "Pin the dependency back to the approved version/digest and rebuild.",
        "Review transitive dependencies for the same substitution.",
    ],
    "runtime": [
        "Rebuild the runtime from the verified image; rotate credentials reachable from it.",
    ],
    "image": [
        "Redeploy from the verified container image digest; rotate credentials reachable from it.",
    ],
    "container": [
        "Redeploy from the verified container image digest; rotate credentials reachable from it.",
    ],
    "api": [
        "Disable or re-point the API integration; rotate its keys and review calls in the window.",
    ],
    "embedding_model": [
        "Restore the approved embedding model; re-index vectors produced by the changed model.",
    ],
    "agent": [
        "Suspend the agent version, review its configuration, and re-run affected workloads.",
    ],
}


def _remediation_for(kind: str) -> list[str]:
    return list(_REMEDIATION.get(kind, [
        "Contain the component, restore the verified version/digest, and re-execute affected workloads.",
        "Review outputs produced during the exposure window before re-certifying them.",
    ]))


def blast_radius(session: Session, tenant_id: uuid.UUID, component: models.Component,
                 since: datetime | None = None, until: datetime | None = None) -> dict:
    """Full impact analysis for a flagged component on persisted data."""
    now = models.utcnow()
    compromised = component.trust_state == TrustState.COMPROMISED

    # 1. direct executions (observed STEP edges)
    stmt = (
        select(models.Execution)
        .join(models.Edge, models.Edge.src_id == models.Execution.id)
        .where(
            models.Edge.tenant_id == tenant_id,
            models.Edge.src_kind == NodeKind.EXECUTION,
            models.Edge.dst_kind == NodeKind.COMPONENT,
            models.Edge.dst_id == component.id,
            models.Edge.kind == EdgeKind.STEP,
        )
    )
    if since is not None:
        stmt = stmt.where(models.Edge.ts >= since)
    if until is not None:
        stmt = stmt.where(models.Edge.ts <= until)
    direct_execs = {e.id: e for e in session.execute(stmt).scalars().all()}

    # 2. components that transitively depend on this component (declared DEPENDS_ON,
    #    reverse traversal: source depends_on target)
    dependent_components: dict[str, dict] = {}
    frontier = [(component.id, 0)]
    seen = {component.id}
    while frontier:
        cur_id, depth = frontier.pop(0)
        if depth >= 5:
            continue
        parents = session.execute(
            select(models.Edge, models.Component)
            .join(models.Component, models.Component.id == models.Edge.src_id)
            .where(
                models.Edge.tenant_id == tenant_id,
                models.Edge.src_kind == NodeKind.COMPONENT,
                models.Edge.dst_kind == NodeKind.COMPONENT,
                models.Edge.dst_id == cur_id,
                models.Edge.kind == EdgeKind.DEPENDS_ON,
            )
        ).all()
        for _edge, dep in parents:
            if dep.id in seen:
                continue
            seen.add(dep.id)
            confidence = round(0.8 ** (depth + 1), 4)
            dependent_components[str(dep.id)] = {
                "component_id": str(dep.id), "kind": dep.kind.value, "name": dep.name,
                "hops": depth + 1, "confidence": confidence,
                "trust_state": dep.trust_state.value,
            }
            frontier.append((dep.id, depth + 1))

    # 3. executions that used dependent components -> possible exposure
    possible_execs: dict[uuid.UUID, dict] = {}
    dep_ids = [uuid.UUID(k) for k in dependent_components]
    if dep_ids:
        pstmt = (
            select(models.Execution, models.Edge)
            .join(models.Edge, models.Edge.src_id == models.Execution.id)
            .where(
                models.Edge.tenant_id == tenant_id,
                models.Edge.src_kind == NodeKind.EXECUTION,
                models.Edge.dst_kind == NodeKind.COMPONENT,
                models.Edge.dst_id.in_(dep_ids),
                models.Edge.kind == EdgeKind.STEP,
            )
        )
        if since is not None:
            pstmt = pstmt.where(models.Edge.ts >= since)
        if until is not None:
            pstmt = pstmt.where(models.Edge.ts <= until)
        for ex, edge in session.execute(pstmt).all():
            if ex.id in direct_execs or ex.id in possible_execs:
                continue
            dep = dependent_components.get(str(edge.dst_id), {})
            possible_execs[ex.id] = {"via_component": dep.get("name"),
                                     "via_component_id": str(edge.dst_id),
                                     "confidence": dep.get("confidence", 0.5),
                                     "hops": dep.get("hops", 1)}

    def _classified_executions() -> list[dict]:
        view: list[dict] = []
        for ex in direct_execs.values():
            confirmed = False
            reason_bits = []
            if compromised:
                confirmed = True
                reason_bits.append("component marked COMPROMISED and directly used (observed edge)")
            # digest evidence: any step for this component with digest != pinned expected
            if component.digest_expected:
                for s in ex.steps or []:
                    if s.get("target") == component.name and s.get("digest") and s["digest"] != component.digest_expected:
                        confirmed = True
                        reason_bits.append("observed step digest differs from pinned digest")
                        break
            view.append({
                "execution_id": str(ex.id), "external_id": ex.external_id,
                "agent_ref": ex.agent_ref, "trust_state": ex.trust_state.value,
                "started_at": _iso(ex.started_at), "finished_at": _iso(ex.finished_at),
                "exposure": "confirmed" if confirmed else "possible",
                "confidence": 1.0 if confirmed else 0.7,
                "basis": "; ".join(reason_bits) or "observed use of flagged component",
            })
        for ex_id, meta in possible_execs.items():
            ex = session.get(models.Execution, ex_id)
            if ex is None:
                continue
            view.append({
                "execution_id": str(ex.id), "external_id": ex.external_id,
                "agent_ref": ex.agent_ref, "trust_state": ex.trust_state.value,
                "started_at": _iso(ex.started_at), "finished_at": _iso(ex.finished_at),
                "exposure": "possible",
                "confidence": meta["confidence"],
                "basis": f"used '{meta['via_component']}' which depends on the flagged component "
                         f"({meta['hops']} declared-dependency hop(s))",
            })
        return view

    exec_view = _classified_executions()
    exec_ids = [uuid.UUID(e["execution_id"]) for e in exec_view]

    outputs_view: list[dict] = []
    certs_view: list[dict] = []
    users: set[str] = set()
    if exec_ids:
        outs = session.execute(
            select(models.Output).where(models.Output.tenant_id == tenant_id,
                                         models.Output.execution_id.in_(exec_ids))
        ).scalars().all()
        by_exec_exposure = {e["execution_id"]: e["exposure"] for e in exec_view}
        for o in outs:
            outputs_view.append({
                "output_id": str(o.id), "external_id": o.external_id,
                "execution_id": str(o.execution_id), "digest": o.digest,
                "trust_state": o.trust_state.value, "quarantined": o.quarantined,
                "exposure": by_exec_exposure.get(str(o.execution_id), "possible"),
            })
        certs = session.execute(
            select(models.Certificate).where(models.Certificate.tenant_id == tenant_id,
                                              models.Certificate.execution_id.in_(exec_ids))
        ).scalars().all()
        for c in certs:
            certs_view.append({"serial": c.serial, "status": c.status.value,
                               "execution_id": str(c.execution_id), "key_id": c.key_id,
                               "revoked_reason": c.revoked_reason,
                               "issued_at": _iso(c.issued_at)})
        for ex in session.execute(
            select(models.Execution).where(models.Execution.id.in_(exec_ids))
        ).scalars().all():
            meta = ex.meta or {}
            for k in ("user", "user_id", "user_ref", "user_id_hash", "caller"):
                v = meta.get(k)
                if isinstance(v, str) and v:
                    users.add(v)

    # temporal exposure window
    starts = [e.started_at for e in list(direct_execs.values()) + [
        session.get(models.Execution, i) for i in possible_execs.keys()]
        if e is not None and e.started_at is not None]
    finishes = [e.finished_at or e.started_at for e in list(direct_execs.values()) + [
        session.get(models.Execution, i) for i in possible_execs.keys()]
        if e is not None and (e.finished_at or e.started_at) is not None]
    window = {
        "first_exposure": _iso(min(starts)) if starts else None,
        "last_exposure": _iso(max(finishes)) if finishes else None,
        "component_state_updated_at": _iso(component.state_updated_at),
        "filter_since": _iso(since), "filter_until": _iso(until),
    }

    confirmed_execs = [e for e in exec_view if e["exposure"] == "confirmed"]
    possible_only = [e for e in exec_view if e["exposure"] == "possible"]
    report_bits = [
        f"Component {component.kind.value} '{component.name}' is {component.trust_state.value}.",
        f"{len(confirmed_execs)} execution(s) confirmed exposed; {len(possible_only)} possible "
        "exposure(s) via declared dependencies.",
        f"{len(outputs_view)} output(s) produced by affected executions; "
        f"{sum(1 for c in certs_view if c['status'] == 'ACTIVE')} active certificate(s) remain.",
    ]
    if dependent_components:
        report_bits.append(
            f"Dependent components (declared): {', '.join(d['name'] for d in dependent_components.values())}.")
    report_bits.append("Possible exposure is inferred from declared dependency edges and is "
                       "not proof of influence; confirm before acting.")

    return {
        "component": {
            "id": str(component.id), "kind": component.kind.value, "name": component.name,
            "version": component.version, "trust_state": component.trust_state.value,
            "digest_expected": component.digest_expected, "digest_observed": component.digest_observed,
            "state_reason": component.state_reason,
        },
        "generated_at": _iso(now),
        "exposure_window": window,
        "executions": exec_view,
        "confirmed_executions": len(confirmed_execs),
        "possible_executions": len(possible_only),
        "dependent_components": list(dependent_components.values()),
        "outputs": outputs_view,
        "certificates": certs_view,
        "affected_users": sorted(users),
        "remediation": _remediation_for(component.kind.value),
        "report": "\n".join(report_bits),
        "limitations": [
            "Correlation/dependency is derived from recorded telemetry and declared dependency edges.",
            "A compromised client host can withhold or fabricate telemetry; see the threat model.",
        ],
    }
