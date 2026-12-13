"""Document management use-cases (UC-03 upload/ingest, versioning, metadata, archive).

Security invariants enforced here (not in the routes, so every caller gets them):
* Tenant isolation (SR-08): every query is scoped by ``principal.company_id``
  taken from the verified token. Documents of other tenants behave as 404.
* Cross-tenant references are rejected: ``department_id`` and ``allowed_role_ids``
  must belong to the caller's company.
* Fail-closed permissions: at least one allowed role is mandatory.
* Every state change writes an audit entry in the same transaction (SR-09).
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any

from sqlalchemy import and_, exists, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import ConflictError, InvalidDocumentError, NotFoundError, ServiceUnavailableError
from app.core.security import Principal
from app.ingestion.pipeline import IN_PROGRESS_STATUSES, permission_payload
from app.ingestion.storage import FileStore
from app.ingestion.validation import ValidatedPdf
from app.ingestion.vector_store import VectorStore
from app.models.document import Chunk, Document, DocumentRole, DocumentStatus, DocumentVersion, IngestionStatus
from app.models.jobs import IngestionJob, JobStatus, JobType
from app.models.tenant import Department, Role
from app.schemas.documents import DocumentCreate, DocumentUpdate, VersionCreate
from app.services.audit import AuditAction, EventType, emit_event, record_audit
from app.services.permissions import can_access_document, sql_permission_clause

log = logging.getLogger(__name__)


@dataclass(slots=True)
class UploadResult:
    document: Document
    version: DocumentVersion
    job: IngestionJob


@dataclass(slots=True)
class ListFilters:
    status: str | None = DocumentStatus.ACTIVE.value
    department_id: int | None = None
    classification: int | None = None
    q: str | None = None


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class DocumentService:
    def __init__(self, session: AsyncSession, settings: Settings, files: FileStore, vectors: VectorStore) -> None:
        self.s = session
        self.settings = settings
        self.files = files
        self.vectors = vectors

    # ============================================================ validation
    async def _validate_scope(self, company_id: int, department_id: int | None, role_ids: list[int] | None) -> None:
        if department_id is not None:
            dept = await self.s.get(Department, department_id)
            if dept is None or dept.company_id != company_id:
                raise InvalidDocumentError("Unknown department", code="invalid_department")
        if role_ids is not None:
            found = set(
                (
                    await self.s.execute(
                        select(Role.role_id).where(Role.company_id == company_id, Role.role_id.in_(role_ids))
                    )
                ).scalars()
            )
            missing = sorted(set(role_ids) - found)
            if missing:
                raise InvalidDocumentError(f"Unknown role id(s): {missing}", code="invalid_roles")

    async def _get_document(self, principal: Principal, document_id: int, *, lock: bool = False) -> Document:
        stmt = select(Document).where(
            Document.document_id == document_id, Document.company_id == principal.company_id
        )
        if lock:
            stmt = stmt.with_for_update()
        doc = (await self.s.execute(stmt)).scalar_one_or_none()
        if doc is None:
            raise NotFoundError("Document not found")
        return doc

    async def _has_pending_work(self, document_id: int) -> bool:
        pending_job = exists(
            select(IngestionJob.job_id)
            .join(DocumentVersion, DocumentVersion.version_id == IngestionJob.version_id)
            .where(
                DocumentVersion.document_id == document_id,
                IngestionJob.status.in_([JobStatus.QUEUED.value, JobStatus.RUNNING.value]),
            )
        )
        pending_version = exists(
            select(DocumentVersion.version_id).where(
                DocumentVersion.document_id == document_id,
                DocumentVersion.ingestion_status.in_([s.value for s in IN_PROGRESS_STATUSES]),
            )
        )
        return bool((await self.s.execute(select(or_(pending_job, pending_version)))).scalar())

    def _new_job(self, company_id: int, version_id: int, job_type: JobType) -> IngestionJob:
        job = IngestionJob(
            company_id=company_id,
            version_id=version_id,
            job_type=job_type.value,
            max_attempts=self.settings.worker_job_max_attempts,
        )
        self.s.add(job)
        return job

    async def _store_file(self, company_id: int, data: bytes) -> str:
        # Encryption + fsync of up to 25 MB: keep it off the event loop.
        return await asyncio.to_thread(self.files.save, company_id, data)

    # ================================================================ create
    async def create_document(
        self, principal: Principal, meta: DocumentCreate, pdf: ValidatedPdf, data: bytes, ip: str | None
    ) -> UploadResult:
        await self._validate_scope(principal.company_id, meta.department_id, meta.allowed_role_ids)

        duplicate = (
            await self.s.execute(
                select(Document.document_id, Document.title)
                .join(DocumentVersion, DocumentVersion.document_id == Document.document_id)
                .where(
                    Document.company_id == principal.company_id,
                    Document.status == DocumentStatus.ACTIVE.value,
                    DocumentVersion.file_sha256 == pdf.sha256,
                    DocumentVersion.ingestion_status != IngestionStatus.FAILED.value,
                )
                .limit(1)
            )
        ).first()
        if duplicate:
            raise ConflictError(
                f"This file was already uploaded as document {duplicate.document_id} ('{duplicate.title}')",
                code="duplicate_file",
            )

        storage_key = await self._store_file(principal.company_id, data)
        try:
            doc = Document(
                company_id=principal.company_id,
                department_id=meta.department_id,
                title=meta.title,
                description=meta.description,
                classification=int(meta.classification),
                latest_version_no=1,
                status=DocumentStatus.ACTIVE.value,
                created_by=principal.user_id,
                roles=[DocumentRole(role_id=r) for r in meta.allowed_role_ids],
            )
            self.s.add(doc)
            await self.s.flush()
            version = DocumentVersion(
                document_id=doc.document_id,
                company_id=principal.company_id,
                version_no=1,
                uploaded_by=principal.user_id,
                ingestion_status=IngestionStatus.UPLOADED.value,
                effective_date=meta.effective_date,
                change_note=meta.change_note,
                original_filename=pdf.safe_filename,
                file_sha256=pdf.sha256,
                file_size=pdf.size,
                storage_key=storage_key,
                page_count=pdf.page_count,
            )
            self.s.add(version)
            await self.s.flush()
            job = self._new_job(principal.company_id, version.version_id, JobType.INGEST)
            record_audit(
                self.s,
                company_id=principal.company_id,
                user_id=principal.user_id,
                action=AuditAction.DOCUMENT_UPLOADED,
                entity_id=doc.document_id,
                ip_address=ip,
                details={
                    "title": doc.title,
                    "version_no": 1,
                    "classification": doc.classification,
                    "department_id": doc.department_id,
                    "allowed_role_ids": meta.allowed_role_ids,
                    "file_sha256": pdf.sha256,
                    "size": pdf.size,
                },
            )
            await self.s.commit()
        except Exception:
            await self.s.rollback()
            self.files.delete(principal.company_id, storage_key)  # compensate: no orphan files
            raise
        return UploadResult(doc, version, job)

    async def add_version(
        self,
        principal: Principal,
        document_id: int,
        meta: VersionCreate,
        pdf: ValidatedPdf,
        data: bytes,
        ip: str | None,
    ) -> UploadResult:
        doc = await self._get_document(principal, document_id, lock=True)
        if doc.status != DocumentStatus.ACTIVE.value:
            raise ConflictError("Document is archived", code="document_archived")
        if await self._has_pending_work(document_id):
            raise ConflictError(
                "A version of this document is still being processed; wait until it completes",
                code="ingestion_in_progress",
            )
        same = (
            await self.s.execute(
                select(DocumentVersion.version_no).where(
                    DocumentVersion.document_id == document_id,
                    DocumentVersion.file_sha256 == pdf.sha256,
                    DocumentVersion.ingestion_status != IngestionStatus.FAILED.value,
                )
            )
        ).scalars().first()
        if same is not None:
            raise ConflictError(f"File is identical to version {same}", code="duplicate_version")

        storage_key = await self._store_file(principal.company_id, data)
        try:
            doc.latest_version_no += 1
            version = DocumentVersion(
                document_id=doc.document_id,
                company_id=principal.company_id,
                version_no=doc.latest_version_no,
                uploaded_by=principal.user_id,
                ingestion_status=IngestionStatus.UPLOADED.value,
                effective_date=meta.effective_date,
                change_note=meta.change_note,
                original_filename=pdf.safe_filename,
                file_sha256=pdf.sha256,
                file_size=pdf.size,
                storage_key=storage_key,
                page_count=pdf.page_count,
            )
            self.s.add(version)
            await self.s.flush()
            job = self._new_job(principal.company_id, version.version_id, JobType.INGEST)
            record_audit(
                self.s,
                company_id=principal.company_id,
                user_id=principal.user_id,
                action=AuditAction.VERSION_UPLOADED,
                entity_id=doc.document_id,
                ip_address=ip,
                details={"version_no": version.version_no, "file_sha256": pdf.sha256, "change_note": meta.change_note},
            )
            await self.s.commit()
        except Exception:
            await self.s.rollback()
            self.files.delete(principal.company_id, storage_key)
            raise
        return UploadResult(doc, version, job)

    # ============================================================== metadata
    async def update_metadata(
        self, principal: Principal, document_id: int, patch: DocumentUpdate, ip: str | None
    ) -> Document:
        doc = await self._get_document(principal, document_id, lock=True)
        if doc.status != DocumentStatus.ACTIVE.value:
            raise ConflictError("Document is archived", code="document_archived")
        fields = patch.model_fields_set
        if not fields:
            return doc
        if "title" in fields and patch.title is None:
            raise InvalidDocumentError("title cannot be null")
        if "classification" in fields and patch.classification is None:
            raise InvalidDocumentError("classification cannot be null")
        if "allowed_role_ids" in fields and patch.allowed_role_ids is None:
            raise InvalidDocumentError("allowed_role_ids cannot be null (at least one role is required)")
        await self._validate_scope(
            principal.company_id,
            patch.department_id if "department_id" in fields else None,
            patch.allowed_role_ids if "allowed_role_ids" in fields else None,
        )

        before = self._snapshot(doc)
        title_changed = "title" in fields and patch.title != doc.title
        if "title" in fields:
            doc.title = patch.title  # type: ignore[assignment]
        if "description" in fields:
            doc.description = patch.description
        if "department_id" in fields:
            doc.department_id = patch.department_id
        if "classification" in fields:
            doc.classification = int(patch.classification)  # type: ignore[arg-type]
        if "allowed_role_ids" in fields:
            doc.roles = [DocumentRole(role_id=r) for r in patch.allowed_role_ids]  # type: ignore[union-attr]
        await self.s.flush()
        after = self._snapshot(doc)
        changed = {k: {"from": before[k], "to": after[k]} for k in after if before[k] != after[k]}
        if not changed:
            await self.s.rollback()
            return doc

        permission_changed = any(k in changed for k in ("department_id", "classification", "allowed_role_ids"))
        if permission_changed:
            await self.s.execute(
                update(Chunk)
                .where(Chunk.document_id == doc.document_id)
                .values(
                    department_id=doc.department_id,
                    classification=doc.classification,
                    allowed_roles=doc.allowed_role_ids,
                )
            )
        pending = await self._has_pending_work(document_id)
        if title_changed and doc.current_version is not None and not pending:
            current = (
                await self.s.execute(
                    select(DocumentVersion.version_id).where(
                        DocumentVersion.document_id == doc.document_id,
                        DocumentVersion.version_no == doc.current_version,
                    )
                )
            ).scalar_one()
            self._new_job(principal.company_id, current, JobType.REINDEX)

        record_audit(
            self.s,
            company_id=principal.company_id,
            user_id=principal.user_id,
            action=AuditAction.METADATA_UPDATED,
            entity_id=doc.document_id,
            ip_address=ip,
            details={"changes": changed},
        )
        if permission_changed:
            emit_event(
                self.s,
                company_id=principal.company_id,
                event_type=EventType.METADATA_UPDATED,
                payload={"document_id": doc.document_id, "changes": list(changed)},
            )

        # Security-critical ordering: the vector payload (what retrieval filters on) is
        # updated BEFORE the DB commit. If Qdrant fails, the DB change is rolled back so
        # both stores keep the old - consistent - permissions.
        if doc.current_version is not None or pending:
            try:
                await self.vectors.set_document_payload(doc.company_id, doc.document_id, permission_payload(doc))
            except Exception as exc:
                await self.s.rollback()
                log.exception("vector_payload_update_failed", extra={"document_id": document_id})
                raise ServiceUnavailableError("Search index unavailable; metadata was not changed") from exc
        try:
            await self.s.commit()
        except Exception:
            # Compensate: restore the old permission payload in Qdrant.
            await self.vectors.set_document_payload(
                doc.company_id,
                doc.document_id,
                {
                    "department_id": before["department_id"],
                    "company_wide": before["department_id"] is None,
                    "classification": before["classification"],
                    "allowed_roles": before["allowed_role_ids"],
                    "title": before["title"],
                },
            )
            raise
        await self.s.refresh(doc)
        return doc

    @staticmethod
    def _snapshot(doc: Document) -> dict[str, Any]:
        return {
            "title": doc.title,
            "description": doc.description,
            "department_id": doc.department_id,
            "classification": doc.classification,
            "allowed_role_ids": doc.allowed_role_ids,
        }

    # =============================================================== archive
    async def archive(self, principal: Principal, document_id: int, ip: str | None) -> None:
        doc = await self._get_document(principal, document_id, lock=True)
        if doc.status == DocumentStatus.ARCHIVED.value:
            return
        doc.status = DocumentStatus.ARCHIVED.value
        await self.s.execute(
            update(IngestionJob)
            .where(
                IngestionJob.status == JobStatus.QUEUED.value,
                IngestionJob.version_id.in_(
                    select(DocumentVersion.version_id).where(DocumentVersion.document_id == document_id)
                ),
            )
            .values(status=JobStatus.FAILED.value, last_error="document archived")
        )
        record_audit(
            self.s,
            company_id=principal.company_id,
            user_id=principal.user_id,
            action=AuditAction.DOCUMENT_ARCHIVED,
            entity_id=doc.document_id,
            ip_address=ip,
            details={"title": doc.title, "current_version": doc.current_version},
        )
        emit_event(
            self.s,
            company_id=principal.company_id,
            event_type=EventType.DOCUMENT_ARCHIVED,
            payload={"document_id": doc.document_id},
        )
        # Remove from the search index first: an archived policy must never be retrieved again.
        try:
            await self.vectors.delete_document(doc.company_id, doc.document_id)
        except Exception as exc:
            await self.s.rollback()
            raise ServiceUnavailableError("Search index unavailable; document was not archived") from exc
        await self.s.commit()

    async def request_reindex(self, principal: Principal, document_id: int, ip: str | None) -> IngestionJob:
        doc = await self._get_document(principal, document_id, lock=True)
        if doc.status != DocumentStatus.ACTIVE.value or doc.current_version is None:
            raise ConflictError("Only active, indexed documents can be re-indexed", code="not_indexed")
        if await self._has_pending_work(document_id):
            raise ConflictError("Document is already being processed", code="ingestion_in_progress")
        version_id = (
            await self.s.execute(
                select(DocumentVersion.version_id).where(
                    DocumentVersion.document_id == document_id, DocumentVersion.version_no == doc.current_version
                )
            )
        ).scalar_one()
        job = self._new_job(principal.company_id, version_id, JobType.REINDEX)
        record_audit(
            self.s,
            company_id=principal.company_id,
            user_id=principal.user_id,
            action=AuditAction.REINDEX_REQUESTED,
            entity_id=document_id,
            ip_address=ip,
            details={"version_no": doc.current_version},
        )
        await self.s.commit()
        return job

    # ================================================================= reads
    async def get_accessible(self, principal: Principal, document_id: int) -> Document:
        doc = await self._get_document(principal, document_id)
        if not can_access_document(principal, doc):
            raise NotFoundError("Document not found")  # 404, not 403: do not reveal existence
        return doc

    async def list_documents(
        self, principal: Principal, filters: ListFilters, page: int, page_size: int
    ) -> tuple[list[Document], int, dict[int, DocumentVersion]]:
        conditions = [sql_permission_clause(principal)]
        if principal.is_admin and filters.status:
            conditions.append(Document.status == filters.status)
        if filters.department_id is not None:
            conditions.append(Document.department_id == filters.department_id)
        if filters.classification is not None:
            conditions.append(Document.classification == filters.classification)
        if filters.q:
            conditions.append(Document.title.ilike(f"%{_escape_like(filters.q)}%", escape="\\"))
        where = and_(*conditions)
        total = (await self.s.execute(select(func.count()).select_from(Document).where(where))).scalar_one()
        docs = list(
            (
                await self.s.execute(
                    select(Document)
                    .where(where)
                    .order_by(Document.updated_at.desc(), Document.document_id.desc())
                    .offset((page - 1) * page_size)
                    .limit(page_size)
                )
            ).scalars()
        )
        # Admins see the latest upload (incl. in-progress); employees see the current indexed version.
        wanted = {
            d.document_id: (d.latest_version_no if principal.is_admin else d.current_version) for d in docs
        }
        versions: dict[int, DocumentVersion] = {}
        if docs:
            rows = await self.s.execute(
                select(DocumentVersion).where(DocumentVersion.document_id.in_(list(wanted)))
            )
            for v in rows.scalars():
                if wanted.get(v.document_id) == v.version_no:
                    versions[v.document_id] = v
        return docs, total, versions

    async def get_versions(self, principal: Principal, document_id: int) -> tuple[Document, list[DocumentVersion]]:
        doc = await self._get_document(principal, document_id)
        versions = list(
            (
                await self.s.execute(
                    select(DocumentVersion)
                    .where(DocumentVersion.document_id == document_id)
                    .order_by(DocumentVersion.version_no.desc())
                )
            ).scalars()
        )
        return doc, versions

    async def get_version(self, principal: Principal, document_id: int, version_no: int) -> DocumentVersion:
        await self._get_document(principal, document_id)
        version = (
            await self.s.execute(
                select(DocumentVersion).where(
                    DocumentVersion.document_id == document_id, DocumentVersion.version_no == version_no
                )
            )
        ).scalar_one_or_none()
        if version is None:
            raise NotFoundError("Version not found")
        return version

    async def list_chunks(
        self, principal: Principal, document_id: int, version_no: int, offset: int, limit: int
    ) -> tuple[list[Chunk], int]:
        version = await self.get_version(principal, document_id, version_no)
        total = (
            await self.s.execute(select(func.count()).select_from(Chunk).where(Chunk.version_id == version.version_id))
        ).scalar_one()
        chunks = list(
            (
                await self.s.execute(
                    select(Chunk)
                    .where(Chunk.version_id == version.version_id)
                    .order_by(Chunk.chunk_index)
                    .offset(offset)
                    .limit(limit)
                )
            ).scalars()
        )
        return chunks, total

    async def read_original(
        self, principal: Principal, document_id: int, version_no: int, ip: str | None
    ) -> tuple[bytes, str]:
        version = await self.get_version(principal, document_id, version_no)
        data = await asyncio.to_thread(self.files.load, principal.company_id, version.storage_key)
        record_audit(
            self.s,
            company_id=principal.company_id,
            user_id=principal.user_id,
            action=AuditAction.FILE_DOWNLOADED,
            entity_id=document_id,
            ip_address=ip,
            details={"version_no": version_no},
        )
        await self.s.commit()
        return data, version.original_filename

    async def current_content(self, principal: Principal, document_id: int) -> tuple[Document, DocumentVersion]:
        doc = await self.get_accessible(principal, document_id)
        if doc.current_version is None:
            raise NotFoundError("Document has no indexed version yet")
        version = await self.get_version(principal, document_id, doc.current_version)
        return doc, version

