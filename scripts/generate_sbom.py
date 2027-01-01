#!/usr/bin/env python3
"""Generate a CycloneDX 1.5 SBOM for AegisTrace from the installed environment.

Default: dependency closure of the declared runtime dependencies (backend + sdk).
`--all` includes every distribution in the current environment (dev/test tooling).

Usage: python scripts/generate_sbom.py [--all] [--output PATH]
"""

from __future__ import annotations

import argparse
import datetime
import importlib.metadata as md
import json
import platform
import sys
import uuid
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
VERSION = "0.10.0"
DIRECT_RUNTIME = [
    "fastapi", "uvicorn", "sqlalchemy", "alembic", "pydantic", "pydantic-settings",
    "cryptography", "httpx", "structlog",
]


def _norm(name: str) -> str:
    return name.lower().replace("_", "-").replace(".", "-")


def _dists_by_name() -> dict[str, md.Distribution]:
    out: dict[str, md.Distribution] = {}
    for dist in md.distributions():
        name = dist.metadata.get("Name")
        if name:
            out.setdefault(_norm(name), dist)
    return out


def _requires(dist: md.Distribution) -> list[str]:
    names: list[str] = []
    for req in (dist.requires or []):
        # "name[extra] (>=x) ; marker" -> name
        raw = req.split(";")[0].strip()
        for sep in ("[", " ", "(", "<", ">", "=", "!", "~"):
            raw = raw.split(sep)[0]
        if raw:
            names.append(_norm(raw))
    return names


def _closure(dists: dict[str, md.Distribution], roots: list[str]) -> list[str]:
    seen: set[str] = set()
    queue = [_norm(r) for r in roots]
    while queue:
        name = queue.pop()
        if name in seen or name not in dists:
            continue
        seen.add(name)
        queue.extend(_requires(dists[name]))
    return sorted(seen)


def build_sbom(include_all: bool = False) -> dict:
    dists = _dists_by_name()
    names = sorted(dists) if include_all else _closure(dists, DIRECT_RUNTIME)
    components = []
    for name in names:
        dist = dists[name]
        comp = {
            "type": "library",
            "bom-ref": f"pkg:pypi/{name}@{dist.version}",
            "name": name,
            "version": dist.version,
            "purl": f"pkg:pypi/{name}@{dist.version}",
        }
        lic = (dist.metadata.get("License-Expression") or dist.metadata.get("License") or "").strip()
        if lic and len(lic) < 80:
            comp["licenses"] = [{"license": {"name": lic}}]
        components.append(comp)
    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "version": 1,
        "serialNumber": f"urn:uuid:{uuid.uuid4()}",
        "metadata": {
            "timestamp": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "tools": {"components": [{
                "type": "application", "name": "aegistrace-sbom-generator", "version": VERSION,
            }]},
            "component": {
                "type": "application", "name": "aegistrace", "version": VERSION,
                "bom-ref": f"aegistrace@{VERSION}",
            },
            "properties": [
                {"name": "environment:python", "value": platform.python_version()},
                {"name": "scope", "value": "all-installed" if include_all else "runtime-closure"},
            ],
        },
        "components": components,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--all", action="store_true", help="include every installed distribution")
    parser.add_argument("--output", default=str(REPO / "docs" / "sbom" / "aegistrace.cdx.json"))
    args = parser.parse_args()
    bom = build_sbom(include_all=args.all)
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(bom, indent=2), encoding="utf-8")
    print(f"SBOM written: {out} ({len(bom['components'])} components)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
