"""Detection engine — builds the rule context, evaluates rules, stores findings.

Fail-safe: a rule that raises never breaks ingestion (error is logged and the
rule is skipped); detections are deduplicated by (rule, version, execution,
evidence) fingerprint so replayed finish events cannot duplicate alerts.
"""

from __future__ import annotations

import hashlib
import logging
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.core.crypto import canonical_json
from backend.app.detect.rules import RULES, RuleContext
from backend.app.domain import models
from backend.app.domain.enums import (
    DetectionBasis,
    DetectionStatus,
    ExecutionStatus,
    Severity,
)

logger = logging.getLogger("aegistrace.detect")
DETECTOR_VERSION = "1.0.0"


def detection_to_dict(d: models.Detection) -> dict:
    return {
        "id": str(d.id),
        "execution_id": str(d.execution_id) if d.execution_id else None,
        "rule_id": d.rule_id,
        "rule_version": d.rule_version,
        "category": d.category,
        "title": d.title,
        "description": d.description,
        "severity": d.severity.value,
        "confidence": d.confidence,
        "basis": d.basis.value,
        "evidence": d.evidence or {},
        "status": d.status.value,
        "feedback": d.feedback or {},
        "fingerprint": d.fingerprint,
        "created_at": d.created_at.isoformat() if d.created_at else None,
        "updated_at": d.updated_at.isoformat() if d.updated_at else None,
    }


def _prior_executions(session: Session, tenant_id: uuid.UUID, execution: models.Execution) -> list[models.Execution]:
    stmt = (
        select(models.Execution)
        .where(
            models.Execution.tenant_id == tenant_id,
            models.Execution.agent_ref == execution.agent_ref,
            models.Execution.id != execution.id,
            models.Execution.finished_at.is_not(None),
        )
        .order_by(models.Execution.started_at.desc())
        .limit(25)
    )
    return list(session.execute(stmt).scalars().all())


def _duplicate_runs(session: Session, tenant_id: uuid.UUID, execution: models.Execution) -> list[str]:
    if not execution.fingerprint:
        return []
    if (execution.meta or {}).get("rerun_of"):
        return []  # declared re-runs legitimately repeat a fingerprint
    rows = session.execute(
        select(models.Execution).where(
            models.Execution.tenant_id == tenant_id,
            models.Execution.agent_ref == execution.agent_ref,
            models.Execution.id != execution.id,
            models.Execution.fingerprint == execution.fingerprint,
            models.Execution.finished_at.is_not(None),
        ).limit(10)
    ).scalars().all()
    return [r.external_id for r in rows]


def build_context(session: Session, tenant_id: uuid.UUID, execution: models.Execution,
                  baseline_doc: dict | None) -> RuleContext:
    steps = sorted(execution.steps or [], key=lambda s: s.get("seq", 0))
    priors = _prior_executions(session, tenant_id, execution)

    prior_digests: dict[str, str] = {}
    prior_kinds: set[str] = set()
    prior_models: list[str] = []
    prior_retrieval: set[str] = set()
    prior_counts: list[int] = []
    prior_prompts: dict[str, str] = {}
    for p in priors:
        psteps = sorted(p.steps or [], key=lambda s: s.get("seq", 0))
        prior_counts.append(len(psteps))
        for s in psteps:
            if s.get("kind"):
                prior_kinds.add(s["kind"])
            target = s.get("target")
            if target and s.get("digest"):
                prior_digests.setdefault(target, s["digest"])
            if s.get("kind") == "model" and target and target not in prior_models:
                prior_models.append(target)
            if s.get("kind") == "retrieval" and target:
                prior_retrieval.add(target)
        for role, h in ((p.meta or {}).get("prompt_hashes") or {}).items():
            prior_prompts.setdefault(role, h)

    component_states: dict[str, str] = {}
    component_expected: dict[str, str | None] = {}
    ids = []
    for s in steps:
        cid = s.get("component_id")
        if cid:
            try:
                ids.append(uuid.UUID(cid))
            except (ValueError, TypeError):
                pass
    if ids:
        comps = session.execute(
            select(models.Component).where(
                models.Component.tenant_id == tenant_id, models.Component.id.in_(ids))
        ).scalars().all()
        for c in comps:
            component_states[str(c.id)] = c.trust_state.value
            component_expected[str(c.id)] = c.digest_expected

    return RuleContext(
        execution=execution,
        baseline_doc=baseline_doc,
        steps=steps,
        prompt_hashes=dict((execution.meta or {}).get("prompt_hashes") or {}),
        component_states=component_states,
        component_expected=component_expected,
        prior_digests=prior_digests,
        prior_kinds=prior_kinds,
        prior_model_targets=prior_models,
        prior_retrieval_targets=prior_retrieval,
        prior_step_counts=prior_counts,
        prior_prompt_hashes=prior_prompts,
        duplicate_fingerprint_runs=_duplicate_runs(session, tenant_id, execution),
    )


def run_detections(session: Session, tenant_id: uuid.UUID, execution: models.Execution,
                   baseline_doc: dict | None) -> list[models.Detection]:
    """Evaluate all rules against a finished execution and persist new findings."""
    if not get_settings().detections_enabled:
        return []
    ctx = build_context(session, tenant_id, execution, baseline_doc)

    existing = set(session.execute(
        select(models.Detection.fingerprint).where(models.Detection.tenant_id == tenant_id)
    ).scalars().all())

    created: list[models.Detection] = []
    for rule in RULES:
        try:
            raw_findings = rule.evaluate(ctx) or []
        except Exception:  # noqa: BLE001 - rule failure must never break ingestion
            logger.exception("detection rule %s failed for execution %s", rule.id, execution.id)
            continue
        for finding in raw_findings:
            evidence = finding.get("evidence") or {}
            fp_src = f"{rule.id}:{rule.version}:{execution.id}:{canonical_json(evidence)}"
            fingerprint = "sha256:" + hashlib.sha256(fp_src.encode("utf-8")).hexdigest()
            if fingerprint in existing:
                continue
            existing.add(fingerprint)
            severity = str(finding.get("severity") or rule.severity).lower()
            basis = str(finding.get("basis") or rule.basis).lower()
            det = models.Detection(
                tenant_id=tenant_id,
                execution_id=execution.id,
                rule_id=rule.id,
                rule_version=rule.version,
                category=rule.category,
                title=str(finding.get("title") or rule.title)[:240],
                description=rule.description,
                severity=Severity(severity),
                confidence=float(finding.get("confidence", rule.confidence)),
                basis=DetectionBasis(basis),
                evidence=evidence,
                status=DetectionStatus.OPEN,
                fingerprint=fingerprint,
            )
            session.add(det)
            session.flush()
            created.append(det)
    return created
