#!/usr/bin/env python3
"""CI gate: migrations apply from scratch, upgrade an existing v0.1 database, and
show zero schema drift versus the ORM metadata.

Usage: python scripts/check_migrations.py   (exit 0 = ok)
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
BACKEND = REPO / "backend"
INITIAL_REV = "30b9c2e8112e"


def run(cmd: list[str], env: dict, cwd: Path) -> subprocess.CompletedProcess:
    proc = subprocess.run(cmd, cwd=str(cwd), env=env, capture_output=True, text=True)
    if proc.returncode != 0:
        print(proc.stdout)
        print(proc.stderr, file=sys.stderr)
        raise SystemExit(f"command failed: {' '.join(cmd)}")
    return proc


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="aegistrace-mig-") as tmp:
        db = Path(tmp) / "mig.db"
        env = dict(os.environ)
        env["AEGISTRACE_DATABASE_URL"] = f"sqlite:///{db.as_posix()}"
        alembic = [sys.executable, "-m", "alembic", "-c", "alembic.ini"]

        # 1. upgrade an existing v0.1 database (legacy row) to head
        run(alembic + ["upgrade", INITIAL_REV], env, BACKEND)
        import sqlite3
        con = sqlite3.connect(db)
        con.execute("INSERT INTO tenants (id, name, created_at) VALUES (?,?,?)",
                    (uuid.uuid4().hex, "legacy", "2026-09-12T00:00:00"))
        con.commit()
        con.close()
        run(alembic + ["upgrade", "head"], env, BACKEND)
        con = sqlite3.connect(db)
        row = con.execute("SELECT plan, settings, event_chain_head FROM tenants").fetchone()
        con.close()
        if row != ("community", "{}", "genesis"):
            raise SystemExit(f"legacy row migration defaults wrong: {row}")
        print("upgrade-from-initial: OK (legacy row preserved, defaults applied)")

        # 2. fresh upgrade to head
        db2 = Path(tmp) / "fresh.db"
        env2 = dict(env)
        env2["AEGISTRACE_DATABASE_URL"] = f"sqlite:///{db2.as_posix()}"
        run(alembic + ["upgrade", "head"], env2, BACKEND)
        print("fresh upgrade head: OK")

        # 3. drift check: autogenerate must detect nothing
        before = set(p.name for p in (BACKEND / "alembic" / "versions").glob("*.py"))
        proc = run(alembic + ["revision", "--autogenerate", "-m", "drift_check"], env2, BACKEND)
        detected = [ln for ln in (proc.stdout + proc.stderr).splitlines() if "Detected" in ln]
        after = set(p.name for p in (BACKEND / "alembic" / "versions").glob("*.py"))
        for name in after - before:
            (BACKEND / "alembic" / "versions" / name).unlink()
        if detected:
            print("SCHEMA DRIFT DETECTED:")
            for ln in detected:
                print("  " + ln)
            return 1
        print("schema drift: 0")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
