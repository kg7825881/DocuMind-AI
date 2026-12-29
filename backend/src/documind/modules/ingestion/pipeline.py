"""Turns an uploaded version into searchable chunks, then makes it the active one."""

import asyncio
import io
import json
from dataclasses import dataclass
from uuid import UUID

import structlog
from sqlalchemy import Uuid, delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from documind.core.settings import Settings
from documind.db.database import Database
from documind.db.models import (
    EMBEDDING_DIMENSIONS,
    Chunk,
    ChunkEmbedding,
    Document,
    DocumentVersion,
    EmbeddingProfile,
)
from documind.modules import documents, jobs
from documind.modules.access import bump_knowledge_epoch
from documind.modules.ingestion.blocks import DocumentError, Extraction
from documind.modules.ingestion.chunking import ChunkDraft, chunk
from documind.modules.ingestion.reading import read_file
from documind.modules.jobs import Claim, LeaseLostError
from documind.providers.embedding import Embedder
from documind.providers.storage import BlobStorage

logger = structlog.get_logger(__name__)


@dataclass(frozen=True)
class Services:
    database: Database
    storage: BlobStorage
    embedder: Embedder
    settings: Settings


async def ingest(services: Services, claim: Claim) -> None:
    async with jobs.holding(services.database, claim) as db:
        row = (
            await db.execute(
                select(DocumentVersion, Document.title)
                .join(Document, Document.id == DocumentVersion.document_id)
                .where(DocumentVersion.id == claim.target_id)
            )
        ).one_or_none()
        if row is None:  # erased meanwhile
            raise LeaseLostError
        version, title = row
        # Leftovers of an attempt that was interrupted.
        await _delete_chunks(db, version.id)
        version.status, version.stage = "processing", "extracting"
        version.error_code = version.error_detail = None
    if version.storage_key is None:
        raise DocumentError("file_removed", "The original file is no longer stored")

    # No transaction is open during the slow parts.
    extraction = await jobs.keep(services.database, claim, _extract(services, version))
    async with jobs.holding(services.database, claim) as db:
        await _set_stage(db, version.id, "chunking", page_count=extraction.page_count)
    if version.extracted_key is None and version.media_type in documents.SLOW_TO_READ:
        await _save_extraction(services, claim, version, extraction)
    # In a thread, because a long document would otherwise block lease renewals.
    drafts = await asyncio.to_thread(chunk, extraction.blocks)
    if not drafts:
        raise DocumentError("no_text", "No text was found in this file")

    async with jobs.holding(services.database, claim) as db:
        await _set_stage(db, version.id, "embedding", chunk_count=len(drafts))
        profile_id = await get_profile_id(db, services.embedder.model)
    size = services.embedder.batch_size
    for start in range(0, len(drafts), size):
        batch = drafts[start : start + size]
        vectors = await services.embedder.embed(
            [f"{draft.header(title)}\n\n{draft.content}" for draft in batch]
        )
        # Nobody can find these yet, because the version is not active.
        async with jobs.holding(services.database, claim) as db:
            await save_chunks(db, version, title, start, batch, vectors, profile_id)

    await _activate(services.database, claim, version)


async def _extract(services: Services, version: DocumentVersion) -> Extraction:
    if version.extracted_key is not None:
        return Extraction.from_json(json.loads(await services.storage.read(version.extracted_key)))
    data = await services.storage.read(documents.stored_file(version))
    return await read_file(services.settings, data, version.media_type)


async def _save_extraction(
    services: Services, claim: Claim, version: DocumentVersion, extraction: Extraction
) -> None:
    key = documents.new_storage_key(version.tenant_id)
    content = json.dumps(extraction.to_json()).encode()
    # The file first. If this stops in between, the daily sweep removes it.
    await services.storage.save(key, io.BytesIO(content))
    async with jobs.holding(services.database, claim) as db:
        await db.execute(
            update(DocumentVersion)
            .where(DocumentVersion.id == version.id)
            .values(extracted_key=key)
        )


async def _set_stage(db: AsyncSession, version_id: UUID, stage: str, **values: int | None) -> None:
    await db.execute(
        update(DocumentVersion)
        .where(DocumentVersion.id == version_id)
        .values(stage=stage, **values)
    )


async def get_profile_id(db: AsyncSession, model: str) -> UUID:
    await db.execute(
        insert(EmbeddingProfile)
        .values(model=model, dimensions=EMBEDDING_DIMENSIONS)
        .on_conflict_do_nothing()
    )
    return (
        await db.scalars(select(EmbeddingProfile.id).where(EmbeddingProfile.model == model))
    ).one()


async def save_chunks(
    db: AsyncSession,
    version: DocumentVersion,
    title: str,
    first_ordinal: int,
    drafts: list[ChunkDraft],
    vectors: list[list[float]],
    profile_id: UUID,
) -> None:
    # Ordered by time like every other ID, so the preview can page through them.
    ids = sorted(
        await db.scalars(
            select(func.uuidv7(type_=Uuid())).select_from(func.generate_series(1, len(drafts)))
        )
    )
    await db.execute(
        insert(Chunk),
        [
            {
                "id": chunk_id,
                "tenant_id": version.tenant_id,
                "document_id": version.document_id,
                "version_id": version.id,
                "ordinal": ordinal,
                "content": draft.content,
                "context_header": draft.header(title),
                "heading_path": list(draft.heading_path),
                # Every row must name the same columns, or only the first row's are used.
                **{
                    f"{unit}_{side}": place if draft.unit == unit else None
                    for unit in ("line", "page", "row")
                    for side, place in (("start", draft.start), ("end", draft.end))
                },
                "token_count": draft.token_count,
            }
            for ordinal, (chunk_id, draft) in enumerate(
                zip(ids, drafts, strict=True), start=first_ordinal
            )
        ],
    )
    await db.execute(
        insert(ChunkEmbedding),
        [
            {
                "tenant_id": version.tenant_id,
                "chunk_id": chunk_id,
                "profile_id": profile_id,
                "version_id": version.id,
                "embedding": vector,
            }
            for chunk_id, vector in zip(ids, vectors, strict=True)
        ],
    )


async def _activate(database: Database, claim: Claim, version: DocumentVersion) -> None:
    """Switch everyone to this version at once, unless something newer happened."""
    async with database.tenant_session(claim.tenant_id) as db:
        await bump_knowledge_epoch(db, claim.tenant_id)
        document = (
            await db.scalars(
                select(Document).where(Document.id == version.document_id).with_for_update()
            )
        ).one()
        await jobs.finish(db, claim)

        current_no = None
        if document.active_version_id is not None:
            current_no = await db.scalar(
                select(DocumentVersion.version_no).where(
                    DocumentVersion.id == document.active_version_id
                )
            )
        # A deleted document also cancels its jobs, so this is a second safeguard.
        if document.deleted_at is not None or (current_no or 0) > version.version_no:
            await _set_status(db, version.id, "superseded")
            await _delete_chunks(db, version.id)
            return
        if document.active_version_id is not None:
            await _set_status(db, document.active_version_id, "superseded")
        await db.execute(
            update(DocumentVersion)
            .where(DocumentVersion.id == version.id)
            .values(status="active", stage=None, activated_at=func.now())
        )
        document.active_version_id = version.id
        await jobs.add(db, claim.tenant_id, "purge", document.id)


async def _set_status(db: AsyncSession, version_id: UUID, status: str) -> None:
    await db.execute(
        update(DocumentVersion)
        .where(DocumentVersion.id == version_id)
        .values(status=status, stage=None)
    )


async def _delete_chunks(db: AsyncSession, version_id: UUID) -> None:
    await db.execute(delete(Chunk).where(Chunk.version_id == version_id))


async def give_up(database: Database, claim: Claim, code: str, detail: str) -> None:
    """Record why this version failed. The active version, if any, keeps serving."""
    async with database.tenant_session(claim.tenant_id) as db:
        await jobs.fail(db, claim, code)
        await _delete_chunks(db, claim.target_id)
        await db.execute(
            update(DocumentVersion)
            .where(DocumentVersion.id == claim.target_id)
            .values(status="failed", stage=None, error_code=code, error_detail=detail)
        )
