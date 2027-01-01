"""Compliance reporting, AI-component inventory and ML-BOM export.

Everything here is computed from stored tenant-scoped rows. Reports are
**self-attested** summaries of the tenant's own AegisTrace data — they are not a
certification, and the disclaimer is part of every report.
"""

from __future__ import annotations

import csv
import io
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.core import usage as usage_service
from backend.app.core.config import get_settings
from backend.app.domain import models
from backend.app.domain.enums import (
    ComponentKind,
    DetectionStatus,
    IncidentStatus,
    KeyStatus,
)
from backend.app.evidence import chain as chain_service

DISCLAIMER = (
    "Self-attested operational report generated from this tenant's stored AegisTrace "
    "telemetry. It is not a compliance certification, audit opinion or legal advice."
)

CYCLONEDX_COMPONENT_TYPES = {
    ComponentKind.MODEL: "machine-learning-model",
    ComponentKind.MODEL_ARTIFACT: "machine-learning-model",
    ComponentKind.EMBEDDING_MODEL: "machine-learning-model",
    ComponentKind.MCP_SERVER: "application",
    ComponentKind.TOOL: "application",
    ComponentKind.AGENT: "application",
    ComponentKind.VECTOR_INDEX: "application",
    ComponentKind.EXTERNAL_SERVICE: "service",
    ComponentKind.API: "service",
    ComponentKind.DATASET: "data",
    ComponentKind.DATASET_VERSION: "data",
    ComponentKind.DOCUMENT: "data",
    ComponentKind.CORPUS: "data",
    ComponentKind.PROMPT: "data",
    ComponentKind.SYSTEM_PROMPT: "data",
    ComponentKind.PACKAGE: "library",
    ComponentKind.DEPENDENCY: "library",
    ComponentKind.RUNTIME: "platform",
    ComponentKind.CONTAINER: "container",
    ComponentKind.IMAGE: "container",
}


def _window(days: int) -> tuple[datetime, datetime]:
    days = max(1, min(int(days), 366))
    now = datetime.now(timezone.utc)
    return now - timedelta(days=days), now


def _count(db: Session, stmt) -> int:
    return int(db.execute(stmt).scalar_one() or 0)


def compliance_report(db: Session, tenant: models.Tenant, days: int = 30) -> dict:
    tenant_id = tenant.id
    start, end = _window(days)
    settings = get_settings()
    usage = usage_service.usage_summary(db, tenant_id, days=days)

    # executions in window: totals by trust state
    exec_rows = db.execute(
        select(models.Execution.trust_state, func.count())
        .where(models.Execution.tenant_id == tenant_id,
               models.Execution.started_at >= start, models.Execution.started_at <= end)
        .group_by(models.Execution.trust_state)
    ).all()
    executions_by_state = {state.value: int(n) for state, n in exec_rows}
    executions_total = sum(executions_by_state.values())

    det_rows = db.execute(
        select(models.Detection.severity, func.count())
        .where(models.Detection.tenant_id == tenant_id,
               models.Detection.created_at >= start, models.Detection.created_at <= end)
        .group_by(models.Detection.severity)
    ).all()
    det_status_rows = db.execute(
        select(models.Detection.status, func.count())
        .where(models.Detection.tenant_id == tenant_id,
               models.Detection.created_at >= start, models.Detection.created_at <= end)
        .group_by(models.Detection.status)
    ).all()
    detections = {
        "total": sum(int(n) for _, n in det_rows),
        "by_severity": {sev.value: int(n) for sev, n in det_rows},
        "by_status": {st.value: int(n) for st, n in det_status_rows},
        "false_positives": int(next((n for st, n in det_status_rows
                                     if st == DetectionStatus.FALSE_POSITIVE), 0)),
    }

    inc_rows = db.execute(
        select(models.Incident.status, func.count())
        .where(models.Incident.tenant_id == tenant_id)
        .group_by(models.Incident.status)
    ).all()
    incidents = {
        "total": sum(int(n) for _, n in inc_rows),
        "by_status": {st.value: int(n) for st, n in inc_rows},
        "open": sum(int(n) for st, n in inc_rows if st != IncidentStatus.RESOLVED),
    }

    cert_total = _count(db, select(func.count()).select_from(models.Certificate)
                        .where(models.Certificate.tenant_id == tenant_id))
    cert_rows = db.execute(
        select(models.Certificate.status, func.count())
        .where(models.Certificate.tenant_id == tenant_id)
        .group_by(models.Certificate.status)
    ).all()
    certificates = {
        "total": cert_total,
        "by_status": {st.value: int(n) for st, n in cert_rows},
        "issued_in_window": _count(db, select(func.count()).select_from(models.Certificate)
                                   .where(models.Certificate.tenant_id == tenant_id,
                                          models.Certificate.issued_at >= start)),
    }

    key_rows = db.execute(select(models.SigningKey)).scalars().all()
    signing_keys = {
        "active": sum(1 for k in key_rows if k.status == KeyStatus.ACTIVE),
        "retired": sum(1 for k in key_rows if k.status == KeyStatus.RETIRED),
        "revoked": sum(1 for k in key_rows if k.status == KeyStatus.REVOKED),
        "registry": [{"key_id": k.key_id, "status": k.status.value,
                      "created_at": k.created_at.isoformat() if k.created_at else None}
                     for k in key_rows],
    }

    chains = chain_service.verify_all_chains(db, tenant_id)

    audit_actions = db.execute(
        select(models.AuditLog.action, func.count())
        .where(models.AuditLog.tenant_id == tenant_id, models.AuditLog.created_at >= start)
        .group_by(models.AuditLog.action)
    ).all()

    investigations_open = _count(
        db, select(func.count()).select_from(models.Investigation)
        .where(models.Investigation.tenant_id == tenant_id,
               models.Investigation.resolved_at.is_(None)))

    return {
        "report_type": "aegistrace.compliance.v1",
        "generated_at": end.isoformat(),
        "period": {"days": days, "from": start.isoformat(), "to": end.isoformat()},
        "tenant": {"id": str(tenant.id), "name": tenant.name, "plan": tenant.plan},
        "usage_totals": usage.get("totals", {}),
        "executions": {"total": executions_total, "by_trust_state": executions_by_state},
        "detections": detections,
        "incidents": incidents,
        "investigations_open": investigations_open,
        "certificates": certificates,
        "signing_keys": signing_keys,
        "chain_verification": {
            "valid": chains.get("valid"),
            "raw_events": {"valid": chains["raw_events"].get("valid"),
                           "checked": chains["raw_events"].get("checked"),
                           "head_seq": chains["raw_events"].get("head_seq"),
                           "floor_seq": chains["raw_events"].get("floor_seq")},
            "audit_log": {"valid": chains["audit_log"].get("valid"),
                          "checked": chains["audit_log"].get("checked")},
        },
        "audit_actions": {a: int(n) for a, n in audit_actions},
        "capabilities": {
            "content_capture": "enabled by tenant opt-in" if (tenant.settings or {}).get("allow_content")
            else "disabled (hash-only)",
            "retention_days": (tenant.settings or {}).get("retention_days") or settings.retention_days,
            "evidence_export": True,
            "offline_verification": "aegistrace-verify bundle|certificate|dsse",
        },
        "limitations": [
            "Telemetry is self-reported by instrumented applications; a compromised client "
            "host can fabricate plausible events (server-side expected-state checks raise the bar).",
            "Detection findings with basis=inferred are heuristic leads, not proof.",
            "Hash-chain integrity assumes the tenant chain head is not rewritten together with rows.",
        ],
        "disclaimer": DISCLAIMER,
    }


def compliance_report_markdown(report: dict) -> str:
    def table(d: dict) -> str:
        if not d:
            return "_none_\n"
        return "\n".join(f"| {k} | {v} |" for k, v in sorted(d.items())) + "\n"

    lines = [
        f"# AegisTrace Compliance Report — {report['tenant']['name']}",
        "",
        f"- Generated: {report['generated_at']}",
        f"- Period: last {report['period']['days']} days "
        f"({report['period']['from']} â†’ {report['period']['to']})",
        f"- Plan: {report['tenant']['plan']}",
        "",
        "## Usage totals",
        "",
        "| metric | count |",
        "|---|---|",
        table(report["usage_totals"]),
        "## Executions",
        "",
        f"Total: **{report['executions']['total']}**",
        "",
        "| trust state | count |",
        "|---|---|",
        table(report["executions"]["by_trust_state"]),
        "## Runtime detections",
        "",
        f"Total: **{report['detections']['total']}** "
        f"(false positives marked: {report['detections']['false_positives']})",
        "",
        "| severity | count |",
        "|---|---|",
        table(report["detections"]["by_severity"]),
        "| status | count |",
        "|---|---|",
        table(report["detections"]["by_status"]),
        "## Incidents & investigations",
        "",
        f"- Incidents total: {report['incidents']['total']} "
        f"(open: {report['incidents']['open']})",
        f"- Open investigations: {report['investigations_open']}",
        f"- Incidents by status: {report['incidents']['by_status']}",
        "",
        "## Certificates & signing keys",
        "",
        f"- Certificates: {report['certificates']['total']} "
        f"(issued in period: {report['certificates']['issued_in_window']}); "
        f"by status: {report['certificates']['by_status']}",
        f"- Signing keys: active={report['signing_keys']['active']}, "
        f"retired={report['signing_keys']['retired']}, revoked={report['signing_keys']['revoked']}",
        "",
        "## Integrity verification (at generation time)",
        "",
        f"- Raw-event hash chain valid: **{report['chain_verification']['raw_events']['valid']}** "
        f"(checked {report['chain_verification']['raw_events']['checked']}, "
        f"head seq {report['chain_verification']['raw_events']['head_seq']})",
        f"- Audit hash chain valid: **{report['chain_verification']['audit_log']['valid']}** "
        f"(checked {report['chain_verification']['audit_log']['checked']})",
        "",
        "## Capabilities & limitations",
        "",
        f"- Content capture: {report['capabilities']['content_capture']}",
        f"- Retention: {report['capabilities']['retention_days']} days",
        f"- Offline verification: `{report['capabilities']['offline_verification']}`",
        "",
        "Limitations:",
        "",
        *[f"- {x}" for x in report["limitations"]],
        "",
        f"> {report['disclaimer']}",
        "",
    ]
    return "\n".join(lines)


def inventory(db: Session, tenant_id: uuid.UUID) -> list[dict]:
    rows = db.execute(
        select(models.Component).where(models.Component.tenant_id == tenant_id)
        .order_by(models.Component.kind.asc(), models.Component.name.asc())
    ).scalars().all()
    out = []
    for c in rows:
        out.append({
            "id": str(c.id), "kind": c.kind.value, "name": c.name, "version": c.version,
            "digest_expected": c.digest_expected, "digest_observed": c.digest_observed,
            "trust_state": c.trust_state.value, "state_reason": c.state_reason,
            "state_updated_at": c.state_updated_at.isoformat() if c.state_updated_at else None,
        })
    return out


def inventory_cyclonedx(db: Session, tenant: models.Tenant) -> dict:
    """CycloneDX 1.5 inventory export of AI components (an ML-BOM-style document)."""
    items = inventory(db, tenant.id)
    components = []
    for c in items:
        comp_version = c.get("version") or "unknown"
        name = c["name"]
        comp = {
            "type": CYCLONEDX_COMPONENT_TYPES.get(ComponentKind(c["kind"]), "application"),
            "bom-ref": f"{c['kind']}:{name}@{comp_version}",
            "name": name,
            "version": comp_version,
            "properties": [
                {"name": "aegistrace:kind", "value": c["kind"]},
                {"name": "aegistrace:trust_state", "value": c["trust_state"]},
                {"name": "aegistrace:digest_expected", "value": c.get("digest_expected") or ""},
                {"name": "aegistrace:digest_observed", "value": c.get("digest_observed") or ""},
            ],
        }
        # only emit type-safe hashes when a digest is a sha256: value
        for key in ("digest_expected", "digest_observed"):
            digest = c.get(key)
            if digest and digest.startswith("sha256:") and len(digest) == 71:
                comp.setdefault("hashes", []).append(
                    {"alg": "SHA-256", "content": digest.removeprefix("sha256:")})
        components.append(comp)
    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "version": 1,
        "metadata": {
            "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "tools": {"components": [{"type": "application", "name": "aegistrace-inventory",
                                      "version": "0.10.1"}]},
            "component": {"type": "application", "name": f"aegistrace-tenant:{tenant.name}",
                          "bom-ref": f"tenant:{tenant.id}"},
            "properties": [{"name": "aegistrace:tenant_id", "value": str(tenant.id)}],
        },
        "components": components,
    }


def usage_csv(db: Session, tenant_id: uuid.UUID, days: int = 30) -> str:
    summary = usage_service.usage_summary(db, tenant_id, days=days)
    buf = io.StringIO()
    writer = csv.writer(buf)
    counters = list(summary.get("totals", {}).keys())
    writer.writerow(["day", *counters])
    for row in summary.get("daily", []):
        writer.writerow([row.get("day"), *[row.get(c, 0) for c in counters]])
    return buf.getvalue()


def _iso_safe(value) -> str | None:
    if value is None:
        return None
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def projects_overview(db: Session, tenant_id: uuid.UUID) -> list[dict]:
    """Executions grouped by (project, environment): counts, trust breakdown, last seen."""
    rows = db.execute(
        select(models.Execution.project, models.Execution.environment,
               models.Execution.trust_state, func.count(), func.max(models.Execution.started_at))
        .where(models.Execution.tenant_id == tenant_id)
        .group_by(models.Execution.project, models.Execution.environment, models.Execution.trust_state)
    ).all()
    agg: dict[tuple[str, str], dict] = {}
    for project, environment, state, n, last in rows:
        key = (project or "", environment or "")
        cur = agg.setdefault(key, {
            "project": project, "environment": environment, "executions": 0,
            "by_trust_state": {}, "last_seen": None,
        })
        cur["executions"] += int(n)
        cur["by_trust_state"][state.value] = int(n)
        last_iso = _iso_safe(last)
        if last_iso and (cur["last_seen"] is None or last_iso > cur["last_seen"]):
            cur["last_seen"] = last_iso
    return sorted(agg.values(), key=lambda x: (-x["executions"], str(x["project"]), str(x["environment"])))
