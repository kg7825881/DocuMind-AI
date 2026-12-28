"""Reading documents and controlling access to them. Uploads arrive in Phase 4."""

from uuid import UUID

from fastapi import APIRouter

from documind.api.dependencies import Admin, Member
from documind.api.pagination import Page, Paging, fetch_page
from documind.api.schemas import DocumentUpdate, DocumentView, Grants
from documind.db.models import Document
from documind.modules import access, catalog

router = APIRouter(prefix="/documents", tags=["documents"])


@router.get("")
async def list_documents(
    caller: Member, paging: Paging, collection_id: UUID | None = None
) -> Page[DocumentView]:
    """Documents the caller can read, newest first."""
    statement = access.readable_documents(caller.reader)
    if collection_id is not None:
        statement = statement.where(Document.collection_id == collection_id)
    return await fetch_page(
        caller.db, statement, Document.id, paging, DocumentView, newest_first=True
    )


@router.get("/{document_id}")
async def read_document(document_id: UUID, caller: Member) -> DocumentView:
    document = await catalog.get_document(caller.db, caller.reader, document_id)
    return DocumentView.model_validate(document, from_attributes=True)


@router.patch("/{document_id}")
async def update_document(document_id: UUID, body: DocumentUpdate, caller: Admin) -> DocumentView:
    """Rename, move to another collection, or change how access is decided."""
    document = await catalog.get_document(caller.db, caller.reader, document_id)
    await catalog.update_document(
        caller.db,
        caller.actor,
        document,
        title=body.title,
        collection_id=body.collection_id,
        access_mode=body.access_mode,
    )
    return DocumentView.model_validate(document, from_attributes=True)


@router.get("/{document_id}/grants")
async def read_document_grants(document_id: UUID, caller: Admin) -> Grants:
    await catalog.get_document(caller.db, caller.reader, document_id)
    return Grants(
        user_ids=sorted(await access.granted_user_ids(caller.db, "document", document_id))
    )


@router.put("/{document_id}/grants")
async def replace_document_grants(document_id: UUID, body: Grants, caller: Admin) -> Grants:
    """Replace the full list of people given this document directly."""
    await catalog.get_document(caller.db, caller.reader, document_id)
    await access.replace_grants(caller.db, caller.actor, "document", document_id, body.user_ids)
    return Grants(
        user_ids=sorted(await access.granted_user_ids(caller.db, "document", document_id))
    )
