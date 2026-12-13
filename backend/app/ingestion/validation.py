"""Upload validation: size, file signature, PDF structure, encryption, page limits.

Runs synchronously on upload so the admin gets immediate feedback (HTTP 413 /
422) instead of a FAILED status minutes later. Never trusts the client's
Content-Type or filename extension alone.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass

import pymupdf

from app.core.config import Settings
from app.core.errors import InvalidDocumentError

_PDF_MAGIC = b"%PDF-"
_ALLOWED_CONTENT_TYPES = {"application/pdf", "application/x-pdf", "application/octet-stream", ""}
_UNSAFE_FILENAME_CHARS = re.compile(r"[^\w.\- ()]+")


@dataclass(frozen=True, slots=True)
class ValidatedPdf:
    sha256: str
    size: int
    page_count: int
    safe_filename: str


def sanitize_filename(name: str | None) -> str:
    """Display-only filename (never used as a filesystem path)."""
    name = unicodedata.normalize("NFKC", name or "document.pdf")
    name = name.replace("\\", "/").rsplit("/", 1)[-1]  # drop any directory part
    name = "".join(ch for ch in name if unicodedata.category(ch)[0] != "C")  # control chars
    name = _UNSAFE_FILENAME_CHARS.sub("_", name).strip(" .") or "document.pdf"
    if not name.lower().endswith(".pdf"):
        name += ".pdf"
    return name[-255:]


def validate_pdf(data: bytes, filename: str | None, content_type: str | None, settings: Settings) -> ValidatedPdf:
    if not data:
        raise InvalidDocumentError("Uploaded file is empty", code="empty_file")
    if len(data) > settings.max_upload_bytes:
        # The API layer enforces this while streaming; re-checked here for service callers.
        raise InvalidDocumentError(f"File exceeds {settings.max_upload_mb} MB limit", code="file_too_large")
    if (content_type or "").split(";")[0].strip().lower() not in _ALLOWED_CONTENT_TYPES:
        raise InvalidDocumentError("Only PDF documents are accepted", code="unsupported_type")
    # PDF spec allows the header within the first 1024 bytes.
    if _PDF_MAGIC not in data[:1024]:
        raise InvalidDocumentError("File is not a valid PDF (missing %PDF header)", code="not_pdf")

    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception as exc:  # pymupdf raises various exception types for corrupt input
        raise InvalidDocumentError("PDF is corrupt or unreadable", code="corrupt_pdf") from exc
    try:
        if doc.needs_pass or doc.is_encrypted:
            raise InvalidDocumentError(
                "Password-protected PDFs are not supported; upload an unencrypted copy", code="encrypted_pdf"
            )
        pages = doc.page_count
        if pages == 0:
            raise InvalidDocumentError("PDF has no pages", code="empty_pdf")
        if pages > settings.max_pdf_pages:
            raise InvalidDocumentError(
                f"PDF has {pages} pages; the limit is {settings.max_pdf_pages}", code="too_many_pages"
            )
    finally:
        doc.close()

    return ValidatedPdf(
        sha256=hashlib.sha256(data).hexdigest(),
        size=len(data),
        page_count=pages,
        safe_filename=sanitize_filename(filename),
    )
