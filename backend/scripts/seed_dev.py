"""Seed a demo tenant and print ready-to-use JWT access tokens (DEVELOPMENT ONLY).

    python -m scripts.seed_dev

Until Module (i) (login / token issuing) is integrated, these tokens let you use
Swagger UI (/docs -> Authorize) and the API. The script is idempotent.
"""

from __future__ import annotations

import asyncio

from sqlalchemy import select

from app.core.config import get_settings
from app.core.security import create_access_token
from app.db.session import dispose_engine, get_sessionmaker, init_engine
from app.models import Classification, Company, Department, Role, User

DEPARTMENTS = ["Human Resources", "Engineering", "Finance"]
ROLES = ["Employee", "Manager", "HR Officer", "Executive"]
USERS = [
    # name, email, role, department, clearance, is_admin
    ("HR Admin", "hr.admin@acme.test", "HR Officer", "Human Resources", Classification.RESTRICTED, True),
    ("Ali Engineer", "ali@acme.test", "Employee", "Engineering", Classification.INTERNAL, False),
    ("Sara Manager", "sara@acme.test", "Manager", "Finance", Classification.CONFIDENTIAL, False),
    ("Omar Executive", "omar@acme.test", "Executive", "Finance", Classification.RESTRICTED, False),
]


async def _get_or_create(s, model, defaults=None, **where):  # type: ignore[no-untyped-def]
    obj = (await s.execute(select(model).filter_by(**where))).scalar_one_or_none()
    if obj is None:
        obj = model(**where, **(defaults or {}))
        s.add(obj)
        await s.flush()
    return obj


async def main() -> None:
    settings = get_settings()
    if settings.environment == "production":
        raise SystemExit("Refusing to seed demo users in production")
    init_engine(settings)
    async with get_sessionmaker()() as s:
        company = await _get_or_create(s, Company, name="ACME Corporation")
        depts = {n: await _get_or_create(s, Department, company_id=company.company_id, name=n) for n in DEPARTMENTS}
        roles = {n: await _get_or_create(s, Role, company_id=company.company_id, role_name=n) for n in ROLES}
        users = []
        for name, email, role, dept, clearance, is_admin in USERS:
            users.append(
                await _get_or_create(
                    s,
                    User,
                    company_id=company.company_id,
                    email=email,
                    defaults={
                        "name": name,
                        "password_hash": "!login-handled-by-module-i",
                        "role_id": roles[role].role_id,
                        "department_id": depts[dept].department_id,
                        "clearance": int(clearance),
                        "is_admin": is_admin,
                    },
                )
            )
        await s.commit()

        print(f"\nCompany: {company.name} (company_id={company.company_id})")
        print("Departments:", {n: d.department_id for n, d in depts.items()})
        print("Roles:      ", {n: r.role_id for n, r in roles.items()})
        print("\nAccess tokens (valid 8 hours):")
        for u in users:
            tok = create_access_token(
                settings,
                user_id=u.user_id,
                company_id=u.company_id,
                role_id=u.role_id,
                department_id=u.department_id,
                clearance=u.clearance,
                is_admin=u.is_admin,
                expires_minutes=480,
            )
            label = f"{u.name} ({'ADMIN' if u.is_admin else 'employee'}, clearance={Classification(u.clearance).name})"
            print(f"\n# {label}\n{tok}")
    await dispose_engine()


if __name__ == "__main__":
    asyncio.run(main())
