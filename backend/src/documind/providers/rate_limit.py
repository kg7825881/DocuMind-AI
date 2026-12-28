"""Counts attempts in Redis, or in this process while Redis is unavailable."""

import asyncio
import math
import time

import structlog
from redis.asyncio import Redis
from redis.exceptions import RedisError

logger = structlog.get_logger(__name__)

_REDIS_TIMEOUT_SECONDS = 0.5
_MAX_LOCAL_KEYS = 10_000


class RateLimiter:
    def __init__(self, redis_url: str) -> None:
        self._redis: Redis = Redis.from_url(redis_url)
        self._local: dict[str, tuple[int, float]] = {}

    async def hit(self, key: str, *, limit: int, window_seconds: int) -> int | None:
        """Record one attempt. Returns seconds to wait if over the limit, else None.

        Counting before the attempt means parallel requests cannot slip past.
        """
        name = f"documind:limit:{key}"
        try:
            async with (
                asyncio.timeout(_REDIS_TIMEOUT_SECONDS),
                self._redis.pipeline(transaction=True) as pipeline,
            ):
                pipeline.incr(name)
                pipeline.expire(name, window_seconds, nx=True)
                pipeline.ttl(name)
                count, _, remaining = await pipeline.execute()
        except (RedisError, OSError, TimeoutError) as error:
            logger.warning(
                "rate_limit_fallback", component="redis", error_type=type(error).__name__
            )
            count, remaining = self._hit_locally(key, window_seconds)
        return max(1, remaining) if count > limit else None

    async def clear(self, key: str) -> None:
        self._local.pop(key, None)
        try:
            async with asyncio.timeout(_REDIS_TIMEOUT_SECONDS):
                await self._redis.delete(f"documind:limit:{key}")
        except (RedisError, OSError, TimeoutError):
            pass  # The count expires on its own.

    async def close(self) -> None:
        await self._redis.aclose()

    def _hit_locally(self, key: str, window_seconds: int) -> tuple[int, int]:
        now = time.monotonic()
        if len(self._local) >= _MAX_LOCAL_KEYS:
            self._local = {k: v for k, v in self._local.items() if v[1] > now}
        count, resets_at = self._local.get(key, (0, 0.0))
        if resets_at <= now:
            count, resets_at = 0, now + window_seconds
        self._local[key] = (count + 1, resets_at)
        return count + 1, math.ceil(resets_at - now)
