"""Reports API — compliance reports, AI-component inventory / ML-BOM, usage export."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import PlainTextResponse
from sqlalchemy.orm import Session

from backend.app.api.common import READ_ROLES
from backend.app.api.deps import get_auth, get_db, require_role, tenant_uuid
from backend.app.core import entitlements
from backend.app.domain import models
from backend.app.reports import service as report_service

router = APIRouter(prefix="/api/v1", tags=["reports"])


@router.get("/reports/compliance", tags=["reports"])
def compliance_report(days: int = 30, format: str = "json", db: Session = Depends(get_db),
                      auth: dict = Depends(get_auth)):
    """Self-attested compliance report over the tenant's stored telemetry.
    Requires the `compliance_reports` entitlement (Professional/Enterprise plans)."""
    require_role(auth, allowed=READ_ROLES)
    tenant = db.get(models.Tenant, tenant_uuid(auth))
    if tenant is None:
        raise HTTPException(status_code=404, detail="tenant not found")
    if not entitlements.feature_enabled(tenant, "compliance_reports"):
        raise HTTPException(
            status_code=402,
            detail="compliance reports require the Professional or Enterprise plan "
                   "(an admin can switch plans via POST /api/v1/admin/plan)")
    if format not in ("json", "markdown"):
        raise HTTPException(status_code=422, detail="format must be json or markdown")
    report = report_service.compliance_report(db, tenant, days=days)
    if format == "markdown":
        return PlainTextResponse(report_service.compliance_report_markdown(report),
                                 media_type="text/markdown")
    return report


@router.get("/inventory", tags=["reports"])
def component_inventory(db: Session = Depends(get_db), auth: dict = Depends(get_auth)):
    """AI component inventory observed in this tenant's graph (model, tool, mcp, ...)."""
    require_role(auth, allowed=READ_ROLES)
    items = report_service.inventory(db, tenant_uuid(auth))
    return {"count": len(items), "components": items}


@router.get("/inventory/cyclonedx", tags=["reports"])
def component_inventory_cyclonedx(db: Session = Depends(get_db), auth: dict = Depends(get_auth)):
    """CycloneDX 1.5 export of the tenant's AI components (ML-BOM-style)."""
    require_role(auth, allowed=READ_ROLES)
    tenant = db.get(models.Tenant, tenant_uuid(auth))
    if tenant is None:
        raise HTTPException(status_code=404, detail="tenant not found")
    return report_service.inventory_cyclonedx(db, tenant)


@router.get("/projects", tags=["reports"])
def projects_overview(db: Session = Depends(get_db), auth: dict = Depends(get_auth)):
    """Executions grouped by (project, environment) with trust breakdown and last activity."""
    require_role(auth, allowed=READ_ROLES)
    items = report_service.projects_overview(db, tenant_uuid(auth))
    return {"count": len(items), "projects": items}


@router.get("/usage/export", tags=["reports"])
def usage_export(days: int = 30, db: Session = Depends(get_db), auth: dict = Depends(get_auth)):
    """Daily usage counters as CSV (billing-ready export)."""
    require_role(auth, allowed=READ_ROLES)
    body = report_service.usage_csv(db, tenant_uuid(auth), days=days)
    return PlainTextResponse(body, media_type="text/csv",
                             headers={"Content-Disposition": 'attachment; filename="aegistrace-usage.csv"'})
