"""Durable background work: ingestion job queue + domain-event outbox.

* ``IngestionJob`` - a PostgreSQL-backed job queue (``SELECT ... FOR UPDATE
  SKIP LOCKED``). No extra broker (Redis/RabbitMQ) is needed inside the
  company network, jobs survive restarts and crashed workers are recovered
  through a lease timeout.
* ``DomainEvent`` - transactional outbox. When a version becomes indexed,
  an event is written *in the same transaction*; Module (iv) Policy Conflict
  Detection consumes ``document.version.indexed`` to run conflict scans
  (UC-03 step 7 -> UC-06). This decouples the modules without losing events.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from sqlalchemy import ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, BigIntPK, JSONType, UTCDateTime, utcnow


class JobType(StrEnum):
    INGEST = "ingest"  # parse -> redact -> chunk -> embed -> index a new version
    REINDEX = "reindex"  # force re-embedding of the current version (e.g. embedding model changed)


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class IngestionJob(Base):
    __tablename__ = "ingestion_jobs"
    __table_args__ = (Index("ix_ingestion_jobs_status_run_after", "status", "run_after"),)

    job_id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.company_id", ondelete="CASCADE"))
    version_id: Mapped[int] = mapped_column(
        ForeignKey("document_versions.version_id", ondelete="CASCADE"), index=True
    )
    job_type: Mapped[str] = mapped_column(String(20), default=JobType.INGEST.value)
    status: Mapped[str] = mapped_column(String(20), default=JobStatus.QUEUED.value)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    run_after: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    locked_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    locked_by: Mapped[str | None] = mapped_column(String(100))
    last_error: Mapped[str | None] = mapped_column(String(2000))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime())


class DomainEvent(Base):
    __tablename__ = "domain_events"
    __table_args__ = (Index("ix_domain_events_type_consumed", "event_type", "consumed_at"),)

    event_id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.company_id", ondelete="CASCADE"))
    event_type: Mapped[str] = mapped_column(String(100))
    payload: Mapped[dict] = mapped_column(JSONType)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    consumed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    consumed_by: Mapped[str | None] = mapped_column(String(100))
