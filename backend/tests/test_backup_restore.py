"""Backup / restore / verify drill for the SQLite path (see DISASTER_RECOVERY.md)."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts import backup_restore  # noqa: E402


def _seed(client, provisioned, ext="bk-run-1"):
    r = client.post("/api/v1/events/batch", headers={"X-API-Key": provisioned["agent_key"]}, json={"events": [
        {"kind": "execution.started", "execution_external_id": ext,
         "payload": {"agent_ref": "backup-agent"}},
        {"kind": "step.ended", "execution_external_id": ext,
         "payload": {"seq": 1, "kind": "tool", "target": "tool:send_email"}},
        {"kind": "output.produced", "execution_external_id": ext,
         "payload": {"digest": "sha256:" + hashlib.sha256(b"bk").hexdigest()}},
        {"kind": "execution.finished", "execution_external_id": ext, "payload": {"status": "completed"}},
    ]})
    assert r.status_code == 200, r.text


def test_backup_verify_restore_roundtrip(client, provisioned, test_env):
    if os.environ.get("AEGISTRACE_TEST_DATABASE_URL"):
        pytest.skip("SQLite-only backup path; PostgreSQL uses pg_dump + scripts/pg_restore_drill.py")
    admin = {"X-API-Key": provisioned["admin_key"]}
    _seed(client, provisioned)
    db_path = test_env / "test.db"
    out = test_env / "backups"

    manifest, manifest_path = backup_restore.backup(db_path, out, keys_dir=test_env)
    backup_file = out / manifest["database"]["file"]
    assert backup_file.is_file()
    assert manifest["database"]["sha256"] == backup_restore.sha256_file(backup_file)
    assert manifest["keys"]["files"], "signing key PEM should be copied next to the backup"

    # mutate the live DB after the backup: erase the execution
    assert client.delete("/api/v1/executions/bk-run-1", headers=admin).status_code == 200
    assert client.get("/api/v1/executions/bk-run-1", headers=admin).status_code == 404

    # the backup still verifies, including hash chains computed from the backup file
    v = backup_restore.verify_backup(backup_file, manifest_path, verify_chains=True)
    assert v["ok"] is True, v
    assert v["integrity_check"] == "ok"
    assert v["chains_valid"] and all(v["chains_valid"].values())

    # restore to a new target: the erased execution is present again
    target = test_env / "restored.db"
    info = backup_restore.restore(manifest_path, target)
    assert target.is_file() and info["bytes"] > 0
    con = sqlite3.connect(target)
    try:
        n = con.execute("SELECT COUNT(*) FROM executions WHERE external_id='bk-run-1'").fetchone()[0]
    finally:
        con.close()
    assert n == 1

    # tampering with the backup copy is detected against the manifest
    tampered = out / "tampered.db"
    shutil.copyfile(backup_file, tampered)
    with open(tampered, "r+b") as fh:
        fh.seek(100)
        fh.write(b"X" * 16)
    vt = backup_restore.verify_backup(tampered, manifest_path)
    assert vt["ok"] is False
    assert vt["manifest_sha256_matches"] is False

    # a manifest whose digest does not match the file refuses to restore
    bad_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    bad_manifest["database"]["file"] = "tampered.db"
    bad_manifest["database"]["sha256"] = "0" * 64
    bad_path = out / "bad.manifest.json"
    bad_path.write_text(json.dumps(bad_manifest), encoding="utf-8")
    with pytest.raises(ValueError):
        backup_restore.restore(bad_path, test_env / "refused.db")

    # existing target is not overwritten without force
    with pytest.raises(FileExistsError):
        backup_restore.restore(manifest_path, target)

    # CLI entry point works
    cli_out = test_env / "cli-backups"
    assert backup_restore.main(["backup", "--db", str(db_path), "--out", str(cli_out)]) == 0
    cli_manifest = next(cli_out.glob("*.manifest.json"))
    cli_db = cli_manifest.parent / json.loads(cli_manifest.read_text())["database"]["file"]
    assert backup_restore.main(["verify", "--backup", str(cli_db),
                                "--manifest", str(cli_manifest)]) == 0
