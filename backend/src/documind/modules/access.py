"""Who can read what. The rule exists once, here, and every feature uses it."""

from collections.abc import Collection as AbstractCollection
from dataclasses import dataclass, replace
from typing import Literal
from uuid import UUID

from sqlalchemy import ColumnElement, Select, and_, delete, exists, or_, select, true, update
from sqlalchemy.ext.asyncio import AsyncSession

from documind.core.errors import InvalidInputError
from documind.db.models import (
    Collection,
    CollectionGrant,
    Document,
    DocumentGrant,
    Membership,
    Tenant,
)
from documind.modules import audit
from documind.modules.audit import Actor


@dataclass(frozen=True)
class Reader:
    user_id: UUID
    tenant_id: UUID
    is_admin: bool


async def current_reader(db: AsyncSession, reader: Reader) -> Reader | None:
    """The same person with the role they have now, or None if they may no longer sign in."""
    role = await db.scalar(
        select(Membership.role).where(
            Membership.tenant_id == reader.tenant_id,
            Membership.user_id == reader.user_id,
            Membership.is_active,
        )
    )
    return None if role is None else replace(reader, is_admin=role == "admin")


def _open_to(reader: Reader) -> ColumnElement[bool]:
    """The collection is organization-wide or granted. Expects ``Collection`` in the query."""
    return or_(
        Collection.visibility == "organization",
        exists().where(
            CollectionGrant.collection_id == Collection.id,
            CollectionGrant.user_id == reader.user_id,
        ),
    )


def readable_collections(reader: Reader) -> Select[Collection]:
    return select(Collection).where(
        Collection.tenant_id == reader.tenant_id, true() if reader.is_admin else _open_to(reader)
    )


def readable_documents(reader: Reader) -> Select[Document]:
    """The one definition of which documents a person can read.

    Not deleted, in the reader's organization, and any of: the reader is an admin;
    the document is granted to them; the document inherits access and its collection
    is open to them. There are no deny rules, so the order never matters. Only admins
    see documents that have no processed version yet.

    Callers may narrow the result further, but must never build their own version.
    """
    allowed = or_(
        exists().where(
            DocumentGrant.document_id == Document.id, DocumentGrant.user_id == reader.user_id
        ),
        and_(Document.access_mode == "inherit", _open_to(reader)),
    )
    return (
        select(Document)
        .join(Collection, Collection.id == Document.collection_id)
        .where(
            Document.tenant_id == reader.tenant_id,
            Document.deleted_at.is_(None),
            true() if reader.is_admin else and_(Document.active_version_id.is_not(None), allowed),
        )
    )


def deleted_documents(tenant_id: UUID) -> Select[Document]:
    """Deleted but not yet erased. For admins choosing what to restore, and nothing else."""
    return select(Document).where(Document.tenant_id == tenant_id, Document.deleted_at.is_not(None))


async def bump_knowledge_epoch(db: AsyncSession, tenant_id: UUID) -> None:
    """Invalidate cached search results, in the same transaction as the change.

    It also locks the organization's row until commit, so access changes within
    one organization happen one at a time. Call it before reading what will change.
    """
    await db.execute(
        update(Tenant)
        .where(Tenant.id == tenant_id)
        .values(knowledge_epoch=Tenant.knowledge_epoch + 1)
    )


GrantTarget = Literal["collection", "document"]


async def granted_user_ids(db: AsyncSession, kind: GrantTarget, target_id: UUID) -> set[UUID]:
    if kind == "collection":
        statement = select(CollectionGrant.user_id).where(
            CollectionGrant.collection_id == target_id
        )
    else:
        statement = select(DocumentGrant.user_id).where(DocumentGrant.document_id == target_id)
    return set(await db.scalars(statement))


async def replace_grants(
    db: AsyncSession,
    actor: Actor,
    kind: GrantTarget,
    target_id: UUID,
    user_ids: AbstractCollection[UUID],
) -> None:
    """Make ``user_ids`` the complete list. The caller has checked the target exists."""
    await bump_knowledge_epoch(db, actor.tenant_id)
    wanted = set(user_ids)
    known = set(
        await db.scalars(
            select(Membership.user_id).where(
                Membership.tenant_id == actor.tenant_id, Membership.user_id.in_(wanted)
            )
        )
    )
    if known != wanted:
        raise InvalidInputError("Some of these people are not members", code="unknown_user")

    current = await granted_user_ids(db, kind, target_id)
    added, removed = wanted - current, current - wanted
    if kind == "collection":
        await db.execute(
            delete(CollectionGrant).where(
                CollectionGrant.collection_id == target_id, CollectionGrant.user_id.in_(removed)
            )
        )
        db.add_all(
            CollectionGrant(
                tenant_id=actor.tenant_id,
                collection_id=target_id,
                user_id=user_id,
                granted_by=actor.user_id,
            )
            for user_id in added
        )
    else:
        await db.execute(
            delete(DocumentGrant).where(
                DocumentGrant.document_id == target_id, DocumentGrant.user_id.in_(removed)
            )
        )
        db.add_all(
            DocumentGrant(
                tenant_id=actor.tenant_id,
                document_id=target_id,
                user_id=user_id,
                granted_by=actor.user_id,
            )
            for user_id in added
        )
    if added or removed:
        audit.record(
            db,
            actor,
            f"{kind}.grants_changed",
            (kind, target_id),
            added=sorted(map(str, added)),
            removed=sorted(map(str, removed)),
        )
    await db.flush()
