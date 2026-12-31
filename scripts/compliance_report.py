#!/usr/bin/env python3
"""Generate an AegisTrace compliance report (JSON or markdown) — cron/scheduler friendly.

Offline mode reads the database directly (operator tool; the API's plan entitlement is
not applied here). API mode calls the running backend with an API key, so the tenant's
`compliance_reports` entitlement (Professional/Enterprise) is enforced server-side.

Examples:
  python scripts/compliance_report.py --tenant local --days 30 --format markdown --out report.md
  python scripts/compliance_report.py --api-url http://127.0.0.1:8420 --api-key at_... --format json

Exit codes: 0 ok, 2 error.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import httpx

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))


def run_offline(database_url: str | None, tenant_name: str, days: int, fmt: str) -> str:
    from sqlalchemy import select

    from backend.app.core.db import make_engine, make_session_factory
    from backend.app.core.config import get_settings
    from backend.app.domain import models
    from backend.app.reports import service as reports

    engine = make_engine(database_url or get_settings().database_url)
    factory = make_session_factory(engine)
    try:
        with factory() as db:
            tenant = db.execute(
                select(models.Tenant).where(models.Tenant.name == tenant_name)
            ).scalar_one_or_none()
            if tenant is None:
                raise LookupError(f"tenant not found: {tenant_name}")
            report = reports.compliance_report(db, tenant, days=days)
            if fmt == "markdown":
                return reports.compliance_report_markdown(report)
            return json.dumps(report, indent=2)
    finally:
        engine.dispose()


def fetch_via_api(api_url: str, api_key: str, days: int, fmt: str) -> str:
    with httpx.Client(timeout=30) as client:
        resp = client.get(
            api_url.rstrip("/") + "/api/v1/reports/compliance",
            params={"days": days, "format": fmt},
            headers={"X-API-Key": api_key},
        )
    if resp.status_code != 200:
        raise RuntimeError(f"API returned HTTP {resp.status_code}: {resp.text[:300]}")
    return resp.text


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--tenant", default="local", help="tenant name (offline mode)")
    parser.add_argument("--days", type=int, default=30)
    parser.add_argument("--format", choices=["json", "markdown"], default="markdown")
    parser.add_argument("--out", help="write to this file instead of stdout")
    parser.add_argument("--database-url", help="offline mode: override the database URL")
    parser.add_argument("--api-url", help="API mode: backend base URL (e.g. http://127.0.0.1:8420)")
    parser.add_argument("--api-key", help="API mode: API key with read access")
    args = parser.parse_args(argv)
    try:
        if args.api_url:
            if not args.api_key:
                raise ValueError("--api-key is required with --api-url")
            text = fetch_via_api(args.api_url, args.api_key, args.days, args.format)
        else:
            text = run_offline(args.database_url, args.tenant, args.days, args.format)
    except Exception as exc:  # noqa: BLE001 - CLI error reporting
        print(f"compliance_report: {exc}", file=sys.stderr)
        return 2
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
        print(json.dumps({"ok": True, "written": str(out), "bytes": len(text.encode("utf-8"))}))
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
