"""Document Management & Ingestion API (Module ii).

Admin (HR/Admin) endpoints implement UC-03 and document lifecycle management;
the read endpoints serve the policy library (UC-04) with the shared
permission rule.
"""

from __future__ import annotations

import asyncio
from datetime import date
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, File, Form, Query, Request, Response, UploadFile, status
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError

from app.api.deps import AdminDep, ContainerDep, DocumentServiceDep, PrincipalDep, SessionDep, client_ip
from app.core.errors import InvalidDocumentError, PayloadTooLargeError
from app.core.ratelimit import limiter
from app.core.security import Principal
from app.ingestion.validation import ValidatedPdf, validate_pdf
from app.models.document import Document, DocumentVersion
from app.models.tenant import Classification
from app.schemas.documents import (
    ChunkOut,
    DocumentContent,
    DocumentCreate,
    DocumentDetail,
    DocumentOut,
    DocumentPage,
    DocumentUpdate,
    UploadAccepted,
    VersionCreate,
    VersionDetail,
    VersionSummary,
)
from app.services.audit import AuditAction, record_audit
from app.services.documents import ListFilters, UploadResult

router = APIRouter(prefix="/documents", tags=["documents"])

_READ_CHUNK = 1024 * 1024


# ----------------------------------------------------------------- helpers
def _to_out(doc: Document, version: DocumentVersion | None) -> DocumentOut:
    return DocumentOut(
        document_id=doc.document_id,
        title=doc.title,
        description=doc.description,
        department_id=doc.department_id,
        classification=doc.classification,
        classification_label=Classification(doc.classification).name.lower(),
        allowed_role_ids=doc.allowed_role_ids,
        status=doc.status,
        current_version=doc.current_version,
        latest_version_no=doc.latest_version_no,
        created_at=doc.created_at,
        updated_at=doc.updated_at,
        latest_version=VersionSummary.model_validate(version) if version else None,
    )


def _parse_role_ids(raw: list[str]) -> list[int]:
    """Accept repeated form fields (1, 2) and/or comma-separated values ("1,2")."""
    ids: list[int] = []
    for item in raw:
        for part in item.split(","):
            part = part.strip()
            if not part:
                continue
            if not part.isdigit():
                raise RequestValidationError(
                    [{"loc": ("body", "allowed_role_ids"), "msg": "must be integers", "type": "value_error"}]
                )
            ids.append(int(part))
    return ids


def _model(cls, **data):  # type: ignore[no-untyped-def]
    try:
        return cls(**data)
    except ValidationError as exc:
        raise RequestValidationError(exc.errors()) from exc


async def _read_and_validate(
    request: Request, file: UploadFile, container: ContainerDep, principal: Principal, session: SessionDep
) -> tuple[ValidatedPdf, bytes]:
    settings = container.settings
    buf = bytearray()
    while chunk := await file.read(_READ_CHUNK):
        buf.extend(chunk)
        if len(buf) > settings.max_upload_bytes:
            raise PayloadTooLargeError(f"File exceeds {settings.max_upload_mb} MB limit")
    data = bytes(buf)
    try:
        pdf = await asyncio.to_thread(validate_pdf, data, file.filename, file.content_type, settings)
    except InvalidDocumentError as exc:
        # Rejected uploads are security-relevant (e.g. disguised executables): audit them.
        record_audit(
            session,
            company_id=principal.company_id,
            user_id=principal.user_id,
            action=AuditAction.UPLOAD_REJECTED,
            ip_address=client_ip(request),
            details={"reason": exc.code, "filename": (file.filename or "")[:255], "size": len(data)},
        )
        await session.commit()
        raise
    return pdf, data


def _accepted(response: Response, result: UploadResult) -> UploadAccepted:
    url = f"/api/v1/documents/{result.document.document_id}/versions/{result.version.version_no}"
    response.headers["Location"] = url
    return UploadAccepted(
        document_id=result.document.document_id,
        version_id=result.version.version_id,
        version_no=result.version.version_no,
        ingestion_status=result.version.ingestion_status,
        job_id=result.job.job_id,
        status_url=url,
    )


# ------------------------------------------------------------------ upload
@router.post(
    "",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=UploadAccepted,
    summary="Upload a new policy document (UC-03)",
    description="Validates and stores the PDF, then queues it for parsing, PII redaction, "
    "chunking and indexing. Poll `status_url` for progress.",
)
async def upload_document(
    request: Request,
    response: Response,
    principal: AdminDep,
    container: ContainerDep,
    session: SessionDep,
    service: DocumentServiceDep,
    file: Annotated[UploadFile, File(description="PDF document")],
    title: Annotated[str, Form(max_length=300)],
    classification: Annotated[str, Form(description="public | internal | confidential | restricted, or 0-3")],
    allowed_role_ids: Annotated[list[str], Form(description="Role ids permitted to access the document")],
    department_id: Annotated[int | None, Form(description="Omit for a company-wide policy")] = None,
    description: Annotated[str | None, Form(max_length=2000)] = None,
    effective_date: Annotated[date | None, Form()] = None,
    change_note: Annotated[str | None, Form(max_length=1000)] = None,
) -> UploadAccepted:
    limiter.check(f"upload:{principal.user_id}", container.settings.upload_rate_limit_per_minute)
    meta = _model(
        DocumentCreate,
        title=title,
        classification=classification,
        allowed_role_ids=_parse_role_ids(allowed_role_ids),
        department_id=department_id,
        description=description,
        effective_date=effective_date,
        change_note=change_note,
    )
    pdf, data = await _read_and_validate(request, file, container, principal, session)
    result = await service.create_document(principal, meta, pdf, data, client_ip(request))
    return _accepted(response, result)


@router.post(
    "/{document_id}/versions",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=UploadAccepted,
    summary="Upload a new version of a document (incremental re-indexing)",
)
async def upload_version(
    document_id: int,
    request: Request,
    response: Response,
    principal: AdminDep,
    container: ContainerDep,
    session: SessionDep,
    service: DocumentServiceDep,
    file: Annotated[UploadFile, File(description="PDF document")],
    effective_date: Annotated[date | None, Form()] = None,
    change_note: Annotated[str | None, Form(max_length=1000)] = None,
) -> UploadAccepted:
    limiter.check(f"upload:{principal.user_id}", container.settings.upload_rate_limit_per_minute)
    meta = _model(VersionCreate, effective_date=effective_date, change_note=change_note)
    pdf, data = await _read_and_validate(request, file, container, principal, session)
    result = await service.add_version(principal, document_id, meta, pdf, data, client_ip(request))
    return _accepted(response, result)


# ------------------------------------------------------------------- reads
@router.get("", response_model=DocumentPage, summary="List documents (admins: all; employees: permitted only)")
async def list_documents(
    principal: PrincipalDep,
    service: DocumentServiceDep,
    page: Annotated[int, Query(ge=1, le=10_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    status_filter: Annotated[str | None, Query(alias="status", pattern="^(active|archived)$")] = "active",
    department_id: Annotated[int | None, Query(gt=0)] = None,
    classification: Annotated[int | None, Query(ge=0, le=3)] = None,
    q: Annotated[str | None, Query(max_length=100)] = None,
) -> DocumentPage:
    docs, total, versions = await service.list_documents(
        principal,
        ListFilters(status=status_filter, department_id=department_id, classification=classification, q=q),
        page,
        page_size,
    )
    return DocumentPage(
        items=[_to_out(d, versions.get(d.document_id)) for d in docs], total=total, page=page, page_size=page_size
    )


@router.get("/{document_id}", response_model=DocumentDetail | DocumentOut, summary="Document details")
async def get_document(
    document_id: int, principal: PrincipalDep, service: DocumentServiceDep
) -> DocumentDetail | DocumentOut:
    if principal.is_admin:
        doc, versions = await service.get_versions(principal, document_id)
        out = _to_out(doc, versions[0] if versions else None)
        return DocumentDetail(**out.model_dump(), versions=[VersionDetail.model_validate(v) for v in versions])
    doc = await service.get_accessible(principal, document_id)
    current = await service.get_version(principal, document_id, doc.current_version)  # type: ignore[arg-type]
    return _to_out(doc, current)


@router.get(
    "/{document_id}/content",
    response_model=DocumentContent,
    summary="PII-redacted text of the current version (policy library viewer)",
)
async def get_content(document_id: int, principal: PrincipalDep, service: DocumentServiceDep) -> DocumentContent:
    doc, version = await service.current_content(principal, document_id)
    return DocumentContent(
        document_id=doc.document_id,
        title=doc.title,
        version_no=version.version_no,
        effective_date=version.effective_date,
        text=version.redacted_text or "",
    )


@router.get("/{document_id}/versions", response_model=list[VersionDetail], summary="Version history")
async def list_versions(document_id: int, principal: AdminDep, service: DocumentServiceDep) -> list[VersionDetail]:
    _, versions = await service.get_versions(principal, document_id)
    return [VersionDetail.model_validate(v) for v in versions]


@router.get(
    "/{document_id}/versions/{version_no}",
    response_model=VersionDetail,
    summary="Version status / ingestion progress (poll after upload)",
)
async def get_version(
    document_id: int, version_no: int, principal: AdminDep, service: DocumentServiceDep
) -> VersionDetail:
    return VersionDetail.model_validate(await service.get_version(principal, document_id, version_no))


@router.get("/{document_id}/versions/{version_no}/chunks", summary="Inspect the chunks of a version")
async def list_chunks(
    document_id: int,
    version_no: int,
    principal: AdminDep,
    service: DocumentServiceDep,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> dict[str, object]:
    chunks, total = await service.list_chunks(principal, document_id, version_no, offset, limit)
    return {"total": total, "offset": offset, "items": [ChunkOut.model_validate(c) for c in chunks]}


@router.get(
    "/{document_id}/versions/{version_no}/file",
    response_class=Response,
    responses={200: {"content": {"application/pdf": {}}}},
    summary="Download the original (decrypted) PDF - admin only, audited",
)
async def download_original(
    document_id: int, version_no: int, request: Request, principal: AdminDep, service: DocumentServiceDep
) -> Response:
    data, filename = await service.read_original(principal, document_id, version_no, client_ip(request))
    ascii_name = filename.encode("ascii", "ignore").decode() or "document.pdf"
    return Response(
        content=data,
        media_type="application/pdf",
        headers={
            # attachment: never rendered inline in the API origin
            "Content-Disposition": f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename)}",
            "X-Content-Type-Options": "nosniff",
        },
    )


# ------------------------------------------------------------------ writes
@router.patch("/{document_id}", response_model=DocumentOut, summary="Update metadata / permissions")
async def update_document(
    document_id: int,
    body: DocumentUpdate,
    request: Request,
    principal: AdminDep,
    service: DocumentServiceDep,
) -> DocumentOut:
    doc = await service.update_metadata(principal, document_id, body, client_ip(request))
    return _to_out(doc, None)


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Archive a document")
async def archive_document(
    document_id: int, request: Request, principal: AdminDep, service: DocumentServiceDep
) -> Response:
    await service.archive(principal, document_id, client_ip(request))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{document_id}/reindex",
    status_code=status.HTTP_202_ACCEPTED,
    summary="Re-index the current version (e.g. after an embedding-model change)",
)
async def reindex_document(
    document_id: int, request: Request, principal: AdminDep, service: DocumentServiceDep
) -> dict[str, int]:
    job = await service.request_reindex(principal, document_id, client_ip(request))
    return {"job_id": job.job_id}
