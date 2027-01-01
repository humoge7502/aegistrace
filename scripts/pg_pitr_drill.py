#!/usr/bin/env python3
"""PostgreSQL point-in-time recovery (PITR) drill — PostgreSQL 16 in Docker.

Usage:
  python scripts/pg_pitr_drill.py [--out docs/reports/pg-pitr-drill]
                                  [--docker-image postgres:16-alpine]
                                  [--primary-port 55440] [--restore-port 55441]
                                  [--container-name aegis-pitr-xxxx] [--keep-container]

What it does, inside one throwaway Docker container (name prefix ``aegis-pitr-``, archive
volume ``<container>-archive``, host ports 55440 = primary / 55441 = restored instance):

  1. Starts the postgres:16 image with a control process, ``initdb``s a primary data
     directory with WAL archiving enabled (``wal_level=replica``, ``archive_mode=on``,
     ``archive_command='test ! -f /archive/%f && cp %p /archive/%f'``,
     ``max_wal_senders=3``, ``wal_keep_size=64MB``) and a named volume mounted at
     ``/archive``.
  2. Runs ``alembic upgrade head`` against it (``AEGISTRACE_DATABASE_URL``, host port
     55440).
  3. Seeds **phase 1** through the app's own helpers: tenant + API keys + policy, 2
     executions, 8 hash-chained raw events (``append_raw_event``), 3 audit rows
     (``append_audit``); verifies the chains with ``verify_all_chains``.
  4. ``pg_switch_wal()``, takes the base backup (``pg_basebackup -X stream -c fast``),
     records the recovery **target time T**, sleeps ~1 s, then commits **phase 2**
     (1 execution, 4 raw events, 2 audit rows) strictly after T and switches WAL again.
  5. Stops the primary server, restores the base backup into a second data directory with
     ``recovery.signal`` + ``restore_command = 'cp /archive/%f %p'`` +
     ``recovery_target_time = T`` + ``recovery_target_action = promote`` on port 55441,
     and starts it with ``pg_ctl``.
  6. Verifies the restored state through ``backend.app.evidence.chain.verify_all_chains``
     and row counts: chains valid, counts == phase 1, phase-2 rows absent, not in recovery.
  7. Writes an ``aegistrace-pg-pitr-drill-v1`` manifest to --out and exits 0 only if
     ``ok`` (every assertion passed). Container and volume are removed unless
     --keep-container is given; the manifest stays.

Why the base backup is taken *before* phase 2 / before T: PostgreSQL cannot recover a base
backup to a time before the backup's own redo point. In a variant of this drill where
``pg_basebackup`` ran after phase 2 had committed, the restored instance refused to start
with ``FATAL: recovery ended before configured recovery target was reached`` (PG 16.16);
and even if it had promoted, the backup's heap pages already carry the post-target tuples
and commit-log bits, which WAL replay to an earlier target cannot undo (page-LSN checks
skip pages newer than the record being replayed). The drill therefore takes the base
backup right after phase 1 is committed and its WAL segment is archived, then records T
and commits phase 2 strictly after T.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

MANIFEST_FORMAT = "aegistrace-pg-pitr-drill-v1"
CONTAINER_PREFIX = "aegis-pitr-"
DEFAULT_IMAGE = "postgres:16-alpine"
DEFAULT_OUT = "docs/reports/pg-pitr-drill"
DEFAULT_PRIMARY_PORT = 55440
DEFAULT_RESTORE_PORT = 55441
DRILL_DB = "aegistrace_pitr"

# Paths inside the throwaway container.
PGDATA = "/var/lib/postgresql/data"
RESTORE_BASE = "/var/lib/postgresql/restore-base"
PGDATA_RESTORE = "/var/lib/postgresql/pgdata-restore"
ARCHIVE_DIR = "/archive"
PRIMARY_LOG = "/var/lib/postgresql/primary.log"
RESTORE_LOG = "/var/lib/postgresql/restore.log"
# Container-internal path (throwaway drill container, not the host); the image entrypoint
# normally creates /var/run/postgresql — we set the socket dir explicitly.
SOCKET_DIR = "/tmp"  # nosec B108

COUNTED_TABLES = [
    ("tenants", "Tenant"),
    ("api_keys", "ApiKey"),
    ("policies", "Policy"),
    ("executions", "Execution"),
    ("raw_events", "RawEvent"),
    ("audit_log", "AuditLog"),
    ("certificates", "Certificate"),
    ("trust_decisions", "TrustDecision"),
    ("detections", "Detection"),
]

PHASE1_EXECUTIONS = ("pitr-phase1-run-1", "pitr-phase1-run-2")
PHASE2_EXECUTIONS = ("pitr-phase2-run-1",)
EVENT_KINDS = ("execution.started", "step.started", "step.ended", "execution.finished")

RESTORE_LOG_MARKERS = (
    "starting point-in-time recovery",
    "starting backup recovery",
    "redo starts at",
    "consistent recovery state reached",
    "restored log file",
    "recovery stopping before commit",
    "recovery stopping before abort",
    "recovery stopping at",
    "last completed transaction",
    "selected new timeline ID",
    "archive recovery complete",
    "redo done at",
    "database system is ready to accept connections",
    "shutting down",
)


class DrillError(RuntimeError):
    """A drill step failed; the message carries the failing command and its stderr."""


def _tail(data: Any, limit: int = 1500) -> str:
    if isinstance(data, bytes):
        data = data.decode("utf-8", "replace")
    text = str(data).strip()
    if len(text) > limit:
        return "…" + text[-limit:]
    return text


class Drill:
    """Owns exactly one container + one named volume, both created by this run."""

    def __init__(self, *, image: str, out_dir: str, primary_port: int, restore_port: int,
                 container_name: str | None, keep_container: bool):
        self.image = image
        self.out_dir = Path(out_dir)
        self.primary_port = int(primary_port)
        self.restore_port = int(restore_port)
        self.keep_container = bool(keep_container)
        self.tag = secrets.token_hex(4)
        self.container = container_name or f"{CONTAINER_PREFIX}{self.tag}"
        if not self.container.startswith(CONTAINER_PREFIX):
            raise DrillError(
                f"container name must start with {CONTAINER_PREFIX!r} (refusing to manage "
                f"containers outside the drill's namespace): {self.container!r}")
        if self.primary_port == self.restore_port:
            raise DrillError("primary and restore ports must differ")
        self.volume = f"{self.container}-archive"
        self.password = secrets.token_urlsafe(24)
        self.db = DRILL_DB
        self.tenant_name = f"pitr-drill-{self.tag}"
        self.container_created = False
        self.volume_created = False
        self.docker_version = ""
        self.migration_output = ""
        self.pg_version = ""
        self.pg_version_num = ""
        self.steps_done: list[str] = []
        self.started_at = time.time()

    # --- process helpers -------------------------------------------------------------
    def _mask(self, text: str) -> str:
        return text.replace(self.password, "***") if self.password else text

    def run(self, args: list[Any], *, input_bytes: bytes | None = None, check: bool = True,
            timeout: int = 300, env: dict[str, str] | None = None, cwd: Path | None = None):
        cmd = [str(a) for a in args]
        try:
            proc = subprocess.run(
                cmd,
                input=input_bytes if input_bytes is not None else b"",
                capture_output=True,
                timeout=timeout,
                env=env,
                cwd=str(cwd) if cwd else None,
            )
        except FileNotFoundError as exc:
            raise DrillError(f"command not found: {cmd[0]!r} ({exc})") from exc
        except subprocess.TimeoutExpired as exc:
            raise DrillError(f"command timed out after {timeout}s: {' '.join(cmd)}") from exc
        if check and proc.returncode != 0:
            raise DrillError(self._mask(
                f"command failed (exit {proc.returncode}): {' '.join(cmd)}\n"
                f"--- stderr ---\n{_tail(proc.stderr, 2500)}\n"
                f"--- stdout ---\n{_tail(proc.stdout, 1200)}"))
        return proc

    def exec_in(self, *args: Any, user: str | None = "postgres", input_bytes: bytes | None = None,
                check: bool = True, timeout: int = 300):
        """`docker exec -i [-u user] <container> ...` — user=None runs as the container default (root)."""
        cmd: list[Any] = ["docker", "exec", "-i"]
        if user:
            cmd += ["-u", user]
        cmd += [self.container, *args]
        return self.run(cmd, input_bytes=input_bytes, check=check, timeout=timeout)

    def plain(self, args: list[Any], timeout: int = 120) -> subprocess.CompletedProcess:
        """Best-effort docker invocation that never raises (cleanup / diagnostics)."""
        try:
            return subprocess.run([str(a) for a in args], input=b"", capture_output=True, timeout=timeout)
        except Exception:  # noqa: BLE001 - diagnostics must not mask the real error
            return subprocess.CompletedProcess(args, 1, b"", b"")

    # --- SQL (host side, through the published ports) --------------------------------
    def _connect(self, db: str, port: int, autocommit: bool = True):
        import psycopg

        kwargs = {"host": "127.0.0.1", "port": port, "user": "postgres",
                  "password": self.password, "dbname": db, "connect_timeout": 10,
                  "autocommit": autocommit}
        return psycopg.connect(**kwargs)

    def sql(self, query: str, params: tuple | None = None, *, db: str | None = None, port: int | None = None):
        with self._connect(db or self.db, port or self.primary_port) as conn:
            return conn.execute(query, params).fetchall()

    def scalar(self, query: str, *, db: str | None = None, port: int | None = None):
        rows = self.sql(query, db=db, port=port)
        return rows[0][0] if rows else None

    def primary_sa_url(self) -> str:
        return (f"postgresql+psycopg://postgres:{quote(self.password, safe='')}"
                f"@127.0.0.1:{self.primary_port}/{self.db}")

    def restored_sa_url(self) -> str:
        return (f"postgresql+psycopg://postgres:{quote(self.password, safe='')}"
                f"@127.0.0.1:{self.restore_port}/{self.db}")

    # --- docker lifecycle -------------------------------------------------------------
    def preflight(self) -> None:
        info = self.run(["docker", "version", "--format", "{{.Server.Version}}"])
        self.docker_version = info.stdout.decode("utf-8", "replace").strip()
        insp = self.run(["docker", "image", "inspect", self.image, "--format", "{{.Id}}"], check=False)
        if insp.returncode != 0:
            raise DrillError(self._mask(
                f"docker image {self.image!r} is not available locally (docker pull it first): "
                f"{_tail(insp.stderr, 800)}"))
        names = self.run(["docker", "ps", "-a", "--format", "{{.Names}}"]).stdout.decode().split()
        if self.container in names:
            raise DrillError(f"a container named {self.container!r} already exists — refusing to reuse "
                             f"or remove it; pick another --container-name")
        volumes = self.run(["docker", "volume", "ls", "--format", "{{.Name}}"]).stdout.decode().split()
        if self.volume in volumes:
            raise DrillError(f"a volume named {self.volume!r} already exists — refusing to reuse or remove it")
        self.steps_done.append("preflight")
        self.pg_version = self.run(["docker", "run", "--rm", "--entrypoint", "postgres", self.image,
                                    "--version"]).stdout.decode("utf-8", "replace").strip()

    def start_container(self) -> None:
        """Run PG16 under a control process so primary and restored servers can be driven by pg_ctl."""
        self.run(["docker", "volume", "create", self.volume])
        self.volume_created = True
        self.run([
            "docker", "run", "-d", "--name", self.container,
            "--entrypoint", "/bin/sh",
            "-v", f"{self.volume}:{ARCHIVE_DIR}",
            "-p", f"127.0.0.1:{self.primary_port}:5432",
            "-p", f"127.0.0.1:{self.restore_port}:{self.restore_port}",
            self.image, "-c", "exec sleep 86400",
        ])
        self.container_created = True
        # /archive is a fresh named volume and /var/lib/postgresql may be root-owned: hand both to postgres
        self.exec_in("chown", "-R", "postgres:postgres", ARCHIVE_DIR, "/var/lib/postgresql", user=None)
        self.steps_done.append("container_started")

    def init_primary(self) -> None:
        # Throwaway password file inside the drill container only.
        pwfile = "/tmp/aegis_pitr_pw"  # nosec B108
        self.exec_in("sh", "-c", f"cat > {pwfile}", input_bytes=self.password.encode("utf-8"))
        try:
            self.exec_in("initdb", "-D", PGDATA, "-U", "postgres", "--pwfile", pwfile,
                         "--auth-local=trust", "--auth-host=scram-sha-256",
                         "--encoding=UTF8", "--locale=C")
        finally:
            self.exec_in("rm", "-f", pwfile, check=False)

        # initdb --auth-host only covers 127.0.0.1/::1 inside the container; host clients arrive
        # through the Docker bridge gateway, so allow SCRAM-authenticated host connections.
        hba = ("\n# Aegistrace PITR drill: host connections via the published Docker ports\n"
               "host    all             all             0.0.0.0/0               scram-sha-256\n"
               "host    all             all             ::/0                    scram-sha-256\n")
        self.exec_in("tee", "-a", f"{PGDATA}/pg_hba.conf", input_bytes=hba.encode("utf-8"))
        self._append_auto_conf(PGDATA, "\n".join([
            "# --- Aegistrace PITR drill: primary with WAL archiving ---",
            "wal_level = replica",
            "archive_mode = on",
            "archive_command = 'test ! -f /archive/%f && cp %p /archive/%f'",
            "max_wal_senders = 3",
            "wal_keep_size = '64MB'",
            "port = 5432",
            "listen_addresses = '*'",
            f"unix_socket_directories = '{SOCKET_DIR}'",
            "",
        ]))
        self.steps_done.append("primary_initialised")

    def _append_auto_conf(self, pgdata: str, text: str) -> None:
        self.exec_in("tee", "-a", f"{pgdata}/postgresql.auto.conf", input_bytes=text.encode("utf-8"))

    def start_primary(self) -> None:
        self.exec_in("pg_ctl", "-D", PGDATA, "-l", PRIMARY_LOG, "-w", "-t", "90", "start")
        self.steps_done.append("primary_started")

    def create_database(self) -> None:
        with self._connect("postgres", self.primary_port) as conn:
            if conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (self.db,)).fetchone() is None:
                conn.execute(f'CREATE DATABASE "{self.db}"')
        self.steps_done.append("database_created")

    def migrate(self) -> None:
        env = dict(os.environ)
        env["AEGISTRACE_DATABASE_URL"] = self.primary_sa_url()
        proc = subprocess.run(
            [sys.executable, "-m", "alembic", "-c", "alembic.ini", "upgrade", "head"],
            cwd=str(REPO / "backend"), capture_output=True, env=env, input=b"", timeout=300)
        self.migration_output = _tail(proc.stdout + proc.stderr, 800)
        if proc.returncode != 0:
            raise DrillError(self._mask(
                f"alembic upgrade head failed (exit {proc.returncode}):\n{self.migration_output}"))
        self.steps_done.append("alembic_upgrade_head")

    def switch_wal(self) -> str:
        """Switch WAL and return the segment name that was current (i.e. the one now to archive)."""
        segment = self.scalar("SELECT pg_walfile_name(pg_current_wal_lsn())")
        self.sql("SELECT pg_switch_wal()")
        return str(segment)

    def archiver_state(self) -> dict:
        rows = self.sql(
            "SELECT archived_count, failed_count, last_archived_wal, last_failed_wal "
            "FROM pg_stat_archiver")
        row = rows[0]
        return {"archived_count": int(row[0]), "failed_count": int(row[1]),
                "last_archived_wal": row[2], "last_failed_wal": row[3]}

    def wait_for_archive(self, expected_segment: str, deadline: float = 45.0) -> dict:
        """Wait until <expected_segment> exists in /archive.

        pg_stat_archiver.last_archived_wal is not used as the completion signal: pg_basebackup
        makes the server archive a `.backup` history file too, which can be reported last."""
        end = time.time() + deadline
        while time.time() < end:
            proc = self.exec_in("test", "-f", f"{ARCHIVE_DIR}/{expected_segment}", check=False, timeout=30)
            if proc.returncode == 0:
                return self.archiver_state()
            time.sleep(0.25)
        raise DrillError(f"WAL segment {expected_segment} was not archived within {deadline:.0f}s "
                         f"(pg_stat_archiver={self.archiver_state()})")

    def count_archived_wal(self) -> int:
        proc = self.exec_in("sh", "-c", "ls /archive | grep -cE '^[0-9A-F]{24}$' || true", user=None)
        text = proc.stdout.decode("utf-8", "replace").strip()
        return int(text) if text.isdigit() else 0

    def base_backup(self) -> None:
        self.exec_in("pg_basebackup", "-h", SOCKET_DIR, "-p", "5432", "-U", "postgres",
                     "-D", RESTORE_BASE, "-X", "stream", "-c", "fast")
        self.steps_done.append("base_backup")

    def record_target_time(self) -> str:
        # microsecond precision, UTC offset, unambiguous for recovery_target_time
        return str(self.scalar(
            "SELECT to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS.US') || '+00'"))

    def stop_primary(self) -> None:
        self.exec_in("pg_ctl", "-D", PGDATA, "-m", "fast", "-w", "stop")
        self.steps_done.append("primary_stopped")

    def prepare_restore(self, target_time: str) -> None:
        self.exec_in("sh", "-c",
                     f"rm -rf {PGDATA_RESTORE} && cp -a {RESTORE_BASE} {PGDATA_RESTORE} && "
                     f"chown -R postgres:postgres {PGDATA_RESTORE} && chmod 700 {PGDATA_RESTORE}",
                     user=None)
        self.exec_in("touch", f"{PGDATA_RESTORE}/recovery.signal")
        # appended to the base backup's copy of postgresql.auto.conf; later entries win
        self._append_auto_conf(PGDATA_RESTORE, "\n".join([
            "",
            "# --- Aegistrace PITR drill: recovery settings (restored instance) ---",
            "restore_command = 'cp /archive/%f %p'",
            f"recovery_target_time = '{target_time}'",
            "recovery_target_action = 'promote'",
            "recovery_target_timeline = 'latest'",
            f"port = {self.restore_port}",
            "archive_mode = off",
            f"unix_socket_directories = '{SOCKET_DIR}'",
            "",
        ]))
        self.steps_done.append("restore_prepared")

    def start_restored(self) -> None:
        self.exec_in("pg_ctl", "-D", PGDATA_RESTORE, "-l", RESTORE_LOG, "-w", "-t", "120", "start")
        self.steps_done.append("restored_started")

    def wait_not_in_recovery(self, deadline: float = 90.0) -> bool:
        end = time.time() + deadline
        last_error = ""
        while time.time() < end:
            try:
                value = self.scalar("SELECT pg_is_in_recovery()", port=self.restore_port)
                if value is False:
                    return True
            except Exception as exc:  # noqa: BLE001 - server may still be starting / replaying
                last_error = str(exc)
            time.sleep(0.25)
        raise DrillError(f"restored instance did not leave recovery within {deadline:.0f}s "
                         f"(last error: {last_error})\n{_tail(self.read_restore_log(), 2500)}")

    def read_restore_log(self) -> str:
        proc = self.exec_in("cat", RESTORE_LOG, check=False, timeout=30)
        return proc.stdout.decode("utf-8", "replace") if proc.returncode == 0 else ""

    def diagnostics(self) -> str:
        """Best-effort failure diagnostics. Never raises: it runs inside the error handler and
        must not mask the original failure or prevent cleanup (v0.10 audit finding)."""
        parts: list[str] = []
        try:
            if self.container_created:
                logs = self.plain(["docker", "logs", "--tail", "30", self.container])
                parts.append("--- docker logs (tail) ---\n" + _tail(logs.stdout + logs.stderr, 1500))
                for path in (PRIMARY_LOG, RESTORE_LOG):
                    try:
                        proc = self.exec_in("tail", "-n", "25", path, check=False, timeout=20)
                    except Exception:  # noqa: BLE001 - diagnostics must never raise
                        continue
                    if proc.returncode == 0 and proc.stdout.strip():
                        parts.append(f"--- {path} (tail) ---\n" + _tail(proc.stdout, 1500))
        except Exception:  # noqa: BLE001 - diagnostics must never raise
            return ""
        if not parts:
            return ""
        return "--- diagnostics ---\n" + self._mask("\n".join(parts))

    def write_manifest(self, manifest: dict) -> Path:
        out = self.out_dir if self.out_dir.is_absolute() else REPO / self.out_dir
        out.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        path = out / f"aegistrace-pg-pitr-{stamp}.json"
        n = 1
        while path.exists():
            n += 1
            path = out / f"aegistrace-pg-pitr-{stamp}-{n}.json"
        path.write_text(json.dumps(manifest, indent=2, default=str) + "\n", encoding="utf-8")
        return path

    def finish_cleanup(self, keep: bool) -> dict:
        """Remove the container and the archive volume created by this run (and nothing else)."""
        info: dict[str, Any] = {"kept": bool(keep)}
        if keep:
            info.update({
                "container": self.container,
                "archive_volume": self.volume,
                "note": f"--keep-container: remove manually with `docker rm -f -v {self.container}` "
                        f"and `docker volume rm {self.volume}`",
            })
            return info
        problems: list[str] = []
        if self.container_created:
            proc = self.plain(["docker", "rm", "-f", "-v", self.container])
            if proc.returncode == 0 or b"No such container" in proc.stderr:
                self.container_created = False
            else:
                problems.append(_tail(proc.stderr, 400))
        if self.volume_created:
            proc = self.plain(["docker", "volume", "rm", self.volume])
            if proc.returncode == 0 or b"no such volume" in proc.stderr.lower():
                self.volume_created = False
            else:
                problems.append(_tail(proc.stderr, 400))
        info["container_removed"] = not self.container_created
        info["archive_volume_removed"] = not self.volume_created
        if problems:
            info["problems"] = problems
        return info


# --- app-code seeding + verification ---------------------------------------------------

def _event_payload(phase: str, kind: str, seq: int) -> dict:
    base: dict[str, Any] = {"phase": phase, "seq": seq}
    if kind == "execution.started":
        base.update({"agent_ref": "pitr-drill-agent", "agent_version": "0.10.0",
                     "environment": "pitr-drill"})
    elif kind == "step.started":
        base.update({"step": {"seq": 1, "kind": "tool", "target": "tool:pitr-drill"}})
    elif kind == "step.ended":
        base.update({"step": {"seq": 1, "kind": "tool", "target": "tool:pitr-drill"},
                     "status": "ok"})
    elif kind == "execution.finished":
        base.update({"status": "completed"})
    return base


def create_tenant(factory, name: str):
    """Minimal tenant setup, same shape as backend/tests/conftest.py::provisioned."""
    from backend.app.core.security import generate_api_key, hash_api_key, key_prefix
    from backend.app.domain import models

    admin_key, agent_key = generate_api_key(), generate_api_key()
    with factory() as session:
        tenant = models.Tenant(name=name)
        session.add(tenant)
        session.flush()
        session.add(models.ApiKey(tenant_id=tenant.id, name="admin", key_hash=hash_api_key(admin_key),
                                  prefix=key_prefix(admin_key), role=models.Role.ADMIN))
        session.add(models.ApiKey(tenant_id=tenant.id, name="agent", key_hash=hash_api_key(agent_key),
                                  prefix=key_prefix(agent_key), role=models.Role.AGENT))
        session.add(models.Policy(tenant_id=tenant.id, name="default", rules={}, is_default=True))
        session.commit()
        return tenant.id


def seed_phase(factory, tenant_id, phase: str, external_ids: tuple[str, ...]) -> dict:
    """Insert executions + hash-chained raw events + chained audit rows through app helpers."""
    from backend.app.domain import models
    from backend.app.domain.enums import EventKind, ExecutionStatus
    from backend.app.evidence.chain import append_audit, append_raw_event

    n_events = 0
    n_audit = 0
    with factory() as session:
        for ext in external_ids:
            session.add(models.Execution(
                tenant_id=tenant_id, external_id=ext, agent_ref="pitr-drill-agent",
                agent_version="0.10.0", environment="pitr-drill",
                status=ExecutionStatus.COMPLETED))
        session.flush()
        for ext in external_ids:
            for seq, kind in enumerate(EVENT_KINDS, start=1):
                append_raw_event(session, tenant_id, kind=EventKind(kind),
                                 execution_external_id=ext,
                                 payload=_event_payload(phase, kind, seq),
                                 event_id=f"{ext}-ev{seq}")
                n_events += 1
        for ext in external_ids:
            append_audit(session, tenant_id, actor="pitr-drill", action="execution.ingested",
                         object_kind="execution", object_id=ext, detail={"phase": phase})
            n_audit += 1
        append_audit(session, tenant_id, actor="pitr-drill", action="phase.seeded",
                     object_kind="tenant", object_id=str(tenant_id),
                     detail={"phase": phase, "executions": len(external_ids),
                             "raw_events": n_events})
        n_audit += 1
        session.commit()
    return {"executions": len(external_ids), "raw_events": n_events, "audit_log": n_audit}


def snapshot(sa_url: str) -> tuple[dict[str, int], dict[str, dict]]:
    """Row counts + verify_all_chains per tenant, through the application's own code."""
    from sqlalchemy import func, select

    from backend.app.core.db import make_engine, make_session_factory
    from backend.app.domain import models
    from backend.app.evidence.chain import verify_all_chains

    engine = make_engine(sa_url)
    factory = make_session_factory(engine)
    try:
        with factory() as session:
            counts = {
                name: int(session.execute(
                    select(func.count()).select_from(getattr(models, cls))).scalar_one())
                for name, cls in COUNTED_TABLES
            }
            chains: dict[str, dict] = {}
            for tenant in session.execute(select(models.Tenant)).scalars().all():
                res = verify_all_chains(session, tenant.id)
                errors = (list(res["raw_events"].get("errors") or [])
                          + list(res["audit_log"].get("errors") or []))
                chains[tenant.name] = {
                    "valid": bool(res.get("valid")),
                    "raw_events_checked": res["raw_events"].get("checked"),
                    "raw_events_head_seq": res["raw_events"].get("head_seq"),
                    "audit_log_checked": res["audit_log"].get("checked"),
                    "audit_log_head_seq": res["audit_log"].get("head_seq"),
                    "errors": errors[:5],
                }
            if not chains:
                chains = {}
            return counts, chains
    finally:
        engine.dispose()


def _diff_counts(expected: dict[str, int], actual: dict[str, int]) -> dict[str, dict[str, int]]:
    return {k: {"expected": expected.get(k), "actual": actual.get(k)}
            for k in sorted(set(expected) | set(actual))
            if expected.get(k) != actual.get(k)}


def _key_log_lines(log_text: str, limit: int = 40) -> list[str]:
    lines = []
    for line in log_text.splitlines():
        low = line.lower()
        if any(marker in low for marker in RESTORE_LOG_MARKERS):
            lines.append(line.strip())
    return lines[-limit:]


# --- the drill -------------------------------------------------------------------------

def run_drill(*, image: str, out_dir: str, primary_port: int, restore_port: int,
              container_name: str | None, keep_container: bool) -> dict:
    drill = Drill(image=image, out_dir=out_dir, primary_port=primary_port,
                  restore_port=restore_port, container_name=container_name,
                  keep_container=keep_container)
    try:
        manifest = _drill_steps(drill)
    except Exception as exc:  # noqa: BLE001 - surface diagnostics, then clean up
        try:
            diag = drill.diagnostics()
        except Exception:  # noqa: BLE001 - diagnostics must never mask the real error
            diag = "(diagnostics unavailable)"
        cleanup_error = ""
        try:
            drill.finish_cleanup(keep_container)
        except Exception as cleanup_exc:  # noqa: BLE001 - cleanup must not mask the real error
            cleanup_error = f"\nWARNING: cleanup after failure raised: {cleanup_exc}"
        message = drill._mask(str(exc)) + cleanup_error
        if diag:
            message = f"{message}\n{diag}"
        raise DrillError(message) from exc
    cleanup = drill.finish_cleanup(keep_container)
    if cleanup.get("problems"):
        print(f"WARNING: cleanup problems: {cleanup['problems']}", file=sys.stderr)
    manifest["cleanup"] = cleanup
    manifest_path = drill.write_manifest(manifest)
    manifest["manifest_path"] = str(manifest_path)
    return manifest


def _drill_steps(drill: Drill) -> dict:
    from backend.app.core.db import make_engine, make_session_factory

    drill.preflight()
    drill.start_container()
    drill.init_primary()
    drill.start_primary()
    drill.create_database()
    drill.migrate()

    version_row = drill.sql("SELECT version(), current_setting('server_version_num')")[0]
    drill.pg_version = str(version_row[0])
    drill.pg_version_num = str(version_row[1])

    # --- phase 1: tenant + policy + keys, then 2 executions / 8 raw events / 3 audit rows
    engine = make_engine(drill.primary_sa_url())
    factory = make_session_factory(engine)
    try:
        tenant_id = create_tenant(factory, drill.tenant_name)
        phase1_inserted = seed_phase(factory, tenant_id, "phase1", PHASE1_EXECUTIONS)
    finally:
        engine.dispose()

    phase1_counts, chains_primary_phase1 = snapshot(drill.primary_sa_url())
    seg1 = drill.switch_wal()
    drill.wait_for_archive(seg1)

    # --- base backup while phase 1 is the latest committed state (must predate the target)
    drill.base_backup()

    # --- target time T: strictly after the phase-1 commit/base backup, before phase 2
    target_time = drill.record_target_time()
    time.sleep(1.2)

    # --- phase 2: committed after T (must NOT survive recovery to T)
    engine = make_engine(drill.primary_sa_url())
    factory = make_session_factory(engine)
    try:
        phase2_inserted = seed_phase(factory, tenant_id, "phase2", PHASE2_EXECUTIONS)
    finally:
        engine.dispose()

    phase2_counts, chains_primary_phase2 = snapshot(drill.primary_sa_url())
    seg2 = drill.switch_wal()
    drill.wait_for_archive(seg2)
    archiver = drill.archiver_state()
    wal_segments = drill.count_archived_wal()

    # --- disaster: stop the primary, restore from the base backup, replay to T, promote
    drill.stop_primary()
    drill.prepare_restore(target_time)
    drill.start_restored()
    recovered_not_in_recovery = drill.wait_not_in_recovery()
    restore_log = drill.read_restore_log()
    recovery_lines = _key_log_lines(restore_log)

    restored_counts, chains_restored = snapshot(drill.restored_sa_url())
    restored_in_recovery = bool(drill.scalar("SELECT pg_is_in_recovery()", port=drill.restore_port))
    restored_timeline = drill.scalar("SELECT timeline_id FROM pg_control_checkpoint()",
                                     port=drill.restore_port)

    # --- assertions
    assertions: list[dict] = []

    def check(name: str, ok: bool, detail: Any = None) -> bool:
        item: dict[str, Any] = {"name": name, "ok": bool(ok)}
        if detail is not None:
            item["detail"] = detail
        assertions.append(item)
        return bool(ok)

    chains_primary_ok = bool(chains_primary_phase1) and all(
        c["valid"] for c in chains_primary_phase1.values())
    chains_primary_phase2_ok = bool(chains_primary_phase2) and all(
        c["valid"] for c in chains_primary_phase2.values())
    chains_valid = bool(chains_restored) and all(c["valid"] for c in chains_restored.values())
    phase2_delta = {k: phase2_counts.get(k, 0) - phase1_counts.get(k, 0) for k in phase1_counts}
    expected_delta = {"tenants": 0, "api_keys": 0, "policies": 0, "executions": 1,
                      "raw_events": len(EVENT_KINDS), "audit_log": 2}

    check("primary_chains_valid_after_phase1", chains_primary_ok, chains_primary_phase1)
    check("primary_chains_valid_after_phase2", chains_primary_phase2_ok, chains_primary_phase2)
    check("phase1_seed_counts", phase1_counts.get("raw_events") == len(PHASE1_EXECUTIONS) * len(EVENT_KINDS)
          and phase1_counts.get("audit_log") == len(PHASE1_EXECUTIONS) + 1,
          {"inserted": phase1_inserted, "counts": phase1_counts})
    check("phase2_committed_on_primary_after_target",
          all(phase2_delta.get(k) == v for k, v in expected_delta.items()),
          {"phase2_inserted": phase2_inserted, "delta": phase2_delta})
    check("restored_chains_valid", chains_valid, chains_restored)
    check("restored_counts_equal_phase1", restored_counts == phase1_counts,
          {"diff_vs_phase1": _diff_counts(phase1_counts, restored_counts)})
    check("phase2_rows_absent_from_restored",
          restored_counts.get("raw_events") == phase1_counts.get("raw_events")
          and restored_counts.get("audit_log") == phase1_counts.get("audit_log")
          and restored_counts.get("executions") == phase1_counts.get("executions")
          and restored_counts.get("raw_events") != phase2_counts.get("raw_events"),
          {"restored": {k: restored_counts.get(k) for k in ("executions", "raw_events", "audit_log")},
           "phase1": {k: phase1_counts.get(k) for k in ("executions", "raw_events", "audit_log")},
           "phase2": {k: phase2_counts.get(k) for k in ("executions", "raw_events", "audit_log")}})
    check("tenant_present_in_restored", drill.tenant_name in chains_restored
          and restored_counts.get("tenants", 0) >= 1, {"tenant": drill.tenant_name})
    check("restored_left_recovery", recovered_not_in_recovery and restored_in_recovery is False,
          {"pg_is_in_recovery": restored_in_recovery})
    check("recovery_stopped_at_target_time",
          any("recovery stopping before commit" in line.lower()
              or "recovery stopping at" in line.lower() for line in recovery_lines),
          {"matched_lines": [l for l in recovery_lines if "recovery stopping" in l.lower()][:3]})
    check("wal_segments_archived", wal_segments >= 2, {"count": wal_segments, **archiver})
    check("archiver_no_failures", int(archiver.get("failed_count", 0)) == 0, archiver)

    ok = all(a["ok"] for a in assertions)

    manifest: dict[str, Any] = {
        "format": MANIFEST_FORMAT,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "postgres_image": drill.image,
        "postgres_version": drill.pg_version,
        "postgres_version_num": drill.pg_version_num,
        "docker_server_version": drill.docker_version,
        "container": drill.container,
        "archive_volume": drill.volume,
        "database": drill.db,
        "tenant": drill.tenant_name,
        "ports": {"primary": drill.primary_port, "restored": drill.restore_port},
        "alembic": {"command": "python -m alembic -c alembic.ini upgrade head (cwd backend/)",
                    "output_tail": drill.migration_output},
        "wal_archiving": {
            "wal_level": "replica",
            "archive_mode": "on",
            "archive_command": "test ! -f /archive/%f && cp %p /archive/%f",
            "max_wal_senders": 3,
            "wal_keep_size": "64MB",
        },
        "base_backup": {
            "command": "pg_basebackup -D /var/lib/postgresql/restore-base -X stream -c fast",
            "taken_after": "phase-1 committed + pg_switch_wal() + segment archived",
            "taken_before": "recovery target time T and phase-2 commit",
        },
        "target_time": target_time,
        "phase1_counts": phase1_counts,
        "phase2_counts": phase2_counts,
        "restored_counts": restored_counts,
        "chains_primary_phase1": chains_primary_phase1,
        "chains_primary_phase2": chains_primary_phase2,
        "chains_restored": chains_restored,
        "chains_valid": chains_valid,
        "wal_segments_archived": wal_segments,
        "archiver": archiver,
        "restored": {
            "port": drill.restore_port,
            "pg_is_in_recovery": restored_in_recovery,
            "timeline": restored_timeline,
            "recovery_target_time": target_time,
        },
        "recovered_in_recovery_false": bool(recovered_not_in_recovery and restored_in_recovery is False),
        "recovery_log_excerpt": recovery_lines,
        "assertions": assertions,
        "ok": ok,
        "duration_seconds": round(time.time() - drill.started_at, 2),
        "notes": [
            "Throwaway local Docker drill: PostgreSQL 16 primary with WAL archiving -> phase-1 seed -> "
            "pg_basebackup -> target time T -> phase-2 seed -> pg_switch_wal -> primary stopped -> base "
            "backup restored into a second data dir with recovery.signal + restore_command + "
            "recovery_target_time = T + recovery_target_action = promote -> restored instance verified "
            "through backend.app.evidence.chain.verify_all_chains.",
            "The base backup is taken AFTER phase 1 and BEFORE the recovery target T / phase 2: a base "
            "backup taken after the target time cannot be recovered to that target — a drill variant "
            "with pg_basebackup after phase 2 failed with FATAL: recovery ended before configured "
            "recovery target was reached (PG 16.16); its pages would also already hold post-target rows.",
            "Restored state must equal the phase-1 counts (phase-2 rows absent) and verify_all_chains "
            "must report valid=true on the restored instance.",
            "Local single-node drill only; durable archive storage, archive_timeout/retention and "
            "managed-PostgreSQL PITR remain operator responsibilities (see DISASTER_RECOVERY.md).",
        ],
    }
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="PostgreSQL PITR / WAL-archive restore drill (PostgreSQL 16 in Docker).",
        epilog="Exits 0 only when every assertion passed (manifest ok=true).",
    )
    parser.add_argument("--out", default=DEFAULT_OUT,
                        help=f"manifest output directory (default: {DEFAULT_OUT}; relative paths resolve to the repo root)")
    parser.add_argument("--docker-image", default=DEFAULT_IMAGE,
                        help=f"PostgreSQL Docker image (default: {DEFAULT_IMAGE}, must be present locally)")
    parser.add_argument("--primary-port", type=int, default=DEFAULT_PRIMARY_PORT,
                        help=f"host port mapped to the primary PostgreSQL (default: {DEFAULT_PRIMARY_PORT})")
    parser.add_argument("--restore-port", type=int, default=DEFAULT_RESTORE_PORT,
                        help=f"host port mapped to the restored instance (default: {DEFAULT_RESTORE_PORT})")
    parser.add_argument("--container-name", default=None,
                        help=f"container name (default: {CONTAINER_PREFIX}<random hex>; must start with {CONTAINER_PREFIX!r})")
    parser.add_argument("--keep-container", action="store_true",
                        help="leave the container + archive volume running for debugging (default: remove them)")
    args = parser.parse_args(argv)

    try:
        manifest = run_drill(
            image=args.docker_image, out_dir=args.out,
            primary_port=args.primary_port, restore_port=args.restore_port,
            container_name=args.container_name, keep_container=args.keep_container)
    except Exception as exc:  # noqa: BLE001 - CLI error reporting
        print(json.dumps({"ok": False, "error": str(exc)}, indent=2))
        return 2
    print(json.dumps(manifest, indent=2, default=str))
    return 0 if manifest.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())