"""Background task entry points."""

from celery import shared_task
from redis import Redis

from documind.core.settings import get_settings

PING_KEY_PREFIX = "documind:ping:"


@shared_task(name="system.ping")
def ping(token: str) -> None:
    """Prove that a queued task reaches a worker, by leaving a short-lived mark."""
    with Redis.from_url(get_settings().cache_url.get_secret_value()) as cache:
        cache.set(f"{PING_KEY_PREFIX}{token}", "ok", ex=60)
