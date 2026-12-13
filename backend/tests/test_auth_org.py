"""Signup / login / logout and organisation management (Module i baseline used by the portal)."""

from __future__ import annotations

import httpx
from sqlalchemy import select

from app.db.session import get_sessionmaker
from app.models import AuditLog, User
from app.core.passwords import password_problems

A = "/api/v1/auth"
O = "/api/v1/org"
PW = "Str0ng-Passw0rd!"


async def create_org(client: httpx.AsyncClient, email: str = "owner@neworg.test", company: str = "NewOrg") -> dict:
    r = await client.post(f"{A}/signup-organization", json={"company_name": company, "name": "Owner One", "email": email, "password": PW})
    assert r.status_code == 201, r.text
    return r.json()


def bearer(tok: dict) -> dict[str, str]:
    return {"Authorization": f"Bearer {tok['access_token']}"}


async def test_org_signup_creates_admin_with_defaults(client, container) -> None:  # type: ignore[no-untyped-def]
    tok = await create_org(client, email="Owner@NewOrg.TEST")
    me = tok["user"]
    assert me["is_admin"] and me["clearance_label"] == "restricted" and me["email"] == "owner@neworg.test"
    assert me["role"]["name"] == "HR Officer" and me["department"]["name"] == "Human Resources"
    roles = (await client.get(f"{O}/roles", headers=bearer(tok))).json()
    assert {r["name"] for r in roles} == {"Employee", "Manager", "HR Officer", "Executive"}
    org = (await client.get(O, headers=bearer(tok))).json()
    assert len(org["join_code"]) == 12 and org["user_count"] == 1
    async with get_sessionmaker()() as s:
        u = (await s.execute(select(User).where(User.email == "owner@neworg.test"))).scalar_one()
        assert u.password_hash.startswith("$argon2id$") and PW not in u.password_hash


async def test_employee_joins_with_code_least_privilege(client) -> None:  # type: ignore[no-untyped-def]
    admin = await create_org(client)
    code = (await client.get(O, headers=bearer(admin))).json()["join_code"]
    r = await client.post(f"{A}/signup", json={"join_code": code.lower(), "name": "Emp", "email": "emp@neworg.test", "password": PW})
    assert r.status_code == 201, r.text
    me = r.json()["user"]
    assert not me["is_admin"] and me["clearance"] == 0 and me["role"]["name"] == "Employee" and me["department"] is None
    # employees cannot use admin endpoints
    assert (await client.get(f"{O}/users", headers=bearer(r.json()))).status_code == 403
    bad = await client.post(f"{A}/signup", json={"join_code": "WRONGCODE123", "name": "X", "email": "x@y.test", "password": PW})
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "invalid_join_code"
    # rotated code stops working
    await client.post(f"{O}/join-code", headers=bearer(admin))
    again = await client.post(f"{A}/signup", json={"join_code": code, "name": "Y", "email": "y@neworg.test", "password": PW})
    assert again.status_code == 422


async def test_signup_validation(client) -> None:  # type: ignore[no-untyped-def]
    await create_org(client)
    dup = await client.post(f"{A}/signup-organization", json={"company_name": "Other", "name": "A", "email": "owner@neworg.test", "password": PW})
    assert dup.status_code == 409 and dup.json()["error"]["code"] == "email_taken"
    same_co = await client.post(f"{A}/signup-organization", json={"company_name": "neworg", "name": "A", "email": "a@b.test", "password": PW})
    assert same_co.status_code == 409
    weak = await client.post(f"{A}/signup-organization", json={"company_name": "Weak Co", "name": "A", "email": "w@b.test", "password": "short"})
    assert weak.status_code == 422 and weak.json()["error"]["code"] == "weak_password"
    bad_email = await client.post(f"{A}/signup-organization", json={"company_name": "W2", "name": "A", "email": "not-an-email", "password": PW})
    assert bad_email.status_code == 422


def test_password_policy() -> None:
    assert password_problems("Str0ng-Passw0rd!", min_length=10) == []
    assert password_problems("password123", min_length=10)  # common
    assert password_problems("onlyletterslong", min_length=10)  # no digit
    assert password_problems("ahmedkhan123", min_length=10, email="ahmedkhan@x.com")  # contains email


async def test_login_logout_and_revocation(client) -> None:  # type: ignore[no-untyped-def]
    await create_org(client)
    r = await client.post(f"{A}/login", json={"email": "OWNER@neworg.test", "password": PW})
    assert r.status_code == 200
    tok = r.json()
    assert (await client.get(f"{A}/me", headers=bearer(tok))).status_code == 200
    assert (await client.post(f"{A}/logout", headers=bearer(tok))).status_code == 204
    after = await client.get(f"{A}/me", headers=bearer(tok))
    assert after.status_code == 401 and after.json()["error"]["code"] == "token_revoked"


async def test_login_errors_are_generic_and_audited(client) -> None:  # type: ignore[no-untyped-def]
    await create_org(client)
    wrong = await client.post(f"{A}/login", json={"email": "owner@neworg.test", "password": "Wrong-pass-123"})
    unknown = await client.post(f"{A}/login", json={"email": "nobody@neworg.test", "password": "Wrong-pass-123"})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json()["error"] == unknown.json()["error"]  # no user enumeration
    async with get_sessionmaker()() as s:
        actions = [a for (a,) in await s.execute(select(AuditLog.action))]
    assert "auth.login_failed" in actions and "org.created" in actions


async def test_login_rate_limited(client, settings) -> None:  # type: ignore[no-untyped-def]
    settings.login_rate_limit_per_minute = 4
    codes = [(await client.post(f"{A}/login", json={"email": "x@y.test", "password": "Wrong-pass-123"})).status_code for _ in range(5)]
    assert codes[-1] == 429


async def test_admin_manages_users_departments_roles(client) -> None:  # type: ignore[no-untyped-def]
    admin = await create_org(client)
    code = (await client.get(O, headers=bearer(admin))).json()["join_code"]
    emp = (await client.post(f"{A}/signup", json={"join_code": code, "name": "Emp", "email": "emp@neworg.test", "password": PW})).json()
    dept = (await client.post(f"{O}/departments", headers=bearer(admin), json={"name": "Legal"})).json()
    assert (await client.post(f"{O}/departments", headers=bearer(admin), json={"name": "Legal"})).status_code == 409
    role = (await client.post(f"{O}/roles", headers=bearer(admin), json={"name": "Lawyer"})).json()
    uid = emp["user"]["user_id"]
    r = await client.patch(f"{O}/users/{uid}", headers=bearer(admin),
                           json={"department_id": dept["id"], "role_id": role["id"], "clearance": 2})
    assert r.status_code == 200 and r.json()["clearance"] == 2
    me = (await client.get(f"{A}/me", headers=bearer(emp))).json()  # change applies to existing session immediately
    assert me["department"]["name"] == "Legal" and me["role"]["name"] == "Lawyer"
    # deactivate -> existing token stops working
    await client.patch(f"{O}/users/{uid}", headers=bearer(admin), json={"is_active": False})
    assert (await client.get(f"{A}/me", headers=bearer(emp))).status_code == 401
    # admin cannot lock themselves out
    own = await client.patch(f"{O}/users/{admin['user']['user_id']}", headers=bearer(admin), json={"is_admin": False})
    assert own.status_code == 403


async def test_org_isolation(client, tenant, token_for) -> None:  # type: ignore[no-untyped-def]
    other = await create_org(client, email="boss@other.test", company="OtherCo")
    other_dept = (await client.get(f"{O}/departments", headers=bearer(other))).json()[0]["id"]
    acme_admin = token_for(tenant.admin_id)
    assert (await client.patch(f"{O}/users/{other['user']['user_id']}", headers=acme_admin, json={"clearance": 0})).status_code == 404
    r = await client.patch(f"{O}/users/{tenant.engineer_id}", headers=acme_admin, json={"department_id": other_dept})
    assert r.status_code == 422
    acme_users = {u["email"] for u in (await client.get(f"{O}/users", headers=acme_admin)).json()}
    assert "boss@other.test" not in acme_users
