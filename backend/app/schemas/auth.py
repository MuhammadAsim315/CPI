"""Schemas for authentication and organisation management (baseline of Module i)."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from app.schemas.documents import CleanStr

_EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}$")


def _email(v: str) -> str:
    v = v.strip().lower()
    if len(v) > 320 or not _EMAIL_RE.match(v):
        raise ValueError("Enter a valid email address")
    return v


Email = Annotated[str, AfterValidator(_email)]
Password = Annotated[str, Field(min_length=1, max_length=128)]


class OrgSignupIn(BaseModel):
    company_name: CleanStr = Field(min_length=2, max_length=200)
    name: CleanStr = Field(min_length=1, max_length=200)
    email: Email
    password: Password


class EmployeeSignupIn(BaseModel):
    join_code: CleanStr = Field(min_length=6, max_length=32)
    name: CleanStr = Field(min_length=1, max_length=200)
    email: Email
    password: Password


class LoginIn(BaseModel):
    email: Email
    password: Password


class NamedRef(BaseModel):
    id: int
    name: str


class MeOut(BaseModel):
    user_id: int
    name: str
    email: str
    is_admin: bool
    clearance: int
    clearance_label: str
    company: NamedRef
    role: NamedRef | None
    department: NamedRef | None


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: MeOut


class OrgOut(BaseModel):
    company_id: int
    name: str
    join_code: str | None
    user_count: int
    document_count: int


class NameIn(BaseModel):
    name: CleanStr = Field(min_length=1, max_length=120)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: int
    name: str
    email: str
    role_id: int | None
    department_id: int | None
    clearance: int
    is_admin: bool
    is_active: bool
    created_at: datetime
    last_login_at: datetime | None


class UserUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role_id: int | None = Field(default=None, gt=0)
    department_id: int | None = Field(default=None, gt=0)
    clearance: int | None = Field(default=None, ge=0, le=3)
    is_admin: bool | None = None
    is_active: bool | None = None
