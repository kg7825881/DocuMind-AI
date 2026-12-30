"""Finds the evidence for a question: both searches, combined, then reranked."""

import asyncio
import hashlib
import json
import time
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from uuid import UUID

import structlog
from sqlalchemy import select

from documind.core.metrics import STAGE_DURATION
from documind.db.database import Database
from documind.db.models import Tenant
from documind.modules.retrieval.config import RagConfig
from documind.modules.retrieval.search import (
    Passage,
    Scope,
    load_passages,
    search_by_keyword,
    search_by_meaning,
)
from documind.providers.cache import Cache
from documind.providers.embedding import Embedder, EmbeddingError
from documind.providers.reranking import Reranker, RerankError

logger = structlog.get_logger(__name__)

_CACHE_SECONDS = 10 * 60


@dataclass(frozen=True)
class Evidence:
    passage: Passage
    # From the reranker, or None if it was not used.
    score: float | None


@dataclass
class Retrieval:
    """Best evidence first. Empty means the documents do not cover the question."""

    evidence: list[Evidence] = field(default_factory=list)
    # Services that were unavailable, so the result may be worse than usual.
    degraded: list[str] = field(default_factory=list)
    stage_ms: dict[str, float] = field(default_factory=dict)

    @contextmanager
    def timed(self, stage: str) -> Iterator[None]:
        started = time.perf_counter()
        try:
            yield
        finally:
            seconds = time.perf_counter() - started
            self.stage_ms[stage] = round(seconds * 1000, 1)
            STAGE_DURATION.labels(stage).observe(seconds)


def fuse(rankings: Iterable[list[UUID]], constant: int) -> list[UUID]:
    """Reciprocal rank fusion. Ranks can be compared between searches; scores cannot."""
    scores: dict[UUID, float] = {}
    for ranking in rankings:
        for rank, chunk_id in enumerate(ranking, start=1):
            scores[chunk_id] = scores.get(chunk_id, 0) + 1 / (constant + rank)
    return sorted(scores, key=lambda chunk_id: -scores[chunk_id])


class Retriever:
    def __init__(
        self,
        database: Database,
        embedder: Embedder,
        reranker: Reranker,
        cache: Cache,
        config: RagConfig,
    ) -> None:
        self._database = database
        self._embedder = embedder
        self._reranker = reranker
        self._cache = cache
        self._config = config

    async def find(self, scope: Scope, question: str) -> Retrieval:
        result = Retrieval()
        question = " ".join(question.split())
        key = await self._cache_key(scope, question)
        cached = await self._cache.get(key)
        if cached is not None:
            ranked = [(UUID(chunk_id), score) for chunk_id, score in cached]
        else:
            ranked = await self._rank(scope, question, result)
            if not result.degraded:
                await self._cache.set(
                    key,
                    [(str(chunk_id), score) for chunk_id, score in ranked],
                    ttl_seconds=_CACHE_SECONDS,
                )
        # Text is always read now, through the access rule. The cache holds only IDs.
        async with self._database.tenant_session(scope.reader.tenant_id) as db:
            passages = await load_passages(db, scope, [chunk_id for chunk_id, _ in ranked])
        result.evidence = self._fit(
            Evidence(passages[chunk_id], score)
            for chunk_id, score in ranked
            if chunk_id in passages
        )
        return result

    async def _cache_key(self, scope: Scope, question: str) -> str:
        """Changes with anything that could change the result, including any access change."""
        async with self._database.tenant_session(scope.reader.tenant_id) as db:
            epoch = await db.scalar(
                select(Tenant.knowledge_epoch).where(Tenant.id == scope.reader.tenant_id)
            )
        parts = [
            str(scope.reader.tenant_id),
            epoch,
            str(scope.reader.user_id),
            scope.reader.is_admin,
            sorted(map(str, scope.collection_ids)),
            sorted(map(str, scope.document_ids)),
            asdict(self._config),
            self._embedder.model,
            self._embedder.query_prefix,
            self._reranker.model,
            question,
        ]
        return "search:" + hashlib.sha256(json.dumps(parts).encode()).hexdigest()

    async def _rank(
        self, scope: Scope, question: str, result: Retrieval
    ) -> list[tuple[UUID, float | None]]:
        similar, by_keyword = await asyncio.gather(
            self._by_meaning(scope, question, result), self._by_keyword(scope, question, result)
        )
        candidates = fuse(
            ([chunk_id for chunk_id, _ in similar], by_keyword), self._config.fusion_constant
        )[: self._config.rerank_candidates]
        if not candidates:
            return []
        if self._reranker.model is not None:
            try:
                return await self._rerank(scope, question, candidates, result)
            except RerankError as error:
                _unavailable("reranker", error, result)
        # No score says how good these are, so the closest one decides for all.
        if similar and similar[0][1] < self._config.min_similarity:
            return []
        return [(chunk_id, None) for chunk_id in candidates]

    async def _by_meaning(
        self, scope: Scope, question: str, result: Retrieval
    ) -> list[tuple[UUID, float]]:
        if not self._config.use_semantic_search:
            return []
        try:
            with result.timed("embed"):
                vector = await self._embedder.embed_question(question)
        except EmbeddingError as error:
            _unavailable("embedder", error, result)
            return []
        with result.timed("semantic_search"):
            async with self._database.tenant_session(scope.reader.tenant_id) as db:
                return await search_by_meaning(
                    db, scope, vector, self._embedder.model, self._config
                )

    async def _by_keyword(self, scope: Scope, question: str, result: Retrieval) -> list[UUID]:
        if not self._config.use_keyword_search:
            return []
        with result.timed("keyword_search"):
            async with self._database.tenant_session(scope.reader.tenant_id) as db:
                return await search_by_keyword(db, scope, question, self._config)

    async def _rerank(
        self, scope: Scope, question: str, candidates: list[UUID], result: Retrieval
    ) -> list[tuple[UUID, float | None]]:
        async with self._database.tenant_session(scope.reader.tenant_id) as db:
            passages = await load_passages(db, scope, candidates)
        ordered = [chunk_id for chunk_id in candidates if chunk_id in passages]
        texts = [f"{passages[i].context_header}\n\n{passages[i].content}" for i in ordered]
        if not texts:
            return []
        with result.timed("rerank"):
            scores = await self._reranker.score(question, texts)
        best = sorted(zip(ordered, scores, strict=True), key=lambda pair: -pair[1])
        return [
            (chunk_id, score) for chunk_id, score in best if score >= self._config.min_rerank_score
        ]

    def _fit(self, ranked: Iterable[Evidence]) -> list[Evidence]:
        """Whole passages, best first, while they fit. Always at least one."""
        chosen: list[Evidence] = []
        used = 0
        for evidence in ranked:
            used += evidence.passage.token_count
            if chosen and used > self._config.context_tokens:
                break
            chosen.append(evidence)
            if len(chosen) == self._config.max_passages:
                break
        return chosen


def _unavailable(component: str, error: Exception, result: Retrieval) -> None:
    logger.warning("search_degraded", component=component, error_type=type(error).__name__)
    result.degraded.append(component)
