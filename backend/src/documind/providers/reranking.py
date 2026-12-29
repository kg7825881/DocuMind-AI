"""Scores how well each passage answers a question, through a Cohere-style service.

``python -m documind.reranker`` is one, and so are vLLM and several hosted services.
"""

import httpx

from documind.core.settings import ApiSettings


class RerankError(Exception):
    """The service failed or is not running. Search continues without it."""


class Reranker:
    def __init__(self, settings: ApiSettings) -> None:
        key = settings.reranker_api_key
        self.model = settings.reranker_model if settings.reranker_base_url else None
        self._client = httpx.AsyncClient(
            base_url=settings.reranker_base_url or "",
            headers={"Authorization": f"Bearer {key.get_secret_value()}"} if key else {},
            timeout=httpx.Timeout(settings.reranker_timeout_seconds, connect=1),
        )

    async def score(self, question: str, passages: list[str]) -> list[float]:
        """One score from 0 to 1 per passage, in order."""
        try:
            response = await self._client.post(
                "/rerank",
                json={"model": self.model, "query": question, "documents": passages},
            )
            response.raise_for_status()
            scores = {
                int(item["index"]): float(item["relevance_score"])
                for item in response.json()["results"]
            }
            return [scores[index] for index in range(len(passages))]
        except httpx.HTTPStatusError as error:
            raise RerankError(f"status {error.response.status_code}") from error
        except (httpx.HTTPError, KeyError, TypeError, ValueError) as error:
            raise RerankError(type(error).__name__) from error

    async def close(self) -> None:
        await self._client.aclose()
