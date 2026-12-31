"""Edition boundaries / entitlements (billing-ready, payment-free).

Design rule: the Community edition keeps every core capability that exists in
this repository (ingestion, provenance, verification, detections, certificates,
evidence export, key rotation). Paid tiers raise *limits* and add enterprise
administration (SSO, private deployment, compliance reporting) — they do not
artificially disable open-source functionality.

No payment processing is activated. `Tenant.plan` is a string set by the
operator/bootstrap (or by a future billing integration).
"""

from __future__ import annotations

from backend.app.domain import models

PLANS: dict[str, dict] = {
    "community": {
        "name": "Community",
        "limits": {"retention_days_max": 365, "api_keys_max": 50},
        "features": {
            "detections": True, "evidence_export": True, "key_rotation": True,
            "audit_verify": True, "compliance_reports": False, "sso": False,
            "private_deployment": False,
        },
    },
    "professional": {
        "name": "Professional",
        "limits": {"retention_days_max": 730, "api_keys_max": 500},
        "features": {
            "detections": True, "evidence_export": True, "key_rotation": True,
            "audit_verify": True, "compliance_reports": True, "sso": False,
            "private_deployment": False,
        },
    },
    "enterprise": {
        "name": "Enterprise",
        "limits": {"retention_days_max": 3650, "api_keys_max": None},
        "features": {
            "detections": True, "evidence_export": True, "key_rotation": True,
            "audit_verify": True, "compliance_reports": True, "sso": True,
            "private_deployment": True,
        },
    },
}

DEFAULT_PLAN = "community"


def plan_for(tenant: models.Tenant | None) -> dict:
    key = (tenant.plan if tenant is not None and tenant.plan else DEFAULT_PLAN)
    plan = dict(PLANS.get(key, PLANS[DEFAULT_PLAN]))
    plan["plan"] = key if key in PLANS else DEFAULT_PLAN
    return plan


def feature_enabled(tenant: models.Tenant | None, feature: str) -> bool:
    return bool(plan_for(tenant)["features"].get(feature, False))


def limit_for(tenant: models.Tenant | None, limit: str) -> int | None:
    return plan_for(tenant)["limits"].get(limit)


def check_limit(tenant: models.Tenant | None, limit: str, value: int) -> str | None:
    """Return an error message if `value` exceeds the tenant's plan limit, else None."""
    cap = limit_for(tenant, limit)
    if cap is not None and value > cap:
        plan = plan_for(tenant)
        return f"plan '{plan['plan']}' allows {limit} up to {cap} (requested {value})"
    return None
