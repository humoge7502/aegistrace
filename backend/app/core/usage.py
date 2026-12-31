"""Per-tenant daily usage metering (billing-ready; no charging logic)."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.domain import models

USAGE_COUNTERS = (
    "events_ingested", "executions_started", "outputs_produced",
    "detections_created", "certificates_issued",
)


def today_utc(now: datetime | None = None) -> str:
    return (now or datetime.now(timezone.utc)).astimezone(timezone.utc).strftime("%Y-%m-%d")


def bump_usage(session: Session, tenant_id: uuid.UUID, **deltas: int) -> None:
    """Increment today's counters. `bump_usage(db, tid, events_ingested=3)`."""
    valid = {k: int(v) for k, v in deltas.items() if k in USAGE_COUNTERS and v}
    if not valid:
        return
    day = today_utc()
    row = session.execute(
        select(models.UsageDaily).where(
            models.UsageDaily.tenant_id == tenant_id, models.UsageDaily.day == day)
    ).scalar_one_or_none()
    if row is None:
        row = models.UsageDaily(tenant_id=tenant_id, day=day)
        session.add(row)
        session.flush()
    for key, value in valid.items():
        setattr(row, key, (getattr(row, key) or 0) + value)


def usage_summary(session: Session, tenant_id: uuid.UUID, days: int = 30) -> dict:
    since = (datetime.now(timezone.utc) - timedelta(days=max(1, min(days, 366)))).strftime("%Y-%m-%d")
    rows = session.execute(
        select(models.UsageDaily).where(
            models.UsageDaily.tenant_id == tenant_id, models.UsageDaily.day >= since
        ).order_by(models.UsageDaily.day.asc())
    ).scalars().all()
    totals = {k: 0 for k in USAGE_COUNTERS}
    daily = []
    for r in rows:
        item = {"day": r.day}
        for k in USAGE_COUNTERS:
            val = getattr(r, k) or 0
            totals[k] += val
            item[k] = val
        daily.append(item)
    return {"days": days, "since": since, "totals": totals, "daily": daily}
