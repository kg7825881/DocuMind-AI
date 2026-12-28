"""Collections and documents. Reading always goes through the access rule."""

from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from documind.core.errors import ConflictError, InvalidInputError, NotFoundError
from documind.db.models import AccessMode, Collection, Document, Visibility
from documind.modules import audit
from documind.modules.access import (
    Reader,
    bump_knowledge_epoch,
    readable_collections,
    readable_documents,
)
from documind.modules.audit import Actor


async def get_collection(db: AsyncSession, reader: Reader, collection_id: UUID) -> Collection:
    collection = await db.scalar(readable_collections(reader).where(Collection.id == collection_id))
    if collection is None:
        raise NotFoundError
    return collection


async def create_collection(
    db: AsyncSession, actor: Actor, *, name: str, description: str, visibility: Visibility
) -> Collection:
    collection = Collection(
        tenant_id=actor.tenant_id, name=name, description=description, visibility=visibility
    )
    db.add(collection)
    await _flush_name(db)
    await db.refresh(collection)
    audit.record(
        db, actor, "collection.created", ("collection", collection.id), visibility=visibility
    )
    return collection


async def update_collection(
    db: AsyncSession,
    actor: Actor,
    collection: Collection,
    *,
    name: str | None = None,
    description: str | None = None,
    visibility: Visibility | None = None,
) -> None:
    details: dict[str, object] = {}
    if name is not None:
        collection.name = name
    if description is not None:
        collection.description = description
    if visibility is not None and visibility != collection.visibility:
        await bump_knowledge_epoch(db, actor.tenant_id)
        collection.visibility = details["visibility"] = visibility
    await _flush_name(db)
    audit.record(db, actor, "collection.updated", ("collection", collection.id), **details)


async def _flush_name(db: AsyncSession) -> None:
    try:
        await db.flush()
    except IntegrityError as error:
        raise ConflictError(
            "Another collection already has this name", code="name_taken"
        ) from error


async def delete_collection(db: AsyncSession, actor: Actor, collection: Collection) -> None:
    await db.delete(collection)
    try:
        await db.flush()
    except IntegrityError as error:
        raise ConflictError(
            "This collection still contains documents, possibly deleted ones"
            " that can still be restored",
            code="collection_not_empty",
        ) from error
    audit.record(db, actor, "collection.deleted", ("collection", collection.id))


async def get_document(db: AsyncSession, reader: Reader, document_id: UUID) -> Document:
    document = await db.scalar(readable_documents(reader).where(Document.id == document_id))
    if document is None:
        raise NotFoundError
    return document


async def update_document(
    db: AsyncSession,
    actor: Actor,
    document: Document,
    *,
    title: str | None = None,
    collection_id: UUID | None = None,
    access_mode: AccessMode | None = None,
) -> None:
    await bump_knowledge_epoch(db, actor.tenant_id)
    details: dict[str, object] = {}
    if title is not None:
        document.title = title
    if access_mode is not None and access_mode != document.access_mode:
        document.access_mode = details["access_mode"] = access_mode
    if collection_id is not None and collection_id != document.collection_id:
        document.collection_id = collection_id
        details["collection_id"] = str(collection_id)
    try:
        await db.flush()
    except IntegrityError as error:
        raise InvalidInputError(
            "That collection does not exist", code="unknown_collection"
        ) from error
    audit.record(db, actor, "document.updated", ("document", document.id), **details)
