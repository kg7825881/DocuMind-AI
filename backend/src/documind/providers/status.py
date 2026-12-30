"""Quick checks of the services behind the API, for the admin page.

``documind check`` is the thorough version. It also runs a task and a long prompt.
"""

import asyncio
from collections.abc import Awaitable, Callable
from typing import Literal

import structlog

from documind.providers.cache import Cache
from documind.providers.embedding import Embedder
from documind.providers.llm import LanguageModel
from documind.providers.reranking import Reranker
from documind.providers.storage import BlobStorage

logger = structlog.get_logger(__name__)

ServiceStatus = Literal["working", "down", "not_configured"]
# None stands for a service that is switched off.
ServiceChecks = dict[str, Callable[[], Awaitable[object]] | None]

# A local model may first need to load.
_TIMEOUT_SECONDS = 10


def service_checks(
    storage: BlobStorage,
    cache: Cache,
    embedder: Embedder,
    reranker: Reranker,
    model: LanguageModel,
) -> ServiceChecks:
    return {
        "answering": model.check,
        "embedding": lambda: embedder.embed(["ready?"]),
        "reranking": (lambda: reranker.score("ready?", ["Yes."])) if reranker.model else None,
        "storage": storage.check,
        "cache": cache.check,
    }


async def check_services(checks: ServiceChecks) -> dict[str, ServiceStatus]:
    async def run(name: str) -> ServiceStatus:
        check = checks[name]
        if check is None:
            return "not_configured"
        try:
            async with asyncio.timeout(_TIMEOUT_SECONDS):
                await check()
        except Exception as error:  # noqa: BLE001 - any failure means it is down
            logger.warning("service_down", component=name, error_type=type(error).__name__)
            return "down"
        return "working"

    return dict(zip(checks, await asyncio.gather(*map(run, checks)), strict=True))
