"""Ingestion worker - consumes the PostgreSQL-backed job queue.

Run as a separate process/container::

    python -m app.worker

Design
------
* **Claiming** uses ``SELECT ... FOR UPDATE SKIP LOCKED``: any number of worker
  replicas can run concurrently and never pick up the same job (horizontal
  scaling of the expensive embedding work, independent of the API).
* **Leases**: a RUNNING job whose ``locked_at`` is older than the lease is
  considered abandoned (worker crashed / container killed) and is re-claimed.
* **Retries** with exponential back-off for transient errors (DB/Qdrant
  hiccups); permanent errors (corrupt or scanned PDF) fail immediately.
* **Graceful shutdown** on SIGTERM/SIGINT: the current job finishes first.
"""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import socket
from datetime import timedelta

from sqlalchemy import and_, or_, select

from app.core.config import Settings, get_settings
from app.core.errors import AppError, InvalidDocumentError
from app.core.logging import configure_logging
from app.db.base import utcnow
from app.db.session import dispose_engine, get_sessionmaker
from app.ingestion.pipeline import IngestionPipeline, PermanentIngestionError
from app.models.jobs import IngestionJob, JobStatus, JobType

log = logging.getLogger("worker")

_BASE_BACKOFF_SECONDS = 30


class IngestionWorker:
    def __init__(self, settings: Settings, pipeline: IngestionPipeline, worker_id: str | None = None) -> None:
        self.settings = settings
        self.pipeline = pipeline
        self.sm = get_sessionmaker()
        self.worker_id = worker_id or f"{socket.gethostname()}:{os.getpid()}"

    async def _claim(self) -> tuple[int, int, str, int, int] | None:
        now = utcnow()
        lease_cutoff = now - timedelta(seconds=self.settings.worker_lease_seconds)
        async with self.sm() as s:
            job = (
                await s.execute(
                    select(IngestionJob)
                    .where(
                        or_(
                            and_(IngestionJob.status == JobStatus.QUEUED.value, IngestionJob.run_after <= now),
                            and_(IngestionJob.status == JobStatus.RUNNING.value, IngestionJob.locked_at < lease_cutoff),
                        )
                    )
                    .order_by(IngestionJob.run_after, IngestionJob.job_id)
                    .limit(1)
                    .with_for_update(skip_locked=True)
                )
            ).scalar_one_or_none()
            if job is None:
                return None
            if job.status == JobStatus.RUNNING.value:
                log.warning("job_lease_expired_reclaimed", extra={"job_id": job.job_id, "prev_worker": job.locked_by})
            job.status = JobStatus.RUNNING.value
            job.locked_at = now
            job.locked_by = self.worker_id
            job.attempts += 1
            claimed = (job.job_id, job.version_id, job.job_type, job.attempts, job.max_attempts)
            await s.commit()
            return claimed

    async def _finish(self, job_id: int, *, status: JobStatus, error: str | None = None, retry_in: float = 0) -> None:
        async with self.sm() as s:
            job = await s.get(IngestionJob, job_id)
            if job is None:
                return
            job.status = status.value
            job.last_error = error[:2000] if error else None
            job.locked_at = None
            job.locked_by = None
            if status == JobStatus.QUEUED:
                job.run_after = utcnow() + timedelta(seconds=retry_in)
            else:
                job.finished_at = utcnow()
            await s.commit()

    async def run_once(self) -> bool:
        """Process at most one job. Returns True if a job was processed."""
        claimed = await self._claim()
        if claimed is None:
            return False
        job_id, version_id, job_type, attempts, max_attempts = claimed
        log.info("job_started", extra={"job_id": job_id, "version_id": version_id, "type": job_type, "attempt": attempts})
        if attempts > max_attempts:  # crashed repeatedly while holding the lease
            await self.pipeline.mark_failed(version_id, "Processing repeatedly interrupted", final=True)
            await self._finish(job_id, status=JobStatus.FAILED, error="max attempts exceeded")
            return True
        try:
            await self.pipeline.run(version_id, reindex=job_type == JobType.REINDEX.value)
        except Exception as exc:
            permanent = isinstance(exc, (PermanentIngestionError, InvalidDocumentError))
            final = permanent or attempts >= max_attempts
            # User-facing message: only our own (safe) messages, never raw exception text.
            user_msg = exc.message if isinstance(exc, AppError) else "Internal processing error; the job will be retried"
            if final and not isinstance(exc, AppError):
                user_msg = "Internal processing error; contact the administrator"
            internal = f"{type(exc).__name__}: {str(exc)[:500]}"
            if permanent:
                log.warning("job_failed_permanent", extra={"job_id": job_id, "error": internal})
            else:
                log.exception("job_failed", extra={"job_id": job_id, "attempt": attempts, "final": final})
            await self.pipeline.mark_failed(version_id, user_msg, final=final)
            if final:
                await self._finish(job_id, status=JobStatus.FAILED, error=internal)
            else:
                await self._finish(
                    job_id, status=JobStatus.QUEUED, error=internal, retry_in=_BASE_BACKOFF_SECONDS * 2 ** (attempts - 1)
                )
            return True
        await self._finish(job_id, status=JobStatus.SUCCEEDED)
        log.info("job_succeeded", extra={"job_id": job_id, "version_id": version_id})
        return True

    async def run_forever(self, stop: asyncio.Event) -> None:
        log.info("worker_started", extra={"worker_id": self.worker_id})
        while not stop.is_set():
            try:
                worked = await self.run_once()
            except Exception:
                log.exception("worker_loop_error")  # e.g. database temporarily unavailable
                worked = False
            if not worked:
                try:
                    await asyncio.wait_for(stop.wait(), timeout=self.settings.worker_poll_interval_seconds)
                except TimeoutError:
                    pass
        log.info("worker_stopped", extra={"worker_id": self.worker_id})


async def _main() -> None:
    from app.container import build_container

    settings = get_settings()
    configure_logging(settings.log_level)
    container = build_container(settings)
    await container.vector_store.ensure_collection()
    await asyncio.to_thread(container.embedder.warmup)
    worker = IngestionWorker(settings, container.pipeline)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except (NotImplementedError, RuntimeError):  # Windows dev machines
            signal.signal(sig, lambda *_: stop.set())
    try:
        await worker.run_forever(stop)
    finally:
        await container.vector_store.close()
        await dispose_engine()


if __name__ == "__main__":
    asyncio.run(_main())
