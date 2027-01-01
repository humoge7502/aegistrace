#!/usr/bin/env python3
"""Co-located PostgreSQL benchmark harness for AegisTrace card 009.

Orchestrates, on one user-defined Docker network:
  postgres:16-alpine (DB) + aegistrace-backend image (API) + load client,
  runs benchmarks/load_test.py (8 workers x 15 batches x 20 events = 2,400 events
  with defaults) against SQLAlchemy pool configs on fresh databases:

  - default : pool_size=10, max_overflow=20 (env unset -> code defaults)
  - tuned   : pool_size=16, max_overflow=32   (8 concurrent clients; pool mainly
              affects connection wait since tenant row-lock serialises chain writers)

Writes one results JSON (all configs + metadata) and cleans up every container +
network it creates. Exit 0 only when every run reports 0 errors and valid chains.

Usage (from repo root, git-bash on Windows):
    export MSYS_NO_PATHCONV=1
    python benchmarks/pg_colocated_bench.py \\
        --out docs/benchmarks/pg-colocated-2027-01-01.json

Credentials: the PostgreSQL password is random per run; the bootstrap/admin API key
used by the probe is the `--api-key` value or, when omitted, a random `at_bench_…` key
generated per run. Nothing secret is printed (command echo is redacted) or persisted
to the results JSON.

Prerequisites: `docker` works, `postgres:16-alpine` image present locally, and an API
image either `aegistrace-backend:local` or built from deploy/Dockerfile.backend as
`aegis-bench-api:v0.9.3` (the image actually used and the `/healthz` version it
reports are recorded in the results JSON).

Does not touch backend/app code, tests, other docs, or any container/image
not prefixed with `aegis-bench-`.
"""

from __future__ import annotations

import argparse
import json
import secrets
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
OUT_DEFAULT = REPO / "docs" / "benchmarks" / f"pg-colocated-{datetime.now(timezone.utc):%Y-%m-%d}.json"

DB_IMAGE_DEFAULT = "postgres:16-alpine"
API_IMAGE_DEFAULT = "aegistrace-backend:local"
API_IMAGE_BUILT = "aegis-bench-api:v0.9.3"
DB_NAME = "aegistrace"
NETWORK_PREFIX = "aegis-bench-net-"
CONTAINER_PREFIX = "aegis-bench-"
PG_PORT = 5432
API_PORT = 8420
POLL_INTERVAL = 1.0
START_TIMEOUT = 60.0
READYZ_PATH = "/readyz"
CONFIGS = [
    {
        "name": "default",
        "pool": {"size": 10, "max_overflow": 20},
        "env": {},  # unset -> code defaults (db_pool_size=10, db_max_overflow=20)
    },
    {
        "name": "tuned",
        "pool": {"size": 16, "max_overflow": 32},
        "env": {
            "AEGISTRACE_DB_POOL_SIZE": "16",
            "AEGISTRACE_DB_MAX_OVERFLOW": "32",
        },
    },
]

WORKERS_DEFAULT = 8
BATCHES_PER_WORKER_DEFAULT = 15
BATCH_SIZE_DEFAULT = 20
EVENTS_DEFAULT = WORKERS_DEFAULT * BATCHES_PER_WORKER_DEFAULT * BATCH_SIZE_DEFAULT

# Command-echo redaction: flags whose following value is a secret.
_SECRET_FLAGS = {"--api-key", "--key", "--token", "--password", "--secret"}
# Env-style NAME=VALUE args whose NAME contains one of these are treated as secrets.
_SECRET_ENV_HINTS = ("SECRET", "TOKEN", "PASSWORD", "DATABASE_URL", "BOOTSTRAP_KEY", "API_KEY")


def redact_cmd(cmd: list[str]) -> str:
    """Render a command for logging with secret values replaced by `***`."""
    out: list[str] = []
    mask_next = False
    for arg in cmd:
        text = str(arg)
        if mask_next:
            out.append("***")
            mask_next = False
            continue
        if text in _SECRET_FLAGS:
            out.append(text)
            mask_next = True
            continue
        if text.startswith("--") and "=" in text:
            name = text.split("=", 1)[0]
            if name in _SECRET_FLAGS or any(h in name.upper() for h in _SECRET_ENV_HINTS):
                out.append(f"{name}=***")
                continue
        if "=" in text and not text.startswith("-"):
            name = text.split("=", 1)[0]
            if any(h in name.upper() for h in _SECRET_ENV_HINTS):
                out.append(f"{name}=***")
                continue
        out.append(text)
    return " ".join(out)


def sh(cmd: list[str], check: bool = True) -> subprocess.CompletedProcess:
    print("+", redact_cmd(cmd), flush=True)
    return subprocess.run(cmd, check=check, capture_output=True, text=True)


def docker(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    return sh(["docker", *args], check=check)


def wait_for_ready(container: str, path: str, timeout: float = START_TIMEOUT) -> bool:
    probe = (
        "import urllib.request, time, sys\n"
        f"end = time.time() + {timeout}\n"
        f"while time.time() < end:\n"
        f"    try:\n"
        f"        r = urllib.request.urlopen('http://127.0.0.1:{API_PORT}{path}', timeout=2)\n"
        f"        if r.status == 200: sys.exit(0)\n"
        f"    except Exception: pass\n"
        f"    time.sleep({POLL_INTERVAL})\n"
        f"sys.exit(1)\n"
    )
    res = docker("exec", container, "python", "-c", probe, check=False)
    return res.returncode == 0


def api_health_version(container: str) -> str:
    """Version string reported by the running API container's /healthz (or '')."""
    probe = (
        "import json, urllib.request\n"
        f"print(json.load(urllib.request.urlopen('http://127.0.0.1:{API_PORT}/healthz', timeout=3)).get('version', ''))"
    )
    res = docker("exec", container, "python", "-c", probe, check=False)
    return res.stdout.strip() if res.returncode == 0 else ""


def image_id(image: str) -> str:
    res = docker("image", "inspect", image, "--format", "{{.Id}}", check=False)
    return res.stdout.strip() if res.returncode == 0 else ""


def pg_ready(container: str) -> bool:
    res = docker("exec", container, "pg_isready", "-U", "postgres", check=False)
    return res.returncode == 0


def wait_for_pg(container: str, timeout: float = START_TIMEOUT) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        if pg_ready(container):
            return True
        time.sleep(POLL_INTERVAL)
    return False


def create_network(net: str) -> None:
    existing = docker("network", "ls", "--format", "{{.Name}}", check=False).stdout.split()
    if net in existing:
        raise RuntimeError(
            f"docker network {net} already exists; choose a different --run-id or remove it first"
        )
    docker("network", "create", "--driver", "bridge", net)


def run_db(container: str, net: str, db_image: str, db_password: str) -> None:
    docker("run", "-d", "--name", container, "--network", net,
           "-e", "POSTGRES_USER=postgres",
           "-e", f"POSTGRES_PASSWORD={db_password}",
           "-e", f"POSTGRES_DB={DB_NAME}",
           db_image, check=True)


def recreate_db(db_container: str) -> None:
    docker("exec", db_container, "psql", "-U", "postgres",
           "-c", f'DROP DATABASE IF EXISTS "{DB_NAME}" WITH (FORCE)',
           check=True)
    docker("exec", db_container, "psql", "-U", "postgres",
           "-c", f'CREATE DATABASE "{DB_NAME}"', check=True)


def migrate(api_image: str, net: str, db_container: str, key_mount: str,
            api_key: str, db_password: str) -> None:
    db_url = (f"postgresql+psycopg://postgres:{db_password}"
              f"@{db_container}:{PG_PORT}/{DB_NAME}")
    docker("run", "--rm", "--network", net,
           "-e", f"AEGISTRACE_DATABASE_URL={db_url}",
           "-e", "AEGISTRACE_SIGNING_KEY_PATH=/keys/k.pem",
           "-e", f"AEGISTRACE_BOOTSTRAP_KEY={api_key}",
           "-v", key_mount,
           api_image,
           "sh", "-c", "cd backend && python -m alembic -c alembic.ini upgrade head",
           check=True)


def run_api(api_container: str, net: str, api_image: str, cfg: dict, key_mount: str,
            api_key: str, db_password: str) -> None:
    db_container_name = api_container.replace("-api-", "-db-")
    db_url = (f"postgresql+psycopg://postgres:{db_password}"
              f"@{db_container_name}:{PG_PORT}/{DB_NAME}")
    env = [
        "-e", f"AEGISTRACE_DATABASE_URL={db_url}",
        "-e", "AEGISTRACE_SIGNING_KEY_PATH=/keys/k.pem",
        "-e", f"AEGISTRACE_BOOTSTRAP_KEY={api_key}",
        "-e", "AEGISTRACE_LOG_REQUESTS=false",
    ]
    for k, v in cfg["env"].items():
        env += ["-e", f"{k}={v}"]
    docker("run", "-d", "--name", api_container, "--network", net,
           *env, "-v", key_mount,
           api_image, check=True)


def run_probe(api_container: str, net: str, api_key: str, out_path: str,
              bench_mount: str, out_mount: str, workers: int,
              batches_per_worker: int, batch_size: int) -> dict:
    docker("run", "--rm", "--network", net,
           "-v", f"{bench_mount}:/bench:ro",
           "-v", f"{out_mount}:/out:rw",
           API_IMAGE_DEFAULT,
           "python", "/bench/load_test.py",
           "--url", f"http://{api_container}:{API_PORT}",
           "--api-key", api_key,
           "--workers", str(workers),
           "--batches-per-worker", str(batches_per_worker),
           "--batch-size", str(batch_size),
           "--out", f"/out/{Path(out_path).name}",
           check=True)
    with open(out_path, encoding="utf-8") as fh:
        return json.load(fh)


def cleanup(containers: list[str], network: str, keep: bool) -> None:
    if keep:
        print(f"KEEP mode: containers {containers}, network {network} left in place")
        return
    for c in containers:
        res = docker("rm", "-f", c, check=False)
        if res.returncode != 0:
            print(f"warning: could not remove container {c}: {res.stderr.strip()}")
    docker("network", "rm", network, check=False)


def run_once(cfg: dict, run_id: str, api_image: str, db_image: str, key_mount: str,
             api_key: str, db_password: str, *, workers: int, batches_per_worker: int,
             batch_size: int, keep: bool, out_dir: Path) -> tuple[dict, str, dict]:
    net = f"{NETWORK_PREFIX}{run_id}"
    db_container = f"{CONTAINER_PREFIX}db-{run_id}-{cfg['name']}"
    api_container = f"{CONTAINER_PREFIX}api-{run_id}-{cfg['name']}"
    result_out = out_dir / f"result-{cfg['name']}.json"
    bench_mount = str(REPO).replace("\\", "/") + "/benchmarks"
    out_mount = str(out_dir.resolve()).replace("\\", "/")
    created: list[str] = []
    observed: dict[str, str] = {}
    try:
        create_network(net)
        run_db(db_container, net, db_image, db_password)
        created += [db_container]
        if not wait_for_pg(db_container):
            return {"error": "postgres did not become ready", "container": db_container}, net, observed
        recreate_db(db_container)
        migrate(api_image, net, db_container, key_mount, api_key, db_password)
        run_api(api_container, net, api_image, cfg, key_mount, api_key, db_password)
        created += [api_container]
        if not wait_for_ready(api_container, READYZ_PATH):
            return {"error": "api /readyz did not become ready", "container": api_container}, net, observed
        observed["api_healthz_version"] = api_health_version(api_container)
        observed["api_image_id"] = image_id(api_image)
        result = run_probe(api_container, net, api_key, str(result_out), bench_mount, out_mount,
                           workers, batches_per_worker, batch_size)
        return result, net, observed
    finally:
        cleanup(created, net, keep)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Card 009 co-located PostgreSQL benchmark harness")
    parser.add_argument("--api-image", default=API_IMAGE_DEFAULT,
                        help="api image to use (default: aegistrace-backend:local)")
    parser.add_argument("--db-image", default=DB_IMAGE_DEFAULT,
                        help="db image to use (default: postgres:16-alpine)")
    parser.add_argument("--api-key", default=None,
                        help="bootstrap/admin API key created on the API and used by the probe "
                             "(default: random at_bench_… key generated per run)")
    parser.add_argument("--out", default=str(OUT_DEFAULT))
    parser.add_argument("--workers", type=int, default=WORKERS_DEFAULT)
    parser.add_argument("--batches-per-worker", type=int, default=BATCHES_PER_WORKER_DEFAULT)
    parser.add_argument("--batch-size", type=int, default=BATCH_SIZE_DEFAULT)
    parser.add_argument("--keep", action="store_true",
                        help="do not remove containers/network after the run")
    parser.add_argument("--run-id", default=uuid.uuid4().hex[:8])
    args = parser.parse_args(argv)

    events = args.workers * args.batches_per_worker * args.batch_size
    api_key = args.api_key or f"at_bench_{secrets.token_hex(12)}"
    db_password = secrets.token_urlsafe(18)

    out_path = Path(args.out)
    out_dir = out_path.parent
    out_dir.mkdir(parents=True, exist_ok=True)

    key_mount = f"{REPO / 'backend' / 'keys' / 'at_ed25519.pem'}:/keys/k.pem:ro"
    key_mount = key_mount.replace("\\", "/")

    environment = {
        "host_os": sys.platform,
        "docker_client": sh(["docker", "version", "--format", "{{.Client.Version}}"], check=False).stdout.strip(),
        "docker_server": sh(["docker", "version", "--format", "{{.Server.Version}}"], check=False).stdout.strip(),
        "db_image": args.db_image,
        "api_image": args.api_image,
        "api_image_obtained": (
            "built from deploy/Dockerfile.backend"
            if args.api_image == API_IMAGE_BUILT
            else "pre-existing image (not rebuilt by this harness)"
        ),
        "api_image_id": None,
        "api_healthz_version": None,
        "network_driver": "bridge",
    }

    runs: list[dict] = []
    overall_ok = True
    for cfg in CONFIGS:
        print(f"\n=== running config: {cfg['name']} (pool {cfg['pool']}) ===", flush=True)
        result, net, observed = run_once(
            cfg, args.run_id, args.api_image, args.db_image, key_mount, api_key, db_password,
            workers=args.workers, batches_per_worker=args.batches_per_worker,
            batch_size=args.batch_size, keep=args.keep, out_dir=out_dir,
        )
        if environment["api_healthz_version"] is None and observed.get("api_healthz_version"):
            environment["api_healthz_version"] = observed["api_healthz_version"]
        if environment["api_image_id"] is None and observed.get("api_image_id"):
            environment["api_image_id"] = observed["api_image_id"]
        entry = {
            "name": cfg["name"],
            "pool": cfg["pool"],
            "network": net,
            "result": result,
        }
        if isinstance(result, dict) and result.get("error"):
            overall_ok = False
            entry["ok"] = False
        elif isinstance(result, dict):
            ok = (result.get("errors") == 0
                  and result.get("chain_valid_after") is True
                  and result.get("raw_events_checked") == events
                  and result.get("audit_valid_after") is True)
            entry["ok"] = ok
            if not ok:
                overall_ok = False
        else:
            entry["ok"] = False
            overall_ok = False
        runs.append(entry)

    payload = {
        "format": "aegistrace-pg-colocated-bench-v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "environment": environment,
        "probe": {
            "workers": args.workers,
            "batches_per_worker": args.batches_per_worker,
            "batch_size": args.batch_size,
            "events": events,
        },
        "runs": runs,
        "summary": {"ok": overall_ok, "configs": len(runs)},
        "caveats": [
            "Same Docker Desktop VM hosts PG + API + client (not bare metal); numbers are regression signals, not capacity guarantees.",
            "uvicorn runs a single API worker.",
            "Tenant row-lock serialises chain writers, so pool tuning mostly affects connection wait, not append parallelism.",
            (
                f"API image {args.api_image} reported version "
                f"{environment['api_healthz_version'] or 'unknown'} at /healthz during this run "
                f"(image id {environment['api_image_id'] or 'unknown'})."
            ),
        ],
    }
    out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(json.dumps(payload, indent=2))
    return 0 if overall_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
