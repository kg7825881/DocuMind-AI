"""Health and metrics endpoints for orchestration and monitoring."""

from typing import Literal

import structlog
from fastapi import APIRouter, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel

from documind.core.errors import ServiceUnavailableError
from documind.core.settings import Settings
from documind.db.database import Database

logger = structlog.get_logger(__name__)
router = APIRouter()


class HealthStatus(BaseModel):
    status: Literal["ok"] = "ok"


@router.get("/health/live", tags=["operations"])
async def live() -> HealthStatus:
    """The process is running. Checks nothing else, so an outage elsewhere
    never causes healthy API processes to be restarted."""
    return HealthStatus()


@router.get("/health/ready", tags=["operations"])
async def ready(request: Request) -> HealthStatus:
    """The API can serve traffic. Only PostgreSQL is essential: losing Redis or
    storage degrades some features but should not take chat offline."""
    database: Database = request.app.state.database
    settings: Settings = request.app.state.settings
    try:
        await database.ping(settings.health_check_timeout_seconds)
    except Exception as error:
        logger.warning("not_ready", component="postgresql", error_type=type(error).__name__)
        raise ServiceUnavailableError from error
    return HealthStatus()


@router.get("/metrics", include_in_schema=False)
async def metrics() -> Response:
    """Not routed by the public proxy; reachable on the internal network only."""
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
