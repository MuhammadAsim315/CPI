"""Module (ii) entities: Document, DocumentRole, DocumentVersion, Chunk.

Mirrors SRDS Figure 5 / Figure 8 with the additional columns required for
security (tenant scoping), integrity (hashes), incremental re-indexing and
observability (stage timings / stats).
"""

from __future__ import annotations

from datetime import date, datetime
from enum import StrEnum

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, BigIntPK, JSONType, UTCDateTime, utcnow


class DocumentStatus(StrEnum):
    ACTIVE = "active"
    ARCHIVED = "archived"


class IngestionStatus(StrEnum):
    """SRDS Table 25 - document ingestion state machine (+ terminal states)."""

    UPLOADED = "uploaded"
    PARSED = "parsed"
    REDACTED = "redacted"
    CHUNKED = "chunked"
    INDEXED = "indexed"
    FAILED = "failed"
    SUPERSEDED = "superseded"  # an older version after a newer one became current


class Document(Base):
    __tablename__ = "documents"
    __table_args__ = (
        CheckConstraint("classification BETWEEN 0 AND 3", name="classification_range"),
        Index("ix_documents_company_status", "company_id", "status"),
    )

    document_id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.company_id", ondelete="CASCADE"), index=True)
    # NULL department == company-wide policy (applies to every department)
    department_id: Mapped[int | None] = mapped_column(
        ForeignKey("departments.department_id", ondelete="RESTRICT"), index=True
    )
    title: Mapped[str] = mapped_column(String(300))
    description: Mapped[str | None] = mapped_column(Text)
    classification: Mapped[int] = mapped_column(Integer)
    # version_no of the version that is currently indexed/served (NULL until first success)
    current_version: Mapped[int | None] = mapped_column(Integer)
    latest_version_no: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(20), default=DocumentStatus.ACTIVE.value)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.user_id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)

    roles: Mapped[list["DocumentRole"]] = relationship(
        back_populates="document", cascade="all, delete-orphan", lazy="selectin"
    )
    versions: Mapped[list["DocumentVersion"]] = relationship(
        back_populates="document", cascade="all, delete-orphan", order_by="DocumentVersion.version_no"
    )

    @property
    def allowed_role_ids(self) -> list[int]:
        return sorted(r.role_id for r in self.roles)


class DocumentRole(Base):
    """ER: DOCUMENTROLE - which roles are permitted to access a document."""

    __tablename__ = "document_roles"

    document_id: Mapped[int] = mapped_column(
        ForeignKey("documents.document_id", ondelete="CASCADE"), primary_key=True
    )
    role_id: Mapped[int] = mapped_column(ForeignKey("roles.role_id", ondelete="CASCADE"), primary_key=True)

    document: Mapped[Document] = relationship(back_populates="roles")


class DocumentVersion(Base):
    __tablename__ = "document_versions"
    __table_args__ = (
        UniqueConstraint("document_id", "version_no", name="uq_document_versions_doc_version"),
        Index("ix_document_versions_doc_sha", "document_id", "file_sha256"),
        Index("ix_document_versions_company_status", "company_id", "ingestion_status"),
    )

    version_id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.document_id", ondelete="CASCADE"))
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.company_id", ondelete="CASCADE"))
    version_no: Mapped[int] = mapped_column(Integer)
    uploaded_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    uploaded_by: Mapped[int | None] = mapped_column(ForeignKey("users.user_id", ondelete="SET NULL"))
    ingestion_status: Mapped[str] = mapped_column(String(20), default=IngestionStatus.UPLOADED.value)
    effective_date: Mapped[date | None] = mapped_column(Date)
    change_note: Mapped[str | None] = mapped_column(String(1000))

    # Original file (stored encrypted, see app.ingestion.storage)
    original_filename: Mapped[str] = mapped_column(String(255))
    file_sha256: Mapped[str] = mapped_column(String(64))
    file_size: Mapped[int] = mapped_column(BigInteger)
    storage_key: Mapped[str] = mapped_column(String(100))
    page_count: Mapped[int | None] = mapped_column(Integer)

    # Pipeline bookkeeping
    embedding_model: Mapped[str | None] = mapped_column(String(200))
    error_message: Mapped[str | None] = mapped_column(String(2000))
    stage_timings: Mapped[dict | None] = mapped_column(JSONType)  # {"parse_ms": .., "redact_ms": ..}
    stats: Mapped[dict | None] = mapped_column(JSONType)  # chunk / reuse / PII counts
    redacted_text: Mapped[str | None] = mapped_column(Text)  # PII-free full text (for policy library view)
    indexed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())

    document: Mapped[Document] = relationship(back_populates="versions")
    chunks: Mapped[list["Chunk"]] = relationship(
        back_populates="version", cascade="all, delete-orphan", order_by="Chunk.chunk_index"
    )


class Chunk(Base):
    """ER: CHUNK. Permission metadata is denormalised onto each chunk (SRDS FR-10)
    and mirrored into the Qdrant payload so Module (iii) can filter inside the
    vector query (FR-14 / SR-01)."""

    __tablename__ = "chunks"
    __table_args__ = (
        UniqueConstraint("version_id", "chunk_index", name="uq_chunks_version_index"),
        Index("ix_chunks_document_hash", "document_id", "content_hash"),
        Index("ix_chunks_company", "company_id"),
    )

    chunk_id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    version_id: Mapped[int] = mapped_column(ForeignKey("document_versions.version_id", ondelete="CASCADE"))
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.document_id", ondelete="CASCADE"))
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.company_id", ondelete="CASCADE"))
    chunk_index: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    heading_path: Mapped[str | None] = mapped_column(String(1000))
    page_start: Mapped[int] = mapped_column(Integer)
    page_end: Mapped[int] = mapped_column(Integer)
    token_count: Mapped[int] = mapped_column(Integer)
    content_hash: Mapped[str] = mapped_column(String(64))
    # Denormalised permission metadata (FR-10)
    department_id: Mapped[int | None] = mapped_column(BigInteger)
    classification: Mapped[int] = mapped_column(Integer)
    allowed_roles: Mapped[list] = mapped_column(JSONType)
    # Qdrant point id (ER: vector_ref / embeddingRef)
    vector_ref: Mapped[str] = mapped_column(String(36))

    version: Mapped[DocumentVersion] = relationship(back_populates="chunks")
