"""FastAPI application factory for the Document Management & Ingestion service.

Run (development)::

    uvicorn app.main:create_app --factory --reload
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes import auth, documents, health
from app.container import Container, build_container
from app.core.config import Settings, get_settings
from app.core.errors import register_exception_handlers
from app.core.internal_key import InternalKeyMiddleware
from app.core.logging import configure_logging
from app.core.middleware import RequestContextMiddleware
from app.core.upload_limit import MaxBodySizeMiddleware
from app.db.session import dispose_engine

log = logging.getLogger(__name__)


def create_app(settings: Settings | None = None, container: Container | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        c = container or build_container(settings)
        app.state.container = c
        await c.vector_store.ensure_collection()
        worker_task: asyncio.Task[None] | None = None
        stop = asyncio.Event()
        if settings.run_worker_in_process:
            from app.worker import IngestionWorker

            await asyncio.to_thread(c.embedder.warmup)
            worker_task = asyncio.create_task(IngestionWorker(settings, c.pipeline).run_forever(stop))
            log.info("in_process_worker_enabled")
        try:
            yield
        finally:
            stop.set()
            if worker_task:
                await worker_task
            if container is None:  # only close what we created
                await c.vector_store.close()
                await dispose_engine()

    is_prod = settings.environment == "production"
    app = FastAPI(
        title=settings.app_name,
        version="1.0.0",
        description="Module (ii) - Document Management and Ingestion. "
        "Upload, parse, PII-redact, chunk, version, embed and index policy documents.",
        lifespan=lifespan,
        docs_url=None if is_prod else "/docs",
        redoc_url=None if is_prod else "/redoc",
        openapi_url=None if is_prod else "/openapi.json",
    )
    # Starlette runs the LAST added middleware OUTERMOST. Resulting order (outer -> inner):
    # CORS -> request context / security headers -> body-size guard -> routes.
    # CORS is outermost so even early 413 rejections carry CORS headers for the browser.
    app.add_middleware(MaxBodySizeMiddleware, max_bytes=settings.max_upload_bytes + 1024 * 1024)
    if settings.internal_api_key is not None:  # API published on a public URL (tunnel) -> portal-only access
        app.add_middleware(
            InternalKeyMiddleware,
            key=settings.internal_api_key.get_secret_value(),
            protected_prefix=settings.api_prefix,
        )
    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,  # bearer tokens, no cookies
        allow_methods=["GET", "POST", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
        expose_headers=["X-Request-ID", "Location"],
        max_age=600,
    )
    register_exception_handlers(app)
    app.include_router(health.router)
    app.include_router(auth.auth_router, prefix=settings.api_prefix)
    app.include_router(auth.org_router, prefix=settings.api_prefix)
    app.include_router(documents.router, prefix=settings.api_prefix)
    return app

