"""Removes what is no longer needed. Every step can safely run again."""

import itertools
from datetime import UTC, datetime, timedelta
from uuid import UUID

import structlog
from sqlalchemy import delete, exists, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from documind.db.database import Database
from documind.db.models import (
    AuditEvent,
    Chunk,
    Document,
    DocumentVersion,
    Invite,
    Job,
    Message,
    MessageCitation,
    MessageEvidence,
    Session,
)
from documind.modules import jobs
from documind.modules.jobs import Claim
from documind.providers.storage import BlobStorage

logger = structlog.get_logger(__name__)

# Long enough that an upload still in progress is never mistaken for a leftover.
_ORPHAN_AGE = timedelta(hours=24)


async def purge(
    database: Database, storage: BlobStorage, claim: Claim, *, kept_versions: int
) -> None:
    """Delete chunks nobody can reach, and files of versions replaced long ago."""
    replaced = select(DocumentVersion.id).where(
        DocumentVersion.document_id == claim.target_id,
        DocumentVersion.status.in_(("superseded", "failed")),
    )
    async with jobs.holding(database, claim) as db:
        await db.execute(delete(Chunk).where(Chunk.version_id.in_(replaced)))
        is_deleted = await db.scalar(
            select(Document.deleted_at.is_not(None)).where(Document.id == claim.target_id)
        )
        # A deleted document may be restored, so its files stay until it is erased.
        old_files = (
            []
            if is_deleted
            else (
                await db.execute(
                    select(
                        DocumentVersion.id,
                        DocumentVersion.storage_key,
                        DocumentVersion.extracted_key,
                    )
                    .where(
                        DocumentVersion.document_id == claim.target_id,
                        DocumentVersion.status.in_(("superseded", "failed")),
                    )
                    .order_by(DocumentVersion.version_no.desc())
                    .offset(kept_versions)
                )
            ).all()
        )
    for version_id, key, extracted_key in old_files:
        if key is None:
            continue
        # The reference goes first. If this stops halfway, the daily sweep finds the file.
        async with jobs.holding(database, claim) as db:
            removed = await db.scalar(
                update(DocumentVersion)
                .where(
                    DocumentVersion.id == version_id,
                    # Not if an admin has asked to retry it meanwhile.
                    DocumentVersion.status.in_(("superseded", "failed")),
                )
                .values(storage_key=None, extracted_key=None)
                .returning(DocumentVersion.id)
            )
        if removed is not None:
            await storage.delete(key)
            if extracted_key is not None:
                await storage.delete(extracted_key)
    async with database.tenant_session(claim.tenant_id) as db:
        await jobs.finish(db, claim)


async def erase(database: Database, storage: BlobStorage, claim: Claim) -> None:
    """Remove a deleted document completely. After this it cannot be restored."""
    async with database.tenant_session(claim.tenant_id) as db:
        # Locked until the rows are gone, so a restore cannot slip in between.
        document = await db.scalar(
            select(Document).where(Document.id == claim.target_id).with_for_update()
        )
        await jobs.finish(db, claim)
        if document is None or document.deleted_at is None:
            return
        files = await db.execute(
            select(DocumentVersion.storage_key, DocumentVersion.extracted_key).where(
                DocumentVersion.document_id == document.id
            )
        )
        for key in itertools.chain.from_iterable(files.all()):
            if key is not None:
                await storage.delete(key)
        await _erase_answers(db, document.id)
        # Versions and chunks go with it.
        await db.execute(delete(Document).where(Document.id == document.id))


async def _erase_answers(db: AsyncSession, document_id: UUID) -> None:
    """Remove the text of answers that quote this document, and everything they quote.

    An answer without citations may have used any of its evidence, so it goes too.
    """
    # Names a column, because this process may not read the quotes themselves.
    has_citations = exists(
        select(MessageCitation.message_id).where(
            MessageCitation.message_id == MessageEvidence.message_id
        )
    )
    affected = select(MessageEvidence.message_id).where(
        MessageEvidence.document_id == document_id,
        or_(MessageEvidence.was_cited, ~has_citations),
    )
    erased = await db.scalars(
        update(Message)
        .where(Message.id.in_(affected))
        .values(content="", erased_at=func.now())
        .returning(Message.id)
        .execution_options(synchronize_session=False)
    )
    await db.execute(delete(MessageCitation).where(MessageCitation.message_id.in_(erased.all())))


async def delete_expired_rows(database: Database) -> None:
    """Row-level security limits each of these to rows already past their time."""
    async with database.session_without_tenant() as db:
        await db.execute(delete(Session).where(Session.expires_at < func.now()))
        await db.execute(delete(Invite).where(Invite.expires_at < func.now() - timedelta(days=30)))
        await db.execute(
            delete(AuditEvent).where(AuditEvent.created_at < func.now() - timedelta(days=366))
        )
        await db.execute(delete(Job).where(Job.finished_at < func.now() - timedelta(days=30)))


async def delete_orphaned_files(database: Database, storage: BlobStorage) -> int:
    """Remove files that no version refers to, such as after a failed upload."""
    removed = 0
    async for keys in storage.keys_before(datetime.now(UTC) - _ORPHAN_AGE):
        by_tenant: dict[UUID, set[str]] = {}
        for key in keys:
            try:
                tenant_id = UUID(key.partition("/")[0])
            except ValueError:
                continue  # not ours, so leave it alone
            by_tenant.setdefault(tenant_id, set()).add(key)
        for tenant_id, stored in by_tenant.items():
            async with database.tenant_session(tenant_id) as db:
                orphans = set(stored)
                for column in (DocumentVersion.storage_key, DocumentVersion.extracted_key):
                    known = await db.scalars(select(column).where(column.in_(stored)))
                    orphans -= set(known)
            for key in orphans:
                await storage.delete(key)
                removed += 1
    return removed
