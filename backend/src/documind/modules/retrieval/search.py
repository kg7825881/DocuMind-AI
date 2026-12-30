"""The two searches. Both see only passages the reader may read, never more."""

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import ARRAY, Float, Select, Uuid, column, func, literal, or_, select, text, true
from sqlalchemy.ext.asyncio import AsyncSession

from documind.db.models import (
    EMBEDDING_DIMENSIONS,
    Chunk,
    ChunkEmbedding,
    Document,
    DocumentVersion,
    EmbeddingProfile,
)
from documind.db.vector import HalfVector
from documind.modules.access import Reader, readable_documents
from documind.modules.retrieval.config import RagConfig

# The approximate index misses good passages when many of its results are unreadable.
# Asking for more than needed, then sorting them again, recovers nearly all of them.
_INDEX_RESULTS = 200


@dataclass(frozen=True)
class Scope:
    """Whose question it is, and what it is limited to: these collections and documents.

    Both empty means everything. A chosen document that is gone or closed still counts as
    chosen, so losing access never widens the search.
    """

    reader: Reader
    collection_ids: tuple[UUID, ...] = ()
    document_ids: tuple[UUID, ...] = ()


def _documents(scope: Scope) -> Select[Document]:
    chosen = or_(
        Document.collection_id.in_(scope.collection_ids), Document.id.in_(scope.document_ids)
    )
    return readable_documents(scope.reader).where(
        Document.active_version_id.is_not(None),
        chosen if scope.collection_ids or scope.document_ids else true(),
    )


def _versions(scope: Scope) -> Select[UUID | None]:
    return _documents(scope).with_only_columns(Document.active_version_id)


async def search_by_meaning(
    db: AsyncSession, scope: Scope, vector: list[float], model: str, config: RagConfig
) -> list[tuple[UUID, float]]:
    """The nearest passages with their similarity, from -1 to 1, best first."""
    versions = _versions(scope).subquery()
    readable = await db.scalar(
        select(func.coalesce(func.sum(DocumentVersion.chunk_count), 0)).join(
            versions, versions.c.active_version_id == DocumentVersion.id
        )
    )
    is_exact = (readable or 0) <= config.exact_search_limit
    distance = ChunkEmbedding.embedding.op("<=>", return_type=Float)(
        literal(vector, HalfVector(EMBEDDING_DIMENSIONS))
    )
    profile = select(EmbeddingProfile.id).where(EmbeddingProfile.model == model).scalar_subquery()
    nearest = (
        select(ChunkEmbedding.chunk_id, distance.label("distance"))
        .join(versions, versions.c.active_version_id == ChunkEmbedding.version_id)
        .where(ChunkEmbedding.profile_id == profile)
    )
    if is_exact:
        # The addition keeps PostgreSQL from choosing the approximate index.
        nearest = nearest.order_by(distance + 0).limit(config.search_results)
    else:
        await db.execute(text("SET LOCAL hnsw.iterative_scan = relaxed_order"))
        await db.execute(text(f"SET LOCAL hnsw.ef_search = {_INDEX_RESULTS}"))
        nearest = nearest.order_by(distance).limit(_INDEX_RESULTS)
    found = sorted((await db.execute(nearest)).all(), key=lambda row: row.distance)
    return [(row.chunk_id, 1 - row.distance) for row in found[: config.search_results]]


async def search_by_keyword(
    db: AsyncSession, scope: Scope, question: str, config: RagConfig
) -> list[UUID]:
    """Passages that share words with the question, rare words counting most."""
    versions = func.array(_versions(scope).scalar_subquery(), type_=ARRAY(Uuid))
    found = func.search_chunks_by_keyword(question, versions, config.search_results).table_valued(
        column("chunk_id", Uuid), column("score", Float)
    )
    rows = await db.scalars(select(found.c.chunk_id).order_by(found.c.score.desc()))
    return list(rows)


@dataclass(frozen=True)
class Passage:
    chunk_id: UUID
    document_id: UUID
    version_id: UUID
    version_no: int
    title: str
    heading_path: tuple[str, ...]
    # Title and headings as they were indexed.
    context_header: str
    content: str
    token_count: int
    line_start: int | None
    line_end: int | None
    page_start: int | None
    page_end: int | None
    row_start: int | None
    row_end: int | None


async def load_passages(
    db: AsyncSession, scope: Scope, chunk_ids: list[UUID]
) -> dict[UUID, Passage]:
    """The only way passage text leaves the database for a model or a person.

    It applies the access rule again, so an outdated or wrong ID finds nothing.
    """
    rows = await db.execute(
        _documents(scope)
        .join(Chunk, Chunk.version_id == Document.active_version_id)
        .join(DocumentVersion, DocumentVersion.id == Chunk.version_id)
        .where(Chunk.id.in_(chunk_ids))
        .with_only_columns(Chunk, Document.title, DocumentVersion.version_no)
    )
    return {
        chunk.id: Passage(
            chunk_id=chunk.id,
            document_id=chunk.document_id,
            version_id=chunk.version_id,
            version_no=version_no,
            title=title,
            heading_path=tuple(chunk.heading_path),
            context_header=chunk.context_header,
            content=chunk.content,
            token_count=chunk.token_count,
            line_start=chunk.line_start,
            line_end=chunk.line_end,
            page_start=chunk.page_start,
            page_end=chunk.page_end,
            row_start=chunk.row_start,
            row_end=chunk.row_end,
        )
        for chunk, title, version_no in rows
    }
