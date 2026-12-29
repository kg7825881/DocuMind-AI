"""Turns text into vectors through any OpenAI-compatible service."""

from types import TracebackType
from typing import Self

import httpx

from documind.core.settings import Settings
from documind.db.models import EMBEDDING_DIMENSIONS

# The exact wording matters. In our evaluation, one added space at the end made search
# worse than no instruction at all.
_QUERY_PREFIXES = {
    "qwen3-embedding": (
        "Instruct: Given a web search query, retrieve relevant passages that answer the query\n"
        "Query:"
    ),
}


def query_prefix(settings: Settings) -> str:
    if settings.embedding_query_prefix is not None:
        return settings.embedding_query_prefix
    name = settings.embedding_model.lower().rpartition("/")[2]
    return next((text for model, text in _QUERY_PREFIXES.items() if name.startswith(model)), "")


class EmbeddingError(Exception):
    """The service failed or answered with something unusable. Worth retrying."""


class Embedder:
    def __init__(self, settings: Settings) -> None:
        key = settings.embedding_api_key
        self.model = settings.embedding_model
        self.query_prefix = query_prefix(settings)
        self._batch_size = settings.embedding_batch_size
        self._client = httpx.AsyncClient(
            base_url=settings.embedding_base_url,
            headers={"Authorization": f"Bearer {key.get_secret_value()}"} if key else {},
            timeout=httpx.Timeout(settings.embedding_timeout_seconds, connect=5),
        )

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self.close()

    async def close(self) -> None:
        await self._client.aclose()

    @property
    def batch_size(self) -> int:
        return self._batch_size

    async def embed_question(self, question: str) -> list[float]:
        return (await self.embed([self.query_prefix + question]))[0]

    async def embed(self, texts: list[str]) -> list[list[float]]:
        """One vector per text, in order. Send at most ``batch_size`` texts."""
        try:
            response = await self._client.post(
                "/embeddings",
                json={"model": self.model, "input": texts, "dimensions": EMBEDDING_DIMENSIONS},
            )
            response.raise_for_status()
            items = sorted(response.json()["data"], key=lambda item: item["index"])
            vectors = [[float(number) for number in item["embedding"]] for item in items]
        except httpx.HTTPStatusError as error:
            raise EmbeddingError(f"status {error.response.status_code}") from error
        except (httpx.HTTPError, KeyError, TypeError, ValueError) as error:
            raise EmbeddingError(type(error).__name__) from error
        # Storing a wrong vector would silently corrupt search, so check the shape.
        if len(vectors) != len(texts):
            raise EmbeddingError("wrong number of vectors")
        if any(len(vector) != EMBEDDING_DIMENSIONS for vector in vectors):
            raise EmbeddingError(f"vectors do not have {EMBEDDING_DIMENSIONS} dimensions")
        return vectors
