"""Background task entry points."""

import asyncio

import structlog
from celery import shared_task
from redis import Redis

from documind.core.settings import Settings, get_settings
from documind.db.database import Database
from documind.modules.ingestion import cleanup, runner
from documind.providers.storage import BlobStorage

logger = structlog.get_logger(__name__)

PING_KEY_PREFIX = "documind:ping:"


@shared_task(name="system.ping")
def ping(token: str) -> None:
    """Prove that a queued task reaches a worker, by leaving a short-lived mark."""
    with Redis.from_url(get_settings().cache_url.get_secret_value()) as cache:
        cache.set(f"{PING_KEY_PREFIX}{token}", "ok", ex=60)


@shared_task(name="jobs.run_next")
def run_next() -> None:
    """Do one due job, then look for another. Running this too often is harmless."""
    if asyncio.run(runner.run_next(get_settings())):
        run_next.delay()


@shared_task(name="maintenance.clean_up")
def clean_up() -> None:
    asyncio.run(_clean_up(get_settings()))


async def _clean_up(settings: Settings) -> None:
    database = Database(settings)
    try:
        await cleanup.delete_expired_rows(database)
        removed = await cleanup.delete_orphaned_files(database, BlobStorage(settings))
        logger.info("housekeeping_done", count=removed)
    finally:
        await database.close()
