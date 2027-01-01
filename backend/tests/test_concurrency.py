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


def test_locked_tenant_uses_advisory_lock_on_postgresql_and_write_lock_on_sqlite(monkeypatch):
    """Regression: PostgreSQL must serialise chain appends with a transaction-scoped
    advisory lock rather than a tenants row lock; mixing child-table FK KEY SHARE locks
    with tenants FOR UPDATE caused deadlocks under concurrent API/worker traffic."""
    from backend.app.evidence import chain

    class FakeDialect:
        def __init__(self, name: str) -> None:
            self.name = name

    class FakeBind:
        def __init__(self, name: str) -> None:
            self.dialect = FakeDialect(name)

    class FakeSession:
        def __init__(self, dialect: str, tenant) -> None:
            self.bind = FakeBind(dialect)
            self.tenant = tenant
            self.executed = []

        def get_bind(self):
            return self.bind

        def flush(self):
            self.executed.append(("flush",))

        def execute(self, stmt, params=None):
            self.executed.append((str(stmt), params))

            class _Result:
                def __init__(self, v):
                    self._v = v
                def scalar_one(self):
                    return self._v
                def execution_options(self, **kw):
                    return self
            return _Result(self.tenant)

    tid = uuid.uuid4()
    tenant = object()
    pg = FakeSession("postgresql", tenant)
    assert chain._locked_tenant(pg, tid) is tenant
    assert any("pg_advisory_xact_lock" in str(entry[0]) for entry in pg.executed)
    assert not any("update" in str(entry[0]).lower() for entry in pg.executed)

    sq = FakeSession("sqlite", tenant)
    assert chain._locked_tenant(sq, tid) is tenant
    assert any(entry[0] == "flush" for entry in sq.executed)
    assert any("update" in str(entry[0]).lower() for entry in sq.executed)
