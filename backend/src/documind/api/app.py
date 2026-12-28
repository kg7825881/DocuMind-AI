"""Creates the HTTP application."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import structlog
from fastapi import APIRouter, FastAPI

from documind.api import health
from documind.api.middleware import RequestContextMiddleware
from documind.api.problems import install_error_handlers
from documind.api.routes import admin, auth, collections, documents, me, users
from documind.core.logging import configure_logging
from documind.core.settings import ApiSettings, get_api_settings
from documind.db.database import Database
from documind.modules.identity.sessions import SessionService
from documind.providers.rate_limit import RateLimiter
from documind.providers.storage import BlobStorage
from documind.worker.queue import WorkQueue

logger = structlog.get_logger(__name__)


def create_app(settings: ApiSettings | None = None) -> FastAPI:
    settings = settings or get_api_settings()
    configure_logging(settings.log_level, include_exception_messages=not settings.is_deployed)
    database = Database(settings)
    limiter = RateLimiter(settings.cache_url.get_secret_value())
    queue = WorkQueue(settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        # Connections open on first use, so the API starts even if PostgreSQL is
        # briefly unavailable and reports that through /health/ready.
        logger.info("api_started", environment=settings.environment.value)
        yield
        queue.close()
        await limiter.close()
        await database.close()
        logger.info("api_stopped")

    app = FastAPI(
        title="DocuMind AI",
        version="0.1.0",
        lifespan=lifespan,
        openapi_url=None if settings.is_deployed else "/api/openapi.json",
        docs_url=None if settings.is_deployed else "/api/docs",
        redoc_url=None,
    )
    app.state.settings = settings
    app.state.database = database
    app.state.storage = BlobStorage(settings)
    app.state.queue = queue
    app.state.sessions = SessionService(database, settings, limiter)
    app.add_middleware(RequestContextMiddleware)
    install_error_handlers(app)
    app.include_router(health.router)
    api = APIRouter(prefix="/api/v1")
    for module in (auth, me, users, collections, documents, admin):
        api.include_router(module.router)
    app.include_router(api)
    return app
