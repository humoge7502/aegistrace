"""Default policy rules (ADR-003).

Policies are per-tenant rows; missing fields fall back to these defaults.
Rules are intentionally explicit and explainable — no opaque scores.
"""

from __future__ import annotations

from backend.app.domain.enums import Severity, TrustState

DEFAULT_RULES: dict = {
    # deviation severity -> resulting execution trust state
    "critical": TrustState.UNTRUSTED.value,
    "high": TrustState.UNTRUSTED.value,
    "medium": TrustState.DEGRADED.value,
    "low": TrustState.DEGRADED.value,
    # execution with no registered baseline
    "no_baseline": TrustState.UNKNOWN.value,  # UNKNOWN != TRUSTED (ADR-003)
    # when an execution is judged UNTRUSTED, also quarantine its outputs
    "quarantine_outputs": True,
    # issue an AI Trust Certificate for TRUSTED completed executions
    "certify_trusted": True,
    # compromise propagation scope: all_history (conservative) | from_compromise_time
    "compromised_propagation": "all_history",
    # runtime detections are alert-only unless this is enabled; when enabled,
    # detections at or above detection_min_confidence feed the trust decision
    "enforce_detections": False,
    "detection_min_confidence": 0.6,
}


def effective_rules(policy_rules: dict | None) -> dict:
    rules = dict(DEFAULT_RULES)
    if policy_rules:
        rules.update(policy_rules)
    return rules


def severity_rank(sev: str | Severity) -> int:
    order = [Severity.INFO.value, Severity.LOW.value, Severity.MEDIUM.value,
             Severity.HIGH.value, Severity.CRITICAL.value]
    return order.index(sev if isinstance(sev, str) else sev.value)


def worst_severity(sevs: list[str | Severity]) -> str | None:
    if not sevs:
        return None
    return max(sevs, key=severity_rank)


def simulate(rules: dict | None, *, deviations: list[dict], detections: list[dict],
             has_baseline: bool = True, has_steps: bool = True) -> dict:
    """Dry-run the severity→state mapping without touching any execution.

    Mirrors trust.engine.decide_execution; used by Policy Centre testing."""
    r = effective_rules(rules)
    enforced: list[dict] = []
    if detections and r.get("enforce_detections"):
        min_conf = float(r.get("detection_min_confidence", 0.6))
        enforced = [d for d in detections if float(d.get("confidence", 0)) >= min_conf]
    if not has_steps:
        state, reason, worst = TrustState.UNKNOWN.value, "No provenance steps recorded", None
    elif deviations or enforced:
        pool = [str(d.get("severity", "medium")).lower() for d in deviations]
        pool += [str(d.get("severity", "medium")).lower() for d in enforced]
        worst = max(pool, key=severity_rank)
        state = r.get(worst, TrustState.DEGRADED.value)
        if hasattr(state, "value"):
            state = state.value
        reason = f"{len(deviations)} deviation(s)"
        if enforced:
            reason += f", {len(enforced)} detection(s) enforced"
        reason += f"; worst severity {worst}"
    elif not has_baseline:
        state = r.get("no_baseline", TrustState.UNKNOWN.value)
        if hasattr(state, "value"):
            state = state.value
        reason, worst = "No expected-state baseline registered", None
    else:
        state, reason, worst = TrustState.TRUSTED.value, "All baseline checks passed", None
    return {
        "resulting_state": state, "worst_severity": worst, "reason": reason,
        "enforced_detections": len(enforced),
        "quarantine_outputs": bool(r.get("quarantine_outputs", True)) and state == TrustState.UNTRUSTED.value,
        "would_certify": bool(r.get("certify_trusted", True)) and state in (TrustState.TRUSTED.value, TrustState.RE_CERTIFIED.value),
        "effective_rules": r,
    }
