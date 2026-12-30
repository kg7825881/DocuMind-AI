"""A small cache in Redis. Without Redis, everything is simply a miss."""

import asyncio
import json
from typing import Any

import structlog
from redis.asyncio import Redis
from redis.exceptions import RedisError

logger = structlog.get_logger(__name__)

_TIMEOUT_SECONDS = 0.5


class Cache:
    def __init__(self, redis_url: str) -> None:
        self._redis: Redis = Redis.from_url(redis_url)

    async def get(self, key: str) -> Any | None:
        try:
            async with asyncio.timeout(_TIMEOUT_SECONDS):
                value = await self._redis.get(f"documind:cache:{key}")
            return None if value is None else json.loads(value)
        except (RedisError, OSError, TimeoutError, ValueError) as error:
            logger.warning("cache_skipped", component="redis", error_type=type(error).__name__)
            return None

    async def set(self, key: str, value: Any, *, ttl_seconds: int) -> None:
        try:
            async with asyncio.timeout(_TIMEOUT_SECONDS):
                await self._redis.set(f"documind:cache:{key}", json.dumps(value), ex=ttl_seconds)
        except (RedisError, OSError, TimeoutError) as error:
            logger.warning("cache_skipped", component="redis", error_type=type(error).__name__)

    async def check(self) -> None:
        """Raise if Redis does not answer."""
        await self._redis.ping()

    async def close(self) -> None:
        await self._redis.aclose()
