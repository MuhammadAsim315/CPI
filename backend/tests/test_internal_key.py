"""INTERNAL_API_KEY gateway check (API published on a public tunnel URL, frontend on Vercel)."""

from __future__ import annotations

import httpx
from pydantic import SecretStr
from sqlalchemy import select

from app.db.session import get_sessionmaker
from app.main import create_app
from app.models import AuditLog

KEY = "portal-shared-secret-0123456789abcdef"
SIGNUP = {"company_name": "Gateway Co", "name": "Gate Admin", "email": "gate@co.test", "password": "Str0ng-Passw0rd!"}


async def _client(settings, container) -> httpx.AsyncClient:  # type: ignore[no-untyped-def]
    settings.internal_api_key = SecretStr(KEY)
    app = create_app(settings, container)
    app.state.container = container
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def test_api_rejects_requests_without_the_portal_key(settings, container) -> None:  # type: ignore[no-untyped-def]
    async with await _client(settings, container) as c:
        assert (await c.post("/api/v1/auth/signup-organization", json=SIGNUP)).status_code == 403
        bad = await c.post("/api/v1/auth/signup-organization", json=SIGNUP, headers={"X-Internal-Key": "guess"})
        assert bad.status_code == 403 and bad.json()["error"]["code"] == "forbidden"
        assert (await c.get("/health")).status_code == 200  # probes stay open
        ok = await c.post("/api/v1/auth/signup-organization", json=SIGNUP, headers={"X-Internal-Key": KEY})
        assert ok.status_code == 201


async def test_forwarded_client_ip_trusted_only_with_key(settings, container) -> None:  # type: ignore[no-untyped-def]
    async with await _client(settings, container) as c:
        r = await c.post(
            "/api/v1/auth/signup-organization",
            json=SIGNUP,
            headers={"X-Internal-Key": KEY, "X-Client-IP": "203.0.113.7"},
        )
        assert r.status_code == 201
    async with get_sessionmaker()() as s:
        ips = (await s.execute(select(AuditLog.ip_address).where(AuditLog.action == "org.created"))).scalars().all()
    assert ips == ["203.0.113.7"]  # audit log + rate limits see the real visitor, not Vercel


async def test_client_ip_header_ignored_without_gateway(client) -> None:  # type: ignore[no-untyped-def]
    # No INTERNAL_API_KEY configured: X-Client-IP must not be trusted (anyone could spoof it).
    r = await client.post("/api/v1/auth/signup-organization", json=SIGNUP, headers={"X-Client-IP": "203.0.113.7"})
    assert r.status_code == 201
    async with get_sessionmaker()() as s:
        ips = (await s.execute(select(AuditLog.ip_address).where(AuditLog.action == "org.created"))).scalars().all()
    assert ips != ["203.0.113.7"]
