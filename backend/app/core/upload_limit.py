"""Reject oversized request bodies *before* they are read (pure ASGI middleware).

The upload route also enforces the limit while streaming (for chunked
requests without Content-Length); this layer stops the obvious cases early so
a 2 GB upload is not spooled to disk first.
"""

from __future__ import annotations

import json

from starlette.types import ASGIApp, Receive, Scope, Send


class MaxBodySizeMiddleware:
    def __init__(self, app: ASGIApp, max_bytes: int) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope.get("method") in ("POST", "PUT", "PATCH"):
            for name, value in scope.get("headers", []):
                if name == b"content-length":
                    try:
                        too_big = int(value) > self.max_bytes
                    except ValueError:
                        too_big = True
                    if too_big:
                        body = json.dumps(
                            {"error": {"code": "payload_too_large", "message": "Request body too large"}}
                        ).encode()
                        await send(
                            {
                                "type": "http.response.start",
                                "status": 413,
                                "headers": [(b"content-type", b"application/json"), (b"connection", b"close")],
                            }
                        )
                        await send({"type": "http.response.body", "body": body})
                        return
                    break
        await self.app(scope, receive, send)
