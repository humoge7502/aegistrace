#!/usr/bin/env python3
"""Concurrent ingest + integrity probe against a running AegisTrace backend.

Drives N concurrent workers posting event batches (one execution per batch), measures
throughput/latency and then verifies the tenant hash chains. The default local
configuration is SQLite with WAL + a 30s busy timeout, which serialises writers — this
is a concurrency sanity probe for that configuration, NOT a PostgreSQL benchmark.

Usage:
  python benchmarks/load_test.py --url http://127.0.0.1:8420 --api-key at_... \
      [--workers 8] [--batches-per-worker 15] [--batch-size 20] \
      [--out docs/benchmarks/load-results.json]

The API key must have ingest rights (admin/operator/agent). Exit 0 only when every
request succeeded and both hash chains verify after the run.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import httpx


def build_batch(worker: int, seq: int, size: int, run_id: str) -> list[dict]:
    ext = f"load-{run_id}-w{worker}-b{seq}"
    events = [{
        "kind": "execution.started", "execution_external_id": ext,
        "payload": {"agent_ref": f"load-agent-{worker}", "run_label": "load-test"},
    }]
    for i in range(max(0, size - 3)):
        events.append({
            "kind": "step.ended", "execution_external_id": ext,
            "payload": {"seq": i + 1, "kind": "tool", "target": f"tool:load_{i % 5}",
                        "digest": "sha256:" + "ab" * 32},
        })
    events.append({"kind": "output.produced", "execution_external_id": ext,
                   "payload": {"digest": "sha256:" + "cd" * 32}})
    events.append({"kind": "execution.finished", "execution_external_id": ext,
                   "payload": {"status": "completed"}})
    return events


async def _worker(client: httpx.AsyncClient, url: str, api_key: str, worker_id: int,
                  batches: int, size: int, run_id: str, out: dict) -> None:
    headers = {"X-API-Key": api_key}
    for seq in range(batches):
        events = build_batch(worker_id, seq, size, run_id)
        started = time.perf_counter()
        status = 0
        try:
            resp = await client.post(f"{url}/api/v1/events/batch", headers=headers,
                                     json={"events": events})
            status = resp.status_code
            if status == 202:
                try:
                    job_id = resp.json().get("job_id")
                    if job_id:
                        out["queued_jobs"].append(job_id)
                except Exception:
                    pass
        except Exception as exc:  # noqa: BLE001 - counted as a failed request
            out["error_samples"].append(type(exc).__name__)
        elapsed_ms = (time.perf_counter() - started) * 1000
        out["latencies"].append(elapsed_ms)
        out["requests"] += 1
        if status in (200, 202):
            out["events"] += len(events)
        else:
            out["errors"] += 1
            out["error_samples"].append(status)


async def _wait_for_jobs(client: httpx.AsyncClient, url: str, api_key: str,
                         job_ids: list[str], timeout_s: float = 120.0) -> int:
    """Poll queued job ids until done/failed; returns number still pending."""
    if not job_ids:
        return 0
    headers = {"X-API-Key": api_key}
    deadline = time.perf_counter() + timeout_s
    pending: set[str] = set(job_ids)
    while pending and time.perf_counter() < deadline:
        done: set[str] = set()
        for jid in list(pending)[:50]:
            try:
                resp = await client.get(f"{url}/api/v1/ingest/jobs/{jid}", headers=headers)
                if resp.status_code == 200:
                    st = resp.json().get("status")
                    if st in ("done", "failed"):
                        done.add(jid)
                elif resp.status_code == 404:
                    done.add(jid)
            except Exception:  # noqa: BLE001 - transient; retry on next poll
                pass
        pending -= done
        if pending:
            await asyncio.sleep(0.25)
    return len(pending)


async def run(args) -> dict:
    url = args.url.rstrip("/")
    run_id = uuid.uuid4().hex[:8]
    out = {"latencies": [], "requests": 0, "events": 0, "errors": 0,
           "error_samples": [], "queued_jobs": []}
    limits = httpx.Limits(max_connections=args.workers * 2,
                          max_keepalive_connections=args.workers * 2)
    async with httpx.AsyncClient(timeout=90.0, limits=limits) as client:
        started = time.perf_counter()
        await asyncio.gather(*[
            _worker(client, url, args.api_key, w, args.batches_per_worker, args.batch_size, run_id, out)
            for w in range(args.workers)
        ])
        duration = time.perf_counter() - started
        pending_after_enqueue = await _wait_for_jobs(client, url, args.api_key, out["queued_jobs"])
        chain = None
        try:
            verify = await client.get(f"{url}/api/v1/evidence/chain/verify",
                                      headers={"X-API-Key": args.api_key})
            if verify.status_code == 200:
                chain = verify.json()
        except Exception:  # noqa: BLE001 - reported as unknown chain validity
            chain = None

    lat = sorted(out["latencies"])

    def pct(p: float) -> float | None:
        if not lat:
            return None
        return round(lat[min(len(lat) - 1, int(len(lat) * p))], 1)

    raw = (chain or {}).get("raw_events", {}) or {}
    audit = (chain or {}).get("audit_log", {}) or {}
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "target": url,
        "database_note": "server's configured database (SQLite local default or PostgreSQL); "
                         "see docs/BENCHMARK_METHODOLOGY.md §5 for interpretation",
        "config": {"workers": args.workers, "batches_per_worker": args.batches_per_worker,
                   "batch_size": args.batch_size},
        "requests": out["requests"],
        "events_accepted": out["events"],
        "errors": out["errors"],
        "error_samples": out["error_samples"][:5],
        "duration_seconds": round(duration, 2),
        "events_per_second": round(out["events"] / duration, 1) if duration else None,
        "requests_per_second": round(out["requests"] / duration, 1) if duration else None,
        "latency_ms": {
            "avg": round(sum(lat) / len(lat), 1) if lat else None,
            "p50": pct(0.50), "p95": pct(0.95), "p99": pct(0.99),
            "max": round(lat[-1], 1) if lat else None,
        },
        "chain_valid_after": chain.get("valid") if chain else None,
        "raw_events_checked": raw.get("checked"),
        "audit_valid_after": audit.get("valid"),
        "async_jobs_queued": len(out["queued_jobs"]),
        "async_jobs_still_pending": pending_after_enqueue,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--url", default="http://127.0.0.1:8420")
    parser.add_argument("--api-key", default=os.environ.get("AEGISTRACE_LOAD_API_KEY"))
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--batches-per-worker", type=int, default=15)
    parser.add_argument("--batch-size", type=int, default=20)
    parser.add_argument("--out", default=str(Path(__file__).resolve().parents[1]
                                              / "docs" / "benchmarks" / "load-results.json"))
    args = parser.parse_args(argv)
    if not args.api_key:
        print("load_test: --api-key or AEGISTRACE_LOAD_API_KEY is required")
        return 2
    summary = asyncio.run(run(args))
    print(json.dumps(summary, indent=2))
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    ok = (summary["errors"] == 0 and summary["chain_valid_after"] is True
          and summary.get("async_jobs_still_pending", 0) == 0)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
