import asyncio

import pytest
from testcontainers.community.redis import RedisContainer

from documind.providers.rate_limit import RateLimiter


async def exercise(limiter: RateLimiter, key: str) -> None:
    results = await asyncio.gather(*(limiter.hit(key, limit=3, window_seconds=1) for _ in range(5)))
    assert [r is None for r in results].count(True) == 3
    assert await limiter.hit("other", limit=3, window_seconds=1) is None
    await asyncio.sleep(1.1)
    assert await limiter.hit(key, limit=1, window_seconds=60) is None
    assert 0 < (await limiter.hit(key, limit=1, window_seconds=60) or 0) <= 60
    await limiter.clear(key)
    assert await limiter.hit(key, limit=1, window_seconds=60) is None


async def test_limits_are_shared_between_processes_through_redis() -> None:
    with RedisContainer("redis:8.6.10-alpine") as container:
        address = f"{container.get_container_host_ip()}:{container.get_exposed_port(6379)}"
        first, second = (RateLimiter(f"redis://{address}/0") for _ in range(2))
        await exercise(first, "a")
        await first.hit("shared", limit=1, window_seconds=60)
        assert await second.hit("shared", limit=1, window_seconds=60) is not None
        await first.close()
        await second.close()


async def test_limits_still_apply_without_redis(monkeypatch: pytest.MonkeyPatch) -> None:
    limiter = RateLimiter("redis://127.0.0.1:1/0")
    await exercise(limiter, "a")
    monkeypatch.setattr("documind.providers.rate_limit._MAX_LOCAL_KEYS", 2)
    await limiter.hit("b", limit=1, window_seconds=60)
    await limiter.close()
