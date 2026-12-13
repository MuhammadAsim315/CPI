"""Tenant / identity entities (Company, Department, Role, User).

OWNERSHIP: these tables belong to Module (i) Authentication and Permission
Management (Maaz Tahir). They are defined here with the minimal columns that
Module (ii) depends on (ER diagram, SRDS Figure 8) so ingestion can be built
and tested independently. Module (i) extends them (e.g. AccessRule, password
policy, LDAP sync) without changing the columns below.
"""

from __future__ import annotations

from datetime import datetime
from enum import IntEnum

from sqlalchemy import Boolean, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, BigIntPK, UTCDateTime, utcnow


class Classification(IntEnum):
    """Security classification of a document == clearance level of a user.

    Stored as an integer (ER: ``classification int``, ``clearance int``) so the
    retrieval filter can be a single range check: ``user.clearance >= chunk.classification``.
    """

    PUBLIC = 0
    INTERNAL = 1
    CONFIDENTIAL = 2
    RESTRICTED = 3


class Company(Base):
    __tablename__ = "companies"

    company_id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(200), unique=True)
    # Secret code employees use to self-register into this company (rotatable by admins).
    join_code: Mapped[str | None] = mapped_column(String(32), unique=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class Department(Base):
    __tablename__ = "departments"
    __table_args__ = (UniqueConstraint("company_id", "name", name="uq_departments_company_name"),)

    department_id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.company_id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(120))


class Role(Base):
    __tablename__ = "roles"
    __table_args__ = (UniqueConstraint("company_id", "role_name", name="uq_roles_company_role_name"),)

    role_id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.company_id", ondelete="CASCADE"), index=True)
    role_name: Mapped[str] = mapped_column(String(120))


class User(Base):
    __tablename__ = "users"
    # Emails are stored lower-cased and are globally unique, so login needs only email + password.
    __table_args__ = (
        UniqueConstraint("company_id", "email", name="uq_users_company_email"),
        UniqueConstraint("email", name="uq_users_email"),
    )

    user_id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.company_id", ondelete="CASCADE"), index=True)
    role_id: Mapped[int | None] = mapped_column(ForeignKey("roles.role_id", ondelete="SET NULL"))
    department_id: Mapped[int | None] = mapped_column(ForeignKey("departments.department_id", ondelete="SET NULL"))
    name: Mapped[str] = mapped_column(String(200))
    email: Mapped[str] = mapped_column(String(320))
    password_hash: Mapped[str] = mapped_column(String(255))
    clearance: Mapped[int] = mapped_column(Integer, default=int(Classification.PUBLIC))
    # HR/Admin vs Employee (SRDS Table 1). Separate from the business Role.
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    last_login_at: Mapped[datetime | None] = mapped_column(UTCDateTime())


class RevokedToken(Base):
    """JWT ids invalidated by logout (FR-02). Checked on every request (primary-key lookup)."""

    __tablename__ = "revoked_tokens"

    jti: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.user_id", ondelete="CASCADE"), index=True)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime(), index=True)
