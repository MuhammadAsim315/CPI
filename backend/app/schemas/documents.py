"""Request / response schemas for the document API."""

from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime
from typing import Annotated, Any

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, field_validator

from app.models.tenant import Classification

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _clean_text(v: Any) -> Any:
    if isinstance(v, str):
        v = _CONTROL.sub("", unicodedata.normalize("NFKC", v)).strip()
    return v


def _parse_classification(v: Any) -> Any:
    """Accept 0..3 or a name such as 'confidential'."""
    if isinstance(v, str):
        s = v.strip()
        if s.isdigit():
            return int(s)
        try:
            return Classification[s.upper()].value
        except KeyError as exc:
            raise ValueError(f"classification must be one of {[c.name.lower() for c in Classification]}") from exc
    return v


CleanStr = Annotated[str, BeforeValidator(_clean_text)]
ClassificationField = Annotated[Classification, BeforeValidator(_parse_classification)]


def _validate_role_ids(v: list[int] | None) -> list[int] | None:
    if v is None:
        return v
    if any(r <= 0 for r in v):
        raise ValueError("role ids must be positive integers")
    return sorted(set(v))


class DocumentCreate(BaseModel):
    """Metadata submitted with a new document (UC-03 step 1)."""

    title: CleanStr = Field(min_length=1, max_length=300)
    description: CleanStr | None = Field(default=None, max_length=2000)
    department_id: int | None = Field(default=None, gt=0, description="null = company-wide policy")
    classification: ClassificationField
    allowed_role_ids: list[int] = Field(min_length=1, max_length=200)
    effective_date: date | None = None
    change_note: CleanStr | None = Field(default=None, max_length=1000)

    _roles = field_validator("allowed_role_ids")(_validate_role_ids)


class VersionCreate(BaseModel):
    effective_date: date | None = None
    change_note: CleanStr | None = Field(default=None, max_length=1000)


class DocumentUpdate(BaseModel):
    """PATCH: only fields that are present are changed. ``department_id: null`` = company-wide."""

    model_config = ConfigDict(extra="forbid")

    title: CleanStr | None = Field(default=None, min_length=1, max_length=300)
    description: CleanStr | None = Field(default=None, max_length=2000)
    department_id: int | None = Field(default=None, gt=0)
    classification: ClassificationField | None = None
    allowed_role_ids: list[int] | None = Field(default=None, min_length=1, max_length=200)

    _roles = field_validator("allowed_role_ids")(_validate_role_ids)


# ------------------------------------------------------------------ responses
class VersionSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    version_no: int
    ingestion_status: str
    effective_date: date | None
    uploaded_at: datetime
    indexed_at: datetime | None


class VersionDetail(VersionSummary):
    version_id: int
    original_filename: str
    file_size: int
    file_sha256: str
    page_count: int | None
    change_note: str | None
    error_message: str | None
    embedding_model: str | None
    stats: dict[str, Any] | None
    stage_timings: dict[str, Any] | None


class DocumentOut(BaseModel):
    document_id: int
    title: str
    description: str | None
    department_id: int | None
    classification: int
    classification_label: str
    allowed_role_ids: list[int]
    status: str
    current_version: int | None
    latest_version_no: int
    created_at: datetime
    updated_at: datetime
    latest_version: VersionSummary | None = None


class DocumentDetail(DocumentOut):
    versions: list[VersionDetail] = []


class DocumentPage(BaseModel):
    items: list[DocumentOut]
    total: int
    page: int
    page_size: int


class UploadAccepted(BaseModel):
    document_id: int
    version_id: int
    version_no: int
    ingestion_status: str
    job_id: int
    status_url: str


class ChunkOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    chunk_id: int
    chunk_index: int
    heading_path: str | None
    page_start: int
    page_end: int
    token_count: int
    text: str
    vector_ref: str


class DocumentContent(BaseModel):
    document_id: int
    title: str
    version_no: int
    effective_date: date | None
    text: str
