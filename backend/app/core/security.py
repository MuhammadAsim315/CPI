"""JWT verification and the authenticated-principal model.

Contract with Module (i) Authentication (token *issuer*): access tokens are
HS256-signed JWTs with these claims::

    sub            user_id (string)
    company_id     tenant id            -> every query is scoped by this
    role_id        business role id     -> matches Document.allowed_roles
    department_id  department id
    clearance      0..3 (Classification)
    is_admin       HR/Admin flag (SRDS Table 1)
    iss / aud      fixed issuer & audience
    iat / exp      issued-at / expiry   (required)
    jti            unique token id      (required; logout revokes it)
    type           "access"

The tenant id is ALWAYS taken from the verified token, never from the request
body or query string (SR-08 tenant isolation). On every request the user is
re-loaded from the database so deactivated users and changed permissions take
effect immediately instead of after token expiry.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt

from app.core.config import Settings
from app.core.errors import UnauthorizedError

_REQUIRED_CLAIMS = ["sub", "exp", "iat", "iss", "aud", "company_id", "type", "jti"]


@dataclass(frozen=True, slots=True)
class Principal:
    user_id: int
    company_id: int
    role_id: int | None
    department_id: int | None
    clearance: int
    is_admin: bool
    token_jti: str | None = None  # set for request principals; used by logout
    token_exp: datetime | None = None


def decode_access_token(token: str, settings: Settings) -> dict[str, Any]:
    try:
        claims = jwt.decode(
            token,
            settings.jwt_secret.get_secret_value(),
            algorithms=[settings.jwt_algorithm],  # explicit allow-list: blocks "alg: none" / alg confusion
            audience=settings.jwt_audience,
            issuer=settings.jwt_issuer,
            leeway=settings.jwt_leeway_seconds,
            options={"require": _REQUIRED_CLAIMS},
        )
    except jwt.ExpiredSignatureError as exc:
        raise UnauthorizedError("Token expired", code="token_expired") from exc
    except jwt.PyJWTError as exc:
        raise UnauthorizedError("Invalid authentication token", code="invalid_token") from exc
    if claims.get("type") != "access":
        raise UnauthorizedError("Invalid token type", code="invalid_token")
    company_id = claims.get("company_id")
    if not isinstance(company_id, int) or isinstance(company_id, bool) or company_id <= 0:
        raise UnauthorizedError("Invalid tenant claim", code="invalid_token")
    if not str(claims.get("sub", "")).isdigit():
        raise UnauthorizedError("Invalid subject claim", code="invalid_token")
    return claims


def create_access_token(
    settings: Settings,
    *,
    user_id: int,
    company_id: int,
    role_id: int | None,
    department_id: int | None,
    clearance: int,
    is_admin: bool,
    expires_minutes: int | None = None,
) -> str:
    """Issue a token in the agreed format.

    Used by the login/signup endpoints (``app/api/routes/auth.py``), the dev seed
    script and the tests. It is the reference implementation of the token contract.
    """
    now = datetime.now(UTC)
    payload = {
        "sub": str(user_id),
        "company_id": company_id,
        "role_id": role_id,
        "department_id": department_id,
        "clearance": clearance,
        "is_admin": is_admin,
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
        "iat": now,
        "exp": now + timedelta(minutes=expires_minutes or settings.access_token_expire_minutes),
        "type": "access",
        "jti": uuid.uuid4().hex,
    }
    return jwt.encode(payload, settings.jwt_secret.get_secret_value(), algorithm=settings.jwt_algorithm)
