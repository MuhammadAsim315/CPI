"""Ingestion pipeline (UC-03, SRDS Table 25 state machine, Algorithm Viewpoint pseudo-code).

    UPLOADED -> PARSED -> REDACTED -> CHUNKED -> INDEXED
                                      (FAILED on a permanent error; an older version -> SUPERSEDED)

Key properties
--------------
* **Incremental re-indexing (FR-12, PR-02).** Every chunk has a content hash and a
  deterministic Qdrant point id. When a new version is ingested, chunks whose
  hash already exists in the current version keep their vectors; only new or
  changed chunks are embedded, and only removed chunks are deleted.
* **Atomic version switch.** New points are written with ``is_active=false``.
  Only after every stage succeeded is the new version activated, the old one
  superseded and ``documents.current_version`` moved - inside one DB
  transaction holding a row lock on the document. Retrieval therefore never
  sees a half-ingested version, and a failed upload of v2 leaves v1 serving.
* **Idempotent & retry-safe.** Re-running a job rebuilds the version's chunk
  rows and upserts the same point ids; nothing is duplicated.
* **Non-blocking.** CPU-heavy stages (PDF parsing, NER, embedding) run in a
  worker thread so the event loop stays responsive.
* **Observable.** Per-stage timings and counts are stored on the version.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.errors import AppError, InvalidDocumentError
from app.db.base import utcnow
from app.ingestion.chunking import ChunkDraft, SectionAwareChunker
from app.ingestion.embeddings import Embedder
from app.ingestion.pdf_parser import parse_pdf
from app.ingestion.redaction import Redactor
from app.ingestion.sparse import encode_document
from app.ingestion.storage import FileStore, StorageError
from app.ingestion.vector_store import VectorPoint, VectorStore, point_id
from app.models.document import Chunk, Document, DocumentStatus, DocumentVersion, IngestionStatus
from app.models.jobs import IngestionJob, JobType
from app.services.audit import AuditAction, EventType, emit_event, record_audit

log = logging.getLogger(__name__)

IN_PROGRESS_STATUSES = frozenset(
    {IngestionStatus.UPLOADED, IngestionStatus.PARSED, IngestionStatus.REDACTED, IngestionStatus.CHUNKED}
)


class PermanentIngestionError(AppError):
    """Retrying will not help (bad input, missing file, integrity failure)."""

    code = "ingestion_failed"


def embedding_text(title: str, heading: str, text: str) -> str:
    """Text that is actually embedded: title + section path give the vector context
    (a chunk under 'Eligibility' means little without knowing which policy)."""
    header = f"{title} > {heading}" if heading else title
    return f"{header}\n\n{text}"


def content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass(slots=True)
class _PreparedChunk:
    draft: ChunkDraft
    embed_text: str
    hash: str
    point_id: str


@dataclass(slots=True)
class IngestionReport:
    version_id: int
    chunks: int = 0
    embedded: int = 0
    reused: int = 0
    deleted: int = 0
    pii: dict[str, int] = field(default_factory=dict)
    timings_ms: dict[str, float] = field(default_factory=dict)


def build_payload(document: Document, version: DocumentVersion, chunk: Chunk, *, active: bool) -> dict[str, Any]:
    return {
        "company_id": str(document.company_id),
        "document_id": document.document_id,
        "version_no": version.version_no,
        "chunk_id": chunk.chunk_id,
        "chunk_index": chunk.chunk_index,
        "department_id": document.department_id,
        "company_wide": document.department_id is None,
        "classification": document.classification,
        "allowed_roles": document.allowed_role_ids,
        "is_active": active,
        "title": document.title,
        "heading_path": chunk.heading_path or "",
        "page_start": chunk.page_start,
        "page_end": chunk.page_end,
        "effective_date": version.effective_date.isoformat() if version.effective_date else None,
        "text": chunk.text,
    }


def permission_payload(document: Document) -> dict[str, Any]:
    """Subset of the payload that changes when an admin edits document metadata."""
    return {
        "department_id": document.department_id,
        "company_wide": document.department_id is None,
        "classification": document.classification,
        "allowed_roles": document.allowed_role_ids,
        "title": document.title,
    }


class IngestionPipeline:
    def __init__(
        self,
        *,
        settings: Settings,
        sessionmaker: async_sessionmaker[AsyncSession],
        file_store: FileStore,
        vector_store: VectorStore,
        redactor: Redactor,
        embedder: Embedder,
    ) -> None:
        self.settings = settings
        self.sm = sessionmaker
        self.files = file_store
        self.vectors = vector_store
        self.redactor = redactor
        self.embedder = embedder
        self.chunker = SectionAwareChunker(
            target_tokens=settings.chunk_target_tokens,
            overlap_tokens=settings.chunk_overlap_tokens,
            min_tokens=settings.chunk_min_tokens,
            token_counter=embedder.count_tokens,
        )

    # ------------------------------------------------------------------ run
    async def run(self, version_id: int, *, reindex: bool = False) -> IngestionReport:
        """Ingest one version. ``reindex=True`` re-processes an already indexed version
        (e.g. after a title change or embedding-model upgrade); unchanged vectors are reused."""
        report = IngestionReport(version_id=version_id)
        new_point_ids: list[str] = []
        try:
            async with self.sm() as s:
                version = await s.get(DocumentVersion, version_id)
                if version is None:
                    raise PermanentIngestionError(f"Version {version_id} not found")
                if version.ingestion_status == IngestionStatus.INDEXED and not reindex:
                    log.info("ingestion_skip_already_indexed", extra={"version_id": version_id})
                    return report
                document = await s.get(Document, version.document_id)
                assert document is not None
                if document.status != DocumentStatus.ACTIVE:
                    raise PermanentIngestionError("Document is archived")
                company_id, document_id, title = document.company_id, document.document_id, document.title
                storage_key = version.storage_key
                prev_refs = await self._active_refs(s, document)

            # ---- Stage 1: parse ------------------------------------------------
            t0 = time.perf_counter()
            try:
                data = await asyncio.to_thread(self.files.load, company_id, storage_key)
            except StorageError as exc:
                raise PermanentIngestionError(exc.message) from exc
            parsed = await asyncio.to_thread(parse_pdf, data, max_chars=self.settings.max_extracted_chars)
            del data
            report.timings_ms["parse"] = _ms(t0)
            await self._set_status(version_id, IngestionStatus.PARSED, page_count=parsed.page_count)

            # ---- Stage 2: PII redaction (before anything is chunked, stored or embedded)
            t0 = time.perf_counter()
            redaction = await asyncio.to_thread(self.redactor.redact_many, [b.text for b in parsed.blocks])
            for block, clean in zip(parsed.blocks, redaction.texts, strict=True):
                block.text = clean
            report.pii = dict(redaction.counts)
            report.timings_ms["redact"] = _ms(t0)
            redacted_text = "\n\n".join(b.text for b in parsed.blocks)
            await self._set_status(version_id, IngestionStatus.REDACTED, redacted_text=redacted_text)

            # ---- Stage 3: section-aware chunking + metadata --------------------
            t0 = time.perf_counter()
            drafts = await asyncio.to_thread(self.chunker.chunk, parsed.blocks, parsed.body_font_size)
            if not drafts:
                raise InvalidDocumentError("Document contains no indexable text", code="no_content")
            prepared = self._prepare(company_id, document_id, title, drafts)
            report.chunks = len(prepared)
            await self._store_chunks(version_id, prepared)
            report.timings_ms["chunk"] = _ms(t0)
            await self._set_status(version_id, IngestionStatus.CHUNKED)

            # ---- Stage 4: incremental embedding + indexing ---------------------
            t0 = time.perf_counter()
            wanted = {p.point_id for p in prepared}
            reusable = wanted & prev_refs
            if reusable:
                reusable &= await self.vectors.existing_ids(sorted(reusable))  # self-heal if Qdrant lost points
            to_embed = [p for p in prepared if p.point_id not in reusable]
            # duplicates inside one document share nothing (occurrence index differs), so ids are unique
            new_point_ids = [p.point_id for p in to_embed if p.point_id not in prev_refs]
            if to_embed:
                dense = await asyncio.to_thread(self.embedder.embed, [p.embed_text for p in to_embed])
                sparse = [encode_document(p.embed_text) for p in to_embed]
                await self.vectors.upsert(
                    [
                        VectorPoint(
                            id=p.point_id,
                            dense=d,
                            sparse=sp,
                            # Minimal INACTIVE payload: invisible to retrieval (and it carries no
                            # permission fields, so any permission filter fails closed) until
                            # _activate() writes the full payload.
                            payload={
                                "company_id": str(company_id),
                                "document_id": document_id,
                                "is_active": False,
                            },
                        )
                        for p, d, sp in zip(to_embed, dense, sparse, strict=True)
                    ]
                )
            report.embedded = len(to_embed)
            report.reused = len(reusable)
            report.timings_ms["embed_index"] = _ms(t0)

            # ---- Stage 5: atomic activation ------------------------------------
            t0 = time.perf_counter()
            report.deleted = await self._activate(version_id, prev_refs - wanted, report, title_used=title)
            report.timings_ms["activate"] = _ms(t0)
            report.timings_ms["total"] = round(sum(report.timings_ms.values()), 1)
            async with self.sm() as s:
                await s.execute(
                    update(DocumentVersion)
                    .where(DocumentVersion.version_id == version_id)
                    .values(stage_timings=report.timings_ms)
                )
                await s.commit()
            log.info(
                "ingestion_complete",
                extra={
                    "version_id": version_id,
                    "document_id": document_id,
                    "chunks": report.chunks,
                    "embedded": report.embedded,
                    "reused": report.reused,
                    "deleted": report.deleted,
                    "timings_ms": report.timings_ms,
                },
            )
            return report
        except Exception:
            if new_point_ids:  # never leave orphan (inactive) points behind
                try:
                    await self.vectors.delete_points(new_point_ids)
                except Exception:
                    log.warning("ingestion_cleanup_failed", extra={"version_id": version_id})
            raise

    # -------------------------------------------------------------- helpers
    def _prepare(self, company_id: int, document_id: int, title: str, drafts: list[ChunkDraft]) -> list[_PreparedChunk]:
        occurrences: Counter[str] = Counter()
        out: list[_PreparedChunk] = []
        for d in drafts:
            text = embedding_text(title, d.heading, d.text)
            h = content_hash(text)
            out.append(_PreparedChunk(d, text, h, point_id(company_id, document_id, h, occurrences[h])))
            occurrences[h] += 1
        return out

    @staticmethod
    async def _active_refs(s: AsyncSession, document: Document) -> set[str]:
        if document.current_version is None:
            return set()
        rows = await s.execute(
            select(Chunk.vector_ref)
            .join(DocumentVersion, DocumentVersion.version_id == Chunk.version_id)
            .where(DocumentVersion.document_id == document.document_id)
            .where(DocumentVersion.version_no == document.current_version)
        )
        return {r for (r,) in rows}

    async def _set_status(self, version_id: int, status: IngestionStatus, **values: Any) -> None:
        async with self.sm() as s:
            await s.execute(
                update(DocumentVersion)
                .where(DocumentVersion.version_id == version_id)
                .values(ingestion_status=status.value, **values)
            )
            await s.commit()

    async def _store_chunks(self, version_id: int, prepared: list[_PreparedChunk]) -> None:
        async with self.sm() as s:
            version = await s.get(DocumentVersion, version_id)
            document = await s.get(Document, version.document_id)  # type: ignore[union-attr]
            assert version is not None and document is not None
            await s.execute(delete(Chunk).where(Chunk.version_id == version_id))  # idempotent retry
            s.add_all(
                Chunk(
                    version_id=version_id,
                    document_id=document.document_id,
                    company_id=document.company_id,
                    chunk_index=p.draft.index,
                    text=p.draft.text,
                    heading_path=p.draft.heading[:1000] or None,
                    page_start=p.draft.page_start,
                    page_end=p.draft.page_end,
                    token_count=p.draft.token_count,
                    content_hash=p.hash,
                    department_id=document.department_id,
                    classification=document.classification,
                    allowed_roles=document.allowed_role_ids,
                    vector_ref=p.point_id,
                )
                for p in prepared
            )
            await s.commit()

    async def _activate(
        self, version_id: int, stale_refs: set[str], report: IngestionReport, *, title_used: str
    ) -> int:
        async with self.sm() as s:
            version = await s.get(DocumentVersion, version_id)
            assert version is not None
            # Row lock: serialises with metadata updates so permissions cannot race (PostgreSQL).
            document = (
                await s.execute(
                    select(Document).where(Document.document_id == version.document_id).with_for_update()
                )
            ).scalar_one()
            await s.refresh(document, attribute_names=["roles"])
            if document.status != DocumentStatus.ACTIVE:
                raise PermanentIngestionError("Document was archived during ingestion")

            chunks = (
                await s.execute(select(Chunk).where(Chunk.version_id == version_id).order_by(Chunk.chunk_index))
            ).scalars().all()
            # Refresh denormalised permission metadata from the locked, current document row.
            for c in chunks:
                c.department_id = document.department_id
                c.classification = document.classification
                c.allowed_roles = document.allowed_role_ids

            await self.vectors.set_payloads(
                {c.vector_ref: build_payload(document, version, c, active=True) for c in chunks}
            )
            if stale_refs:
                await self.vectors.delete_points(sorted(stale_refs))

            previous_no = document.current_version
            if previous_no is not None and previous_no != version.version_no:
                await s.execute(
                    update(DocumentVersion)
                    .where(DocumentVersion.document_id == document.document_id)
                    .where(DocumentVersion.version_no == previous_no)
                    .values(ingestion_status=IngestionStatus.SUPERSEDED.value)
                )
            # A newer version may already be current (only possible if an old job is re-run): never go backwards.
            if previous_no is None or version.version_no >= previous_no:
                document.current_version = version.version_no
            version.ingestion_status = IngestionStatus.INDEXED.value
            version.indexed_at = utcnow()
            version.error_message = None
            version.embedding_model = self.embedder.model_name
            version.stage_timings = report.timings_ms
            token_counts = [c.token_count for c in chunks]
            version.stats = {
                "chunks": report.chunks,
                "embedded": report.embedded,
                "reused": report.reused,
                "deleted": len(stale_refs),
                "pii_redacted": report.pii,
                "pii_total": sum(report.pii.values()),
                "avg_chunk_tokens": round(sum(token_counts) / len(token_counts), 1) if token_counts else 0,
                "max_chunk_tokens": max(token_counts, default=0),
            }
            record_audit(
                s,
                company_id=document.company_id,
                user_id=None,  # system action
                action=AuditAction.DOCUMENT_INDEXED,
                entity_id=document.document_id,
                details={"version_no": version.version_no, **version.stats},
            )
            emit_event(
                s,
                company_id=document.company_id,
                event_type=EventType.VERSION_INDEXED,
                payload={
                    "document_id": document.document_id,
                    "version_id": version.version_id,
                    "version_no": version.version_no,
                    "previous_version_no": previous_no,
                },
            )
            if document.title != title_used:
                # Title was edited while this version was processing; the title is part of the
                # embedded text, so schedule a (cheap, incremental) re-index of this version.
                s.add(
                    IngestionJob(
                        company_id=document.company_id,
                        version_id=version_id,
                        job_type=JobType.REINDEX.value,
                        max_attempts=self.settings.worker_job_max_attempts,
                    )
                )
            await s.commit()
            return len(stale_refs)

    async def mark_failed(self, version_id: int, message: str, *, final: bool) -> None:
        """Called by the worker. Non-final failures go back to UPLOADED (queued for retry)."""
        async with self.sm() as s:
            version = await s.get(DocumentVersion, version_id)
            if version is None:
                return
            document = await s.get(Document, version.document_id)
            is_current = document is not None and document.current_version == version.version_no
            if final:
                # A failed *re*-index keeps the current version serving (its old points were never touched).
                version.ingestion_status = (
                    IngestionStatus.INDEXED.value if is_current else IngestionStatus.FAILED.value
                )
                record_audit(
                    s,
                    company_id=version.company_id,
                    user_id=None,
                    action=AuditAction.INGESTION_FAILED,
                    entity_id=version.document_id,
                    details={"version_no": version.version_no, "error": message[:500]},
                )
            elif not is_current:
                version.ingestion_status = IngestionStatus.UPLOADED.value
            version.error_message = message[:2000]
            await s.commit()


def _ms(start: float) -> float:
    return round((time.perf_counter() - start) * 1000, 1)
