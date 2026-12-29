"""Runs the questions through the real search, in a database of its own."""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Any

from sqlalchemy import select, update
from tests.integration.world import Person, World

from documind.core.settings import ApiSettings
from documind.db.database import Database
from documind.db.models import Document, DocumentVersion
from documind.modules.access import Reader
from documind.modules.ingestion import pipeline
from documind.modules.retrieval.config import RagConfig
from documind.modules.retrieval.retriever import Retrieval, Retriever
from documind.modules.retrieval.search import Scope
from documind.providers.cache import Cache
from documind.providers.embedding import Embedder
from documind.providers.reranking import Reranker
from evaluation.dataset import Case, SourceFile


class NoCache(Cache):
    def __init__(self) -> None:
        pass

    async def get(self, key: str) -> Any | None:
        return None

    async def set(self, key: str, value: Any, *, ttl_seconds: int) -> None:
        pass


class RememberingEmbedder(Embedder):
    """Comparing settings asks for the same vectors many times."""

    def __init__(self, settings: ApiSettings) -> None:
        super().__init__(settings)
        self._known: dict[str, list[float]] = {}

    async def embed(self, texts: list[str]) -> list[list[float]]:
        new = [text for text in dict.fromkeys(texts) if text not in self._known]
        for start in range(0, len(new), self.batch_size):
            batch = new[start : start + self.batch_size]
            self._known |= zip(batch, await super().embed(batch), strict=True)
        return [self._known[text] for text in texts]


class RememberingReranker(Reranker):
    def __init__(self, settings: ApiSettings) -> None:
        super().__init__(settings)
        self._known: dict[tuple[str, str], float] = {}

    async def score(self, question: str, passages: list[str]) -> list[float]:
        new = [text for text in passages if (question, text) not in self._known]
        if new:
            scores = await super().score(question, new)
            self._known |= {
                (question, text): score for text, score in zip(new, scores, strict=True)
            }
        return [self._known[question, text] for text in passages]


@dataclass(frozen=True)
class Library:
    """One organization with every document, and somebody who may read them all."""

    person: Person
    passages: int

    @property
    def reader(self) -> Reader:
        return Reader(self.person.id, self.person.tenant_id, is_admin=False)


async def build_library(
    owner: Database, settings: ApiSettings, embedder: Embedder, files: Sequence[SourceFile]
) -> Library:
    """The title is the file name, including its ending, so that quotes can name it."""
    world = World(owner, settings)
    tenant = await world.tenant()
    person = await world.person(tenant)
    collection = await world.collection(tenant, "organization")
    total = 0
    for file in files:
        document = await world.document(tenant, collection)
        async with owner.session_without_tenant() as db:
            await db.execute(
                update(Document).where(Document.id == document).values(title=file.name)
            )
            version = (
                await db.scalars(
                    select(DocumentVersion).where(DocumentVersion.document_id == document)
                )
            ).one()
            version.chunk_count = len(file.drafts)
            profile = await pipeline.get_profile_id(db, embedder.model)
            title = _title(file.name)
            texts = [f"{draft.header(title)}\n\n{draft.content}" for draft in file.drafts]
            vectors = await embedder.embed(texts)
            await pipeline.save_chunks(db, version, title, 0, file.drafts, vectors, profile)
        total += len(file.drafts)
    return Library(person, total)


def _title(name: str) -> str:
    """What a person would see: uploading a file removes the ending."""
    return name.rpartition(".")[0]


async def search_all(
    database: Database,
    embedder: Embedder,
    reranker: Reranker,
    config: RagConfig,
    reader: Reader,
    cases: Sequence[Case],
) -> list[tuple[Case, Retrieval]]:
    retriever = Retriever(database, embedder, reranker, NoCache(), config)
    return [(case, await retriever.find(Scope(reader), case.complete_question)) for case in cases]


def without_thresholds(config: RagConfig) -> RagConfig:
    """To see how everything is ranked, and to choose the thresholds from the scores."""
    return replace(config, min_rerank_score=-1, min_similarity=-1)
