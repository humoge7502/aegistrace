"""Queue-based ingestion path (async mode, horizontally claimable workers).

- `POST /api/v1/events/batch` enqueues an `IngestJob` (202) when
  `AEGISTRACE_INGEST_ASYNC=true`, applying backpressure at
  `AEGISTRACE_INGEST_QUEUE_MAX` queued jobs (503 + Retry-After).
- A worker claims jobs with an atomic conditional UPDATE (safe for multiple
  workers on SQLite and PostgreSQL), applies the same `process_event` pipeline,
  and records the result. Failed jobs keep their error for inspection.
- The in-process worker thread is started by the app lifespan when
  `AEGISTRACE_INGEST_WORKER_ENABLED=true`. For horizontal scaling run
  `python -m backend.app.collect.worker` on separate hosts and disable the
  in-process worker.
"""

from __future__ import annotations

import logging
import threading
import uuid

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, sessionmaker

from backend.app.collect.schemas import EventIn
from backend.app.core.config import Settings
from backend.app.domain import models
from backend.app.domain.enums import IngestJobStatus

logger = logging.getLogger("aegistrace.ingest.queue")


def enqueue_batch(session: Session, tenant_id: uuid.UUID, events: list[dict], actor: str) -> models.IngestJob:
    job = models.IngestJob(tenant_id=tenant_id, events=events, actor=actor,
                           status=IngestJobStatus.QUEUED)
    session.add(job)
    session.flush()
    return job


def queue_depth(session: Session) -> int:
    return int(session.execute(
        select(func.count()).select_from(models.IngestJob)
        .where(models.IngestJob.status == IngestJobStatus.QUEUED)
    ).scalar_one())


def claim_next_job(session: Session) -> models.IngestJob | None:
    """Atomically claim the oldest queued job. Commits the claim."""
    job = session.execute(
        select(models.IngestJob).where(models.IngestJob.status == IngestJobStatus.QUEUED)
        .order_by(models.IngestJob.created_at.asc()).limit(1)
    ).scalars().first()
    if job is None:
        return None
    res = session.execute(
        update(models.IngestJob)
        .where(models.IngestJob.id == job.id,
               models.IngestJob.status == IngestJobStatus.QUEUED)
        .values(status=IngestJobStatus.PROCESSING,
                started_at=models.utcnow(),
                attempts=models.IngestJob.attempts + 1)
    )
    session.commit()
    if res.rowcount != 1:
        return None
    session.refresh(job)
    return job


def process_job(session: Session, job: models.IngestJob, settings: Settings,
                signer_cache: dict | None = None) -> models.IngestJob:
    """Run a claimed job through the standard event pipeline. Caller commits."""
    from backend.app.collect.ingest import process_event
    from backend.app.evidence import keys as key_service

    tenant = session.get(models.Tenant, job.tenant_id)
    tenant_name = tenant.name if tenant else "unknown"
    signer_key, key_id = key_service.get_active_signer(session, settings, signer_cache)
    results = []
    try:
        for raw in job.events:
            ev = EventIn(**raw)
            results.append(process_event(session, job.tenant_id, ev, signer_key, key_id, tenant_name))
    except Exception as e:  # noqa: BLE001 - job failure is recorded, not raised
        session.rollback()
        job = session.get(models.IngestJob, job.id)
        job.status = IngestJobStatus.FAILED
        job.error = f"{type(e).__name__}: {e}"
        job.finished_at = models.utcnow()
        session.commit()
        logger.warning("ingest job %s failed: %s", job.id, job.error)
        return job
    job = session.get(models.IngestJob, job.id)
    job.status = IngestJobStatus.DONE
    job.result = {"accepted": len(results), "results": results}
    job.finished_at = models.utcnow()
    session.commit()
    return job


def process_one(engine, settings: Settings, signer_cache: dict | None = None) -> bool:
    """Claim and process at most one job. Returns True if a job was processed."""
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)
    with factory() as db:
        job = claim_next_job(db)
        if job is None:
            return False
        process_job(db, job, settings, signer_cache=signer_cache)
        return True


class IngestWorker(threading.Thread):
    """In-process polling worker thread (daemon)."""

    def __init__(self, session_factory, settings: Settings) -> None:
        super().__init__(name="aegistrace-ingest-worker", daemon=True)
        self.session_factory = session_factory
        self.settings = settings
        self._stop = threading.Event()
        self._signer_cache: dict = {}

    def stop(self) -> None:
        self._stop.set()

    def run(self) -> None:  # pragma: no cover - exercised via integration test with short poll
        while not self._stop.is_set():
            processed = False
            try:
                with self.session_factory() as db:
                    job = claim_next_job(db)
                    if job is not None:
                        process_job(db, job, self.settings, signer_cache=self._signer_cache)
                        processed = True
            except Exception:  # noqa: BLE001 - worker must survive transient DB errors
                logger.exception("ingest worker iteration failed")
            if not processed:
                self._stop.wait(max(0.05, float(self.settings.ingest_async_poll_seconds)))
