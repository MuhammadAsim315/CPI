"""FastAPI dependencies: container access, authentication, authorisation."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.container import Container
from app.core.errors import ForbiddenError, UnauthorizedError
from app.core.internal_key import TRUSTED_CLIENT_IP
from app.core.security import Principal, decode_access_token
from app.db.session import get_session
from app.models.tenant import RevokedToken, User
from app.services.documents import DocumentService

_bearer = HTTPBearer(auto_error=False, description="JWT access token issued by the Auth module")

SessionDep = Annotated[AsyncSession, Depends(get_session)]


def get_container(request: Request) -> Container:
    return request.app.state.container


ContainerDep = Annotated[Container, Depends(get_container)]


async def get_principal(
    container: ContainerDep,
    session: SessionDep,
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Principal:
    if creds is None or creds.scheme.lower() != "bearer":
        raise UnauthorizedError("Authentication required")
    claims = decode_access_token(creds.credentials, container.settings)
    try:
        user_id = int(claims["sub"])
        company_id = int(claims["company_id"])
    except (TypeError, ValueError) as exc:
        raise UnauthorizedError("Invalid authentication token", code="invalid_token") from exc
    if await session.get(RevokedToken, str(claims["jti"])) is not None:
        raise UnauthorizedError("Session has been logged out", code="token_revoked")
    # Re-load from the DB: deactivation / role / clearance changes apply immediately.
    user = await session.get(User, user_id)
    if user is None or not user.is_active or user.company_id != company_id:
        raise UnauthorizedError("Account is not active", code="inactive_user")
    return Principal(
        user_id=user.user_id,
        company_id=user.company_id,
        role_id=user.role_id,
        department_id=user.department_id,
        clearance=user.clearance,
        is_admin=user.is_admin,
        token_jti=str(claims["jti"]),
        token_exp=datetime.fromtimestamp(int(claims["exp"]), tz=UTC),
    )


PrincipalDep = Annotated[Principal, Depends(get_principal)]


async def require_admin(principal: PrincipalDep) -> Principal:
    if not principal.is_admin:
        raise ForbiddenError("HR/Admin role required")
    return principal


AdminDep = Annotated[Principal, Depends(require_admin)]


def get_document_service(container: ContainerDep, session: SessionDep) -> DocumentService:
    return DocumentService(session, container.settings, container.file_store, container.vector_store)


DocumentServiceDep = Annotated[DocumentService, Depends(get_document_service)]


def client_ip(request: Request) -> str | None:
    # Visitor IP forwarded by the web portal, trusted only after the internal-key check passed.
    trusted = request.scope.get("state", {}).get(TRUSTED_CLIENT_IP)
    if trusted:
        return trusted
    # Behind a reverse proxy, run uvicorn with --proxy-headers so this is the real client IP.
    return request.client.host if request.client else None
