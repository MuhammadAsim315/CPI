"""Gateway authentication between the web portal server and this API (pure ASGI middleware).

When the API is published on a public URL (e.g. a Cloudflare tunnel so a Vercel-hosted
frontend can reach it), INTERNAL_API_KEY makes it callable ONLY by our own portal server:
every /api/v1 request must carry ``X-Internal-Key``. User authentication (JWT) still applies
on top of this; the key only proves "this request came through the portal".

Because requests then arrive via the portal, the portal also forwards the visitor's IP in
``X-Client-IP``. It is trusted only on requests that passed the key check, and is used for
per-user rate limiting and the audit log (otherwise every user would share Vercel's IP).
"""

from __future__ import annotations

import hmac
import json

from starlette.types import ASGIApp, Receive, Scope, Send

TRUSTED_CLIENT_IP = "trusted_client_ip"


class InternalKeyMiddleware:
    def __init__(self, app: ASGIApp, key: str, protected_prefix: str) -> None:
        self.app = app
        self.key = key.encode()
        self.prefix = protected_prefix

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["path"].startswith(self.prefix):
            headers = dict(scope.get("headers", []))
            supplied = headers.get(b"x-internal-key", b"")
            if not hmac.compare_digest(supplied, self.key):  # constant-time comparison
                body = json.dumps({"error": {"code": "forbidden", "message": "Direct API access is not allowed"}}).encode()
                await send({"type": "http.response.start", "status": 403,
                            "headers": [(b"content-type", b"application/json")]})
                await send({"type": "http.response.body", "body": body})
                return
            client_ip = headers.get(b"x-client-ip", b"").decode("latin-1").strip()
            if client_ip and len(client_ip) <= 45:
                scope.setdefault("state", {})[TRUSTED_CLIENT_IP] = client_ip
        await self.app(scope, receive, send)
