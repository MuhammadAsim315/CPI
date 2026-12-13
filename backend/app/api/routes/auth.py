"""Authentication and organisation-management endpoints (baseline of Module i)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response, status

from app.api.deps import AdminDep, ContainerDep, PrincipalDep, SessionDep, client_ip
from app.core.ratelimit import limiter
from app.schemas.auth import (
    EmployeeSignupIn,
    LoginIn,
    MeOut,
    NamedRef,
    NameIn,
    OrgOut,
    OrgSignupIn,
    TokenOut,
    UserOut,
    UserUpdate,
)
from app.services.auth import AuthService, IssuedToken, OrgService

auth_router = APIRouter(prefix="/auth", tags=["auth"])
org_router = APIRouter(prefix="/org", tags=["organisation"])


def _auth(container: ContainerDep, session: SessionDep) -> AuthService:
    return AuthService(session, container.settings)


def _org(session: SessionDep) -> OrgService:
    return OrgService(session)


AuthDep = Annotated[AuthService, Depends(_auth)]
OrgDep = Annotated[OrgService, Depends(_org)]


async def _token_out(service: AuthService, issued: IssuedToken) -> TokenOut:
    return TokenOut(access_token=issued.token, expires_in=issued.expires_in, user=await service.me(issued.user.user_id))


def _limit_ip(request: Request, action: str, per_minute: int) -> None:
    limiter.check(f"{action}:ip:{client_ip(request)}", per_minute)


# ===================================================================== auth
@auth_router.post("/signup-organization", status_code=status.HTTP_201_CREATED, response_model=TokenOut,
                  summary="Create a new organisation; the creator becomes its HR/Admin")
async def signup_organisation(body: OrgSignupIn, request: Request, service: AuthDep, container: ContainerDep) -> TokenOut:
    _limit_ip(request, "signup", 5)
    return await _token_out(service, await service.signup_organisation(body, client_ip(request)))


@auth_router.post("/signup", status_code=status.HTTP_201_CREATED, response_model=TokenOut,
                  summary="Join an existing organisation with its join code (employee account)")
async def signup_employee(body: EmployeeSignupIn, request: Request, service: AuthDep) -> TokenOut:
    _limit_ip(request, "signup", 5)
    return await _token_out(service, await service.signup_employee(body, client_ip(request)))


@auth_router.post("/login", response_model=TokenOut, summary="Log in with email and password (UC-01)")
async def login(body: LoginIn, request: Request, service: AuthDep, container: ContainerDep) -> TokenOut:
    per_minute = container.settings.login_rate_limit_per_minute
    _limit_ip(request, "login", per_minute)
    limiter.check(f"login:email:{body.email}", max(3, per_minute // 2))  # slows password guessing per account
    return await _token_out(service, await service.login(body.email, body.password, client_ip(request)))


@auth_router.post("/logout", status_code=status.HTTP_204_NO_CONTENT, summary="Log out (revokes this token)")
async def logout(request: Request, principal: PrincipalDep, service: AuthDep) -> Response:
    await service.logout(principal, client_ip(request))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@auth_router.get("/me", response_model=MeOut, summary="Current user profile")
async def me(principal: PrincipalDep, service: AuthDep) -> MeOut:
    return await service.me(principal.user_id)


# ====================================================================== org
@org_router.get("", response_model=OrgOut, summary="Organisation overview incl. join code (admin)")
async def org_overview(principal: AdminDep, service: OrgDep) -> OrgOut:
    company, users, docs = await service.overview(principal)
    return OrgOut(company_id=company.company_id, name=company.name, join_code=company.join_code,
                  user_count=users, document_count=docs)


@org_router.post("/join-code", summary="Generate a new join code (old one stops working)")
async def rotate_join_code(request: Request, principal: AdminDep, service: OrgDep) -> dict[str, str]:
    return {"join_code": await service.rotate_join_code(principal, client_ip(request))}


@org_router.get("/departments", response_model=list[NamedRef], summary="Departments of my organisation")
async def list_departments(principal: PrincipalDep, service: OrgDep) -> list[NamedRef]:
    return [NamedRef(id=d.department_id, name=d.name) for d in await service.departments(principal)]


@org_router.post("/departments", status_code=201, response_model=NamedRef, summary="Create a department (admin)")
async def create_department(body: NameIn, request: Request, principal: AdminDep, service: OrgDep) -> NamedRef:
    d = await service.create_department(principal, body.name, client_ip(request))
    return NamedRef(id=d.department_id, name=d.name)


@org_router.get("/roles", response_model=list[NamedRef], summary="Roles of my organisation")
async def list_roles(principal: PrincipalDep, service: OrgDep) -> list[NamedRef]:
    return [NamedRef(id=r.role_id, name=r.role_name) for r in await service.roles(principal)]


@org_router.post("/roles", status_code=201, response_model=NamedRef, summary="Create a role (admin)")
async def create_role(body: NameIn, request: Request, principal: AdminDep, service: OrgDep) -> NamedRef:
    r = await service.create_role(principal, body.name, client_ip(request))
    return NamedRef(id=r.role_id, name=r.role_name)


@org_router.get("/users", response_model=list[UserOut], summary="Users of my organisation (admin)")
async def list_users(principal: AdminDep, service: OrgDep) -> list[UserOut]:
    return [UserOut.model_validate(u) for u in await service.users(principal)]


@org_router.patch("/users/{user_id}", response_model=UserOut, summary="Change a user's role, department, clearance, admin flag or status")
async def update_user(user_id: int, body: UserUpdate, request: Request, principal: AdminDep, service: OrgDep) -> UserOut:
    return UserOut.model_validate(await service.update_user(principal, user_id, body, client_ip(request)))
