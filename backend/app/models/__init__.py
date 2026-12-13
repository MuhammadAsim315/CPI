"""Import every model so ``Base.metadata`` is complete (Alembic autogenerate, tests)."""

from app.models.audit import AuditLog
from app.models.document import (
    Chunk,
    Document,
    DocumentRole,
    DocumentStatus,
    DocumentVersion,
    IngestionStatus,
)
from app.models.jobs import DomainEvent, IngestionJob, JobStatus, JobType
from app.models.tenant import Classification, Company, Department, RevokedToken, Role, User

__all__ = [
    "AuditLog",
    "Chunk",
    "Classification",
    "Company",
    "Department",
    "Document",
    "DocumentRole",
    "DocumentStatus",
    "DocumentVersion",
    "DomainEvent",
    "IngestionJob",
    "IngestionStatus",
    "JobStatus",
    "JobType",
    "RevokedToken",
    "Role",
    "User",
]
