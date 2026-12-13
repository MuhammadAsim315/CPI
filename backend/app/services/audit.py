"""Audit trail (FR-06, SR-09) and domain-event outbox helpers.

Both are written in the *same transaction* as the change they describe, so an
action can never happen without its audit entry / event (and vice-versa).
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.audit import AuditLog
from app.models.jobs import DomainEvent


class AuditAction(StrEnum):
    DOCUMENT_UPLOADED = "document.uploaded"
    VERSION_UPLOADED = "document.version_uploaded"
    METADATA_UPDATED = "document.metadata_updated"
    DOCUMENT_ARCHIVED = "document.archived"
    DOCUMENT_INDEXED = "document.indexed"
    INGESTION_FAILED = "document.ingestion_failed"
    REINDEX_REQUESTED = "document.reindex_requested"
    FILE_DOWNLOADED = "document.file_downloaded"
    UPLOAD_REJECTED = "document.upload_rejected"
    # authentication / organisation (Module i baseline)
    ORG_CREATED = "org.created"
    USER_SIGNED_UP = "auth.signup"
    LOGIN = "auth.login"
    LOGIN_FAILED = "auth.login_failed"
    LOGOUT = "auth.logout"
    USER_UPDATED = "org.user_updated"
    DEPARTMENT_CREATED = "org.department_created"
    ROLE_CREATED = "org.role_created"
    JOIN_CODE_ROTATED = "org.join_code_rotated"


class EventType(StrEnum):
    """Outbox events. Consumers: Module (iv) Conflict Detection, Module (v) analytics."""

    VERSION_INDEXED = "document.version.indexed"  # -> run conflict detection (UC-03 step 7 / UC-06)
    METADATA_UPDATED = "document.metadata.updated"  # scope changed -> re-check conflicts
    DOCUMENT_ARCHIVED = "document.archived"  # -> close / dismiss open conflicts of this document


def record_audit(
    session: AsyncSession,
    *,
    company_id: int,
    user_id: int | None,
    action: AuditAction,
    entity_type: str = "document",
    entity_id: int | str | None = None,
    details: dict[str, Any] | None = None,
    ip_address: str | None = None,
) -> None:
    session.add(
        AuditLog(
            company_id=company_id,
            user_id=user_id,
            action=action.value,
            entity_type=entity_type,
            entity_id=str(entity_id) if entity_id is not None else None,
            details=details,
            ip_address=ip_address,
        )
    )


def emit_event(session: AsyncSession, *, company_id: int, event_type: EventType, payload: dict[str, Any]) -> None:
    session.add(DomainEvent(company_id=company_id, event_type=event_type.value, payload=payload))
