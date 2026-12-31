"""Concurrency regression: parallel ingestion must not corrupt the hash chains.

Before the tenant-write-lock fix, concurrent writers read the same chain head and
produced duplicate chain_seq values / broken prev_hash links (observed by
benchmarks/load_test.py under 8 clients).
"""

from __future__ import annotations

import sys
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def test_concurrent_ingest_keeps_chains_valid(client, provisioned):
    from backend.app.collect.ingest import process_event
    from backend.app.collect.schemas import EventIn
    from backend.app.domain import models
    from backend.app.evidence.chain import verify_all_chains

    factory = client.app.state.session_factory
    tid = uuid.UUID(provisioned["tenant_id"])
    workers, batches = 6, 4
    barrier = threading.Barrier(workers)

    def run(worker: int) -> None:
        barrier.wait()  # maximise overlap between threads
        for b in range(batches):
            ext = f"conc-{worker}-{b}"
            events = [
                EventIn(kind="execution.started", execution_external_id=ext,
                        payload={"agent_ref": f"conc-agent-{worker}"}),
                EventIn(kind="step.ended", execution_external_id=ext,
                        payload={"seq": 1, "kind": "tool", "target": "tool:alpha"}),
                EventIn(kind="step.ended", execution_external_id=ext,
                        payload={"seq": 2, "kind": "tool", "target": "tool:beta"}),
                EventIn(kind="output.produced", execution_external_id=ext,
                        payload={"digest": "sha256:" + "e" * 64}),
                EventIn(kind="execution.finished", execution_external_id=ext,
                        payload={"status": "completed"}),
            ]
            with factory() as db:
                for event in events:
                    process_event(db, tid, event)
                db.commit()

    with ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(run, range(workers)))

    with factory() as db:
        chains = verify_all_chains(db, tid)
        rows = db.query(models.RawEvent).filter(models.RawEvent.tenant_id == tid).all()
        seqs = [r.chain_seq for r in rows]
        audit_count = db.query(models.AuditLog).filter(models.AuditLog.tenant_id == tid).count()

    assert chains["valid"] is True, {k: v for k, v in chains.items() if k != "raw_events"} | {
        "raw_errors": chains["raw_events"].get("errors", [])[:3]}
    assert chains["raw_events"]["valid"] is True
    assert chains["audit_log"]["valid"] is True
    assert len(rows) == workers * batches * 5
    assert len(set(seqs)) == len(seqs), "duplicate chain_seq values under concurrency"
    assert sorted(seqs) == list(range(1, len(rows) + 1))
    assert chains["raw_events"]["head_seq"] == len(rows)
    assert audit_count == 0  # ingestion without admin actions writes no audit rows
