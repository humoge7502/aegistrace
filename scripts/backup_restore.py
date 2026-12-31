#!/usr/bin/env python3
"""Backup / restore / verify for the AegisTrace SQLite database (+ optional key dir).

Usage:
  python scripts/backup_restore.py backup  --db PATH --out DIR [--keys-dir DIR]
  python scripts/backup_restore.py restore --manifest MANIFEST.json --target PATH [--force]
  python scripts/backup_restore.py verify  --backup FILE [--manifest MANIFEST.json] [--verify-chains]

The backup uses SQLite's online backup API (safe while the service is running) and
writes a manifest with SHA-256 checksums. Signing keys live in a separate directory
and are copied (never modified) when --keys-dir is given; keep key backups encrypted
and separate from database backups.

PostgreSQL deployments: use `pg_dump` / PITR (see DISASTER_RECOVERY.md); this script
covers the SQLite development/small-deployment path.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _ro_uri(path: Path) -> str:
    return f"file:{path.resolve().as_posix()}?mode=ro"


def backup(db_path: str | Path, out_dir: str | Path, keys_dir: str | Path | None = None) -> tuple[dict, Path]:
    db_path = Path(db_path)
    if not db_path.is_file():
        raise FileNotFoundError(f"database not found: {db_path}")
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    target = out / f"aegistrace-{stamp}.db"
    src = sqlite3.connect(_ro_uri(db_path), uri=True)
    dst = sqlite3.connect(str(target))
    try:
        with dst:
            src.backup(dst)
    finally:
        src.close()
        dst.close()
    manifest: dict = {
        "format": "aegistrace-sqlite-backup-v1",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "database": {
            "file": target.name,
            "sha256": sha256_file(target),
            "bytes": target.stat().st_size,
            "source": str(db_path),
        },
    }
    if keys_dir is not None and Path(keys_dir).is_dir():
        key_out = out / f"keys-{stamp}"
        key_out.mkdir(parents=True, exist_ok=True)
        entries = []
        for pem in sorted(Path(keys_dir).glob("*.pem")):
            dest = key_out / pem.name
            shutil.copy2(pem, dest)
            entries.append({"file": f"{key_out.name}/{pem.name}", "sha256": sha256_file(dest)})
        manifest["keys"] = {"directory": key_out.name, "files": entries}
    manifest_path = out / f"aegistrace-{stamp}.manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest, manifest_path


def verify_backup(backup_file: str | Path, manifest_file: str | Path | None = None,
                  verify_chains: bool = False) -> dict:
    bp = Path(backup_file)
    result: dict = {"file": str(bp), "ok": False}
    if manifest_file is not None:
        manifest = json.loads(Path(manifest_file).read_text(encoding="utf-8"))
        expected = manifest["database"]["sha256"]
        actual = sha256_file(bp)
        result["manifest_sha256_matches"] = actual == expected
        if actual != expected:
            result["reason"] = "backup file does not match manifest sha256"
            return result
    con = sqlite3.connect(_ro_uri(bp), uri=True)
    try:
        integrity = con.execute("PRAGMA integrity_check").fetchone()[0]
        tables = [r[0] for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall()]
    finally:
        con.close()
    result["integrity_check"] = integrity
    result["tables"] = len(tables)
    ok = integrity == "ok" and len(tables) > 0
    if verify_chains:
        from sqlalchemy import select

        from backend.app.core.db import make_engine, make_session_factory
        from backend.app.domain import models
        from backend.app.evidence.chain import verify_all_chains
        engine = make_engine(f"sqlite:///{bp.resolve().as_posix()}")
        factory = make_session_factory(engine)
        chains: dict[str, bool] = {}
        try:
            with factory() as session:
                for tenant in session.execute(select(models.Tenant)).scalars().all():
                    chains[tenant.name] = bool(verify_all_chains(session, tenant.id).get("valid"))
        finally:
            engine.dispose()
        result["chains_valid"] = chains
        ok = ok and all(chains.values())
    result["ok"] = ok
    return result


def restore(manifest_file: str | Path, target: str | Path, force: bool = False) -> dict:
    mp = Path(manifest_file)
    manifest = json.loads(mp.read_text(encoding="utf-8"))
    source = mp.parent / manifest["database"]["file"]
    if not source.is_file():
        raise FileNotFoundError(f"backup database missing next to manifest: {source}")
    if sha256_file(source) != manifest["database"]["sha256"]:
        raise ValueError("backup file does not match manifest sha256 — refusing to restore")
    tp = Path(target)
    if tp.exists() and not force:
        raise FileExistsError(f"target exists: {tp} (pass --force to overwrite)")
    tp.parent.mkdir(parents=True, exist_ok=True)
    src = sqlite3.connect(_ro_uri(source), uri=True)
    dst = sqlite3.connect(str(tp))
    try:
        with dst:
            src.backup(dst)
    finally:
        src.close()
        dst.close()
    return {"restored_to": str(tp), "bytes": tp.stat().st_size,
            "keys_directory": manifest.get("keys", {}).get("directory")}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)

    p_backup = sub.add_parser("backup", help="hot-backup the SQLite database")
    p_backup.add_argument("--db", required=True)
    p_backup.add_argument("--out", required=True)
    p_backup.add_argument("--keys-dir")

    p_restore = sub.add_parser("restore", help="restore a backup described by its manifest")
    p_restore.add_argument("--manifest", required=True)
    p_restore.add_argument("--target", required=True)
    p_restore.add_argument("--force", action="store_true")

    p_verify = sub.add_parser("verify", help="verify a backup file (integrity, manifest, chains)")
    p_verify.add_argument("--backup", required=True)
    p_verify.add_argument("--manifest")
    p_verify.add_argument("--verify-chains", action="store_true")

    args = parser.parse_args(argv)
    if args.command == "backup":
        manifest, path = backup(args.db, args.out, args.keys_dir)
        print(json.dumps({"manifest": str(path), **manifest}, indent=2))
        return 0
    if args.command == "restore":
        print(json.dumps(restore(args.manifest, args.target, args.force), indent=2))
        return 0
    result = verify_backup(args.backup, args.manifest, args.verify_chains)
    print(json.dumps(result, indent=2))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
