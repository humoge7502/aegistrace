#!/usr/bin/env python3
"""PostgreSQL backup → restore → verify drill.

Usage:
  python scripts/pg_restore_drill.py --database-url postgresql+psycopg://user:pw@host:5432/aegistrace \
      --out backups/pg [--restore-database NAME] [--docker-container NAME]

What it does:
  1. `pg_dump --format=custom` of the source database (run via `docker exec` inside the
     given container when --docker-container is set, otherwise local pg_dump/psql/pg_restore
     binaries must be on PATH).
  2. Creates a sibling restore database (default: `<source>_restore_drill`), dropping any
     previous one, and restores the dump into it.
  3. Connects to source and restored databases, compares row counts for the core tables
     and verifies the raw-event + audit hash chains on the restored copy.
  4. Writes the dump + an `aegistrace-pg-restore-drill-v1` manifest (SHA-256, counts,
     chain results) to --out and exits 0 only if counts match and chains verify.

The restore database is left in place for inspection (drop it when done). The drill is
non-destructive to the source database.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote, urlsplit, urlunsplit

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

CORE_TABLES = [
    "tenants", "api_keys", "raw_events", "audit_log", "executions",
    "certificates", "trust_decisions", "detections",
]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


class Runner:
    """Runs pg_dump/psql/pg_restore locally or inside a Docker container."""

    def __init__(self, container: str | None, password: str | None):
        self.container = container
        self.password = password

    def _exec(self, args: list[str], *, input_bytes: bytes | None = None) -> bytes:
        if self.container:
            cmd = ["docker", "exec", "-i", self.container, *args]
            env = None
        else:
            cmd = args
            import os
            env = dict(os.environ)
            if self.password:
                env["PGPASSWORD"] = self.password
        proc = subprocess.run(cmd, input=input_bytes, capture_output=True, env=env)
        if proc.returncode != 0:
            raise RuntimeError(
                f"{' '.join(cmd[:4])}… failed ({proc.returncode}): "
                f"{proc.stderr.decode('utf-8', 'replace')[:400]}")
        return proc.stdout

    def _base(self) -> list[str]:
        # inside the official postgres image the superuser is `postgres`
        return ["-U", "postgres"] if self.container else []

    def psql(self, sql: str, dbname: str = "postgres") -> str:
        out = self._exec(
            ["psql", *self._base(), "-d", dbname, "-v", "ON_ERROR_STOP=1", "-tAc", sql])
        return out.decode("utf-8", "replace").strip()

    def pg_dump(self, dbname: str) -> bytes:
        return self._exec(
            ["pg_dump", *self._base(), "-d", dbname, "--format=custom", "--no-owner"])

    def pg_restore(self, dbname: str, dump: bytes) -> None:
        self._exec(
            ["pg_restore", *self._base(), "-d", dbname, "--no-owner", "--exit-on-error"],
            input_bytes=dump)


def _summarize(sqlalchemy_url: str) -> tuple[dict, dict]:
    from sqlalchemy import func, select

    from backend.app.core.db import make_engine, make_session_factory
    from backend.app.domain import models
    from backend.app.evidence.chain import verify_all_chains

    engine = make_engine(sqlalchemy_url)
    factory = make_session_factory(engine)
    try:
        with factory() as session:
            counts = {
                name: int(session.execute(
                    select(func.count()).select_from(getattr(models, cls))).scalar_one())
                for name, cls in [
                    ("tenants", "Tenant"), ("api_keys", "ApiKey"), ("raw_events", "RawEvent"),
                    ("audit_log", "AuditLog"), ("executions", "Execution"),
                    ("certificates", "Certificate"), ("trust_decisions", "TrustDecision"),
                    ("detections", "Detection"),
                ]
            }
            chains: dict[str, dict] = {}
            for tenant in session.execute(select(models.Tenant)).scalars().all():
                res = verify_all_chains(session, tenant.id)
                raw = res.get("raw_events", {})
                chains[tenant.name] = {
                    "valid": bool(res.get("valid")),
                    "raw_events_checked": raw.get("checked"),
                    "raw_head_seq": raw.get("head_seq"),
                }
            return counts, chains
    finally:
        engine.dispose()


def drill(database_url: str, out_dir: str | Path, restore_database: str | None = None,
          docker_container: str | None = None) -> dict:
    from backend.app.core.db import normalize_database_url

    sa_url = normalize_database_url(database_url)
    parts = urlsplit(sa_url.replace("postgresql+psycopg", "postgresql"))
    if parts.scheme not in ("postgresql", "postgres"):
        raise ValueError("this drill is for PostgreSQL URLs only")
    src_db = parts.path.lstrip("/")
    if not src_db:
        raise ValueError("database URL must include a database name")
    restore_db = restore_database or f"{src_db}_restore_drill"
    if restore_db == src_db:
        raise ValueError("restore database must differ from the source database")
    for name in (src_db, restore_db):
        if not name.replace("_", "").isalnum():
            raise ValueError(f"unsupported database name: {name!r}")

    password = unquote(parts.password) if parts.password else None
    runner = Runner(docker_container, password)

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    dump_path = out / f"aegistrace-pg-{stamp}.pgdump"

    dump = runner.pg_dump(src_db)
    dump_path.write_bytes(dump)
    runner.psql(f'DROP DATABASE IF EXISTS "{restore_db}" WITH (FORCE)')
    runner.psql(f'CREATE DATABASE "{restore_db}"')
    runner.pg_restore(restore_db, dump)

    restored_url = urlunsplit(("postgresql+psycopg", parts.netloc, "/" + restore_db, "", ""))
    source_counts, source_chains = _summarize(sa_url)
    restored_counts, restored_chains = _summarize(restored_url)
    counts_match = source_counts == restored_counts
    gone = runner.psql("SELECT 1", dbname=restore_db) == "1"

    manifest = {
        "format": "aegistrace-pg-restore-drill-v1",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "source_database": src_db,
        "restore_database": restore_db,
        "dump": {"file": dump_path.name, "sha256": sha256_file(dump_path), "bytes": len(dump)},
        "row_counts_source": source_counts,
        "row_counts_restored": restored_counts,
        "row_counts_match": counts_match,
        "chains_source": source_chains,
        "chains_restored": restored_chains,
        "chains_valid": bool(restored_chains) and all(
            c["valid"] for c in restored_chains.values()),
        "restore_db_reachable": gone,
        "ok": counts_match and gone and all(c["valid"] for c in restored_chains.values())
              if restored_chains else counts_match and gone,
        "note": "restored into a sibling database in the same PostgreSQL instance; "
                "drop it after inspection (DROP DATABASE ... WITH (FORCE))",
    }
    manifest_path = out / f"aegistrace-pg-{stamp}.manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    manifest["manifest_path"] = str(manifest_path)
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--database-url", required=True)
    parser.add_argument("--out", default="backups/pg")
    parser.add_argument("--restore-database")
    parser.add_argument("--docker-container")
    args = parser.parse_args(argv)
    try:
        manifest = drill(args.database_url, args.out, args.restore_database, args.docker_container)
    except Exception as exc:  # noqa: BLE001 - CLI error reporting
        print(json.dumps({"ok": False, "error": str(exc)}, indent=2))
        return 2
    print(json.dumps(manifest, indent=2))
    return 0 if manifest["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
