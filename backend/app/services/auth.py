"""Authentication and organisation management - BASELINE of Module (i).

Implemented so the web portal can be used end-to-end (signup, login, logout,
user/role/department administration). Module (i) (Maaz Tahir) owns this area
and extends it (AccessRule per company, LDAP/AD sync, password reset, MFA).
The token format is the contract documented in ``app/core/security.py``.

Security properties
-------------------
* Passwords hashed with Argon2id; password policy enforced at signup.
* Login returns one generic error for unknown email / wrong password / disabled
  account, and verifies a dummy hash for unknown emails (constant work), so
  the endpoint cannot be used to discover registered emails.
* Employees can only join a company with its secret, rotatable join code; they
  start with least privilege (role Employee, no department, PUBLIC clearance).
* Logout revokes the token id (jti) server-side.
* Every auth / admin action is audited.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import ConflictError, ForbiddenError, InvalidDocumentError, NotFoundError, UnauthorizedError
from app.core.passwords import hash_password, needs_rehash, password_problems, verify_password
from app.core.security import Principal, create_access_token
from app.db.base import utcnow
from app.models.document import Document
from app.models.tenant import Classification, Company, Department, RevokedToken, Role, User
from app.schemas.auth import EmployeeSignupIn, MeOut, NamedRef, OrgSignupIn, UserUpdate
from app.services.audit import AuditAction, record_audit

DEFAULT_DEPARTMENTS = ["Human Resources", "Engineering", "Finance", "Operations"]
DEFAULT_ROLES = ["Employee", "Manager", "HR Officer", "Executive"]
_JOIN_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O/1/I confusion


def new_join_code() -> str:
    return "".join(secrets.choice(_JOIN_ALPHABET) for _ in range(12))  # ~60 bits of entropy


@dataclass(slots=True)
class IssuedToken:
    token: str
    expires_in: int
    user: User


class AuthService:
    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self.s = session
        self.settings = settings

    # ----------------------------------------------------------- helpers
    def _check_password(self, password: str, email: str, name: str) -> None:
        problems = password_problems(password, min_length=self.settings.password_min_length, email=email, name=name)
        if problems:
            raise InvalidDocumentError("Password must have " + "; ".join(problems), code="weak_password")

    async def _email_taken(self, email: str) -> bool:
        return (await self.s.execute(select(User.user_id).where(User.email == email))).first() is not None

    def _issue(self, user: User) -> IssuedToken:
        token = create_access_token(
            self.settings,
            user_id=user.user_id,
            company_id=user.company_id,
            role_id=user.role_id,
            department_id=user.department_id,
            clearance=user.clearance,
            is_admin=user.is_admin,
        )
        return IssuedToken(token, self.settings.access_token_expire_minutes * 60, user)

    async def me(self, user_id: int) -> MeOut:
        user = await self.s.get(User, user_id)
        if user is None:
            raise UnauthorizedError("Account not found")
        company = await self.s.get(Company, user.company_id)
        role = await self.s.get(Role, user.role_id) if user.role_id else None
        dept = await self.s.get(Department, user.department_id) if user.department_id else None
        return MeOut(
            user_id=user.user_id,
            name=user.name,
            email=user.email,
            is_admin=user.is_admin,
            clearance=user.clearance,
            clearance_label=Classification(user.clearance).name.lower(),
            company=NamedRef(id=company.company_id, name=company.name),  # type: ignore[union-attr]
            role=NamedRef(id=role.role_id, name=role.role_name) if role else None,
            department=NamedRef(id=dept.department_id, name=dept.name) if dept else None,
        )

    # ------------------------------------------------------------ signup
    async def signup_organisation(self, data: OrgSignupIn, ip: str | None) -> IssuedToken:
        if not self.settings.allow_org_signup:
            raise ForbiddenError("Creating new organisations is disabled on this server")
        self._check_password(data.password, data.email, data.name)
        if await self._email_taken(data.email):
            raise ConflictError("An account with this email already exists", code="email_taken")
        exists = (await self.s.execute(select(Company.company_id).where(func.lower(Company.name) == data.company_name.lower()))).first()
        if exists:
            raise ConflictError("An organisation with this name already exists", code="company_taken")
        company = Company(name=data.company_name, join_code=new_join_code())
        self.s.add(company)
        await self.s.flush()
        depts = [Department(company_id=company.company_id, name=n) for n in DEFAULT_DEPARTMENTS]
        roles = [Role(company_id=company.company_id, role_name=n) for n in DEFAULT_ROLES]
        self.s.add_all(depts + roles)
        await self.s.flush()
        admin = User(
            company_id=company.company_id,
            name=data.name,
            email=data.email,
            password_hash=hash_password(data.password),
            role_id=roles[2].role_id,  # HR Officer
            department_id=depts[0].department_id,  # Human Resources
            clearance=int(Classification.RESTRICTED),
            is_admin=True,
            last_login_at=utcnow(),
        )
        self.s.add(admin)
        await self.s.flush()
        record_audit(self.s, company_id=company.company_id, user_id=admin.user_id, action=AuditAction.ORG_CREATED,
                     entity_type="company", entity_id=company.company_id, ip_address=ip,
                     details={"company": company.name, "admin_email": admin.email})
        await self._commit_unique()
        return self._issue(admin)

    async def signup_employee(self, data: EmployeeSignupIn, ip: str | None) -> IssuedToken:
        company = (
            await self.s.execute(select(Company).where(Company.join_code == data.join_code.strip().upper()))
        ).scalar_one_or_none()
        if company is None:
            raise InvalidDocumentError("Invalid join code", code="invalid_join_code")
        self._check_password(data.password, data.email, data.name)
        if await self._email_taken(data.email):
            raise ConflictError("An account with this email already exists", code="email_taken")
        employee_role = (
            await self.s.execute(
                select(Role).where(Role.company_id == company.company_id, Role.role_name == "Employee")
            )
        ).scalar_one_or_none()
        user = User(
            company_id=company.company_id,
            name=data.name,
            email=data.email,
            password_hash=hash_password(data.password),
            role_id=employee_role.role_id if employee_role else None,
            department_id=None,
            clearance=int(Classification.PUBLIC),  # least privilege until an admin assigns more
            is_admin=False,
            last_login_at=utcnow(),
        )
        self.s.add(user)
        await self.s.flush()
        record_audit(self.s, company_id=company.company_id, user_id=user.user_id, action=AuditAction.USER_SIGNED_UP,
                     entity_type="user", entity_id=user.user_id, ip_address=ip, details={"email": user.email})
        await self._commit_unique()
        return self._issue(user)

    async def _commit_unique(self) -> None:
        try:
            await self.s.commit()
        except IntegrityError as exc:  # race between the existence check and the insert
            await self.s.rollback()
            raise ConflictError("An account or organisation with these details already exists", code="duplicate") from exc

    # ------------------------------------------------------ login/logout
    async def login(self, email: str, password: str, ip: str | None) -> IssuedToken:
        user = (await self.s.execute(select(User).where(User.email == email))).scalar_one_or_none()
        ok = verify_password(password, user.password_hash if user else None)
        if not ok or user is None or not user.is_active:
            if user is not None:
                record_audit(self.s, company_id=user.company_id, user_id=user.user_id,
                             action=AuditAction.LOGIN_FAILED, entity_type="user", entity_id=user.user_id,
                             ip_address=ip, details={"reason": "inactive" if ok else "bad_password"})
                await self.s.commit()
            raise UnauthorizedError("Invalid email or password", code="invalid_credentials")
        if needs_rehash(user.password_hash):
            user.password_hash = hash_password(password)
        user.last_login_at = utcnow()
        record_audit(self.s, company_id=user.company_id, user_id=user.user_id, action=AuditAction.LOGIN,
                     entity_type="user", entity_id=user.user_id, ip_address=ip)
        await self.s.commit()
        return self._issue(user)

    async def logout(self, principal: Principal, ip: str | None) -> None:
        if principal.token_jti and principal.token_exp:
            self.s.add(RevokedToken(jti=principal.token_jti, user_id=principal.user_id, expires_at=principal.token_exp))
        record_audit(self.s, company_id=principal.company_id, user_id=principal.user_id, action=AuditAction.LOGOUT,
                     entity_type="user", entity_id=principal.user_id, ip_address=ip)
        await self.s.commit()


class OrgService:
    """Admin management of the tenant: departments, roles, users, join code (UC-02 baseline)."""

    def __init__(self, session: AsyncSession) -> None:
        self.s = session

    async def overview(self, principal: Principal) -> tuple[Company, int, int]:
        company = await self.s.get(Company, principal.company_id)
        users = (await self.s.execute(select(func.count()).select_from(User).where(User.company_id == principal.company_id))).scalar_one()
        docs = (await self.s.execute(select(func.count()).select_from(Document).where(Document.company_id == principal.company_id, Document.status == "active"))).scalar_one()
        return company, users, docs  # type: ignore[return-value]

    async def rotate_join_code(self, principal: Principal, ip: str | None) -> str:
        company = await self.s.get(Company, principal.company_id)
        assert company is not None
        company.join_code = new_join_code()
        record_audit(self.s, company_id=company.company_id, user_id=principal.user_id,
                     action=AuditAction.JOIN_CODE_ROTATED, entity_type="company", entity_id=company.company_id, ip_address=ip)
        await self.s.commit()
        return company.join_code

    async def departments(self, principal: Principal) -> list[Department]:
        return list((await self.s.execute(select(Department).where(Department.company_id == principal.company_id).order_by(Department.name))).scalars())

    async def roles(self, principal: Principal) -> list[Role]:
        return list((await self.s.execute(select(Role).where(Role.company_id == principal.company_id).order_by(Role.role_name))).scalars())

    async def create_department(self, principal: Principal, name: str, ip: str | None) -> Department:
        dept = Department(company_id=principal.company_id, name=name)
        self.s.add(dept)
        try:
            await self.s.flush()
        except IntegrityError as exc:
            await self.s.rollback()
            raise ConflictError("A department with this name already exists", code="duplicate_name") from exc
        record_audit(self.s, company_id=principal.company_id, user_id=principal.user_id, action=AuditAction.DEPARTMENT_CREATED,
                     entity_type="department", entity_id=dept.department_id, ip_address=ip, details={"name": name})
        await self.s.commit()
        return dept

    async def create_role(self, principal: Principal, name: str, ip: str | None) -> Role:
        role = Role(company_id=principal.company_id, role_name=name)
        self.s.add(role)
        try:
            await self.s.flush()
        except IntegrityError as exc:
            await self.s.rollback()
            raise ConflictError("A role with this name already exists", code="duplicate_name") from exc
        record_audit(self.s, company_id=principal.company_id, user_id=principal.user_id, action=AuditAction.ROLE_CREATED,
                     entity_type="role", entity_id=role.role_id, ip_address=ip, details={"name": name})
        await self.s.commit()
        return role

    async def users(self, principal: Principal) -> list[User]:
        return list((await self.s.execute(select(User).where(User.company_id == principal.company_id).order_by(User.name))).scalars())

    async def update_user(self, principal: Principal, user_id: int, patch: UserUpdate, ip: str | None) -> User:
        user = await self.s.get(User, user_id)
        if user is None or user.company_id != principal.company_id:
            raise NotFoundError("User not found")
        fields = patch.model_fields_set
        if user.user_id == principal.user_id and (
            ("is_admin" in fields and patch.is_admin is False) or ("is_active" in fields and patch.is_active is False)
        ):
            raise ForbiddenError("You cannot remove your own admin rights or deactivate yourself")
        if "role_id" in fields and patch.role_id is not None:
            role = await self.s.get(Role, patch.role_id)
            if role is None or role.company_id != principal.company_id:
                raise InvalidDocumentError("Unknown role", code="invalid_roles")
        if "department_id" in fields and patch.department_id is not None:
            dept = await self.s.get(Department, patch.department_id)
            if dept is None or dept.company_id != principal.company_id:
                raise InvalidDocumentError("Unknown department", code="invalid_department")
        changes: dict[str, dict[str, object]] = {}
        for field in ("role_id", "department_id", "clearance", "is_admin", "is_active"):
            if field in fields:
                new = getattr(patch, field)
                if field in ("clearance", "is_admin", "is_active") and new is None:
                    raise InvalidDocumentError(f"{field} cannot be null")
                old = getattr(user, field)
                if old != new:
                    changes[field] = {"from": old, "to": new}
                    setattr(user, field, new)
        if changes:
            record_audit(self.s, company_id=principal.company_id, user_id=principal.user_id, action=AuditAction.USER_UPDATED,
                         entity_type="user", entity_id=user.user_id, ip_address=ip, details={"changes": changes})
            await self.s.commit()
        return user
