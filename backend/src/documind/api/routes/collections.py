from uuid import UUID

from fastapi import APIRouter

from documind.api.dependencies import Admin, Member
from documind.api.pagination import Page, Paging, fetch_page
from documind.api.schemas import CollectionCreate, CollectionUpdate, CollectionView, Grants
from documind.db.models import Collection
from documind.modules import access, catalog

router = APIRouter(prefix="/collections", tags=["collections"])


@router.get("")
async def list_collections(caller: Member, paging: Paging) -> Page[CollectionView]:
    """Collections the caller can read."""
    statement = access.readable_collections(caller.reader)
    return await fetch_page(caller.db, statement, Collection.id, paging, CollectionView)


@router.post("", status_code=201)
async def create_collection(body: CollectionCreate, caller: Admin) -> CollectionView:
    collection = await catalog.create_collection(
        caller.db,
        caller.actor,
        name=body.name,
        description=body.description,
        visibility=body.visibility,
    )
    return CollectionView.model_validate(collection, from_attributes=True)


@router.patch("/{collection_id}")
async def update_collection(
    collection_id: UUID, body: CollectionUpdate, caller: Admin
) -> CollectionView:
    collection = await catalog.get_collection(caller.db, caller.reader, collection_id)
    await catalog.update_collection(
        caller.db,
        caller.actor,
        collection,
        name=body.name,
        description=body.description,
        visibility=body.visibility,
    )
    return CollectionView.model_validate(collection, from_attributes=True)


@router.delete("/{collection_id}", status_code=204)
async def delete_collection(collection_id: UUID, caller: Admin) -> None:
    """Delete an empty collection."""
    collection = await catalog.get_collection(caller.db, caller.reader, collection_id)
    await catalog.delete_collection(caller.db, caller.actor, collection)


@router.get("/{collection_id}/grants")
async def read_collection_grants(collection_id: UUID, caller: Admin) -> Grants:
    await catalog.get_collection(caller.db, caller.reader, collection_id)
    return Grants(
        user_ids=sorted(await access.granted_user_ids(caller.db, "collection", collection_id))
    )


@router.put("/{collection_id}/grants")
async def replace_collection_grants(collection_id: UUID, body: Grants, caller: Admin) -> Grants:
    """Replace the full list of people who can read a restricted collection."""
    await catalog.get_collection(caller.db, caller.reader, collection_id)
    await access.replace_grants(caller.db, caller.actor, "collection", collection_id, body.user_ids)
    return Grants(
        user_ids=sorted(await access.granted_user_ids(caller.db, "collection", collection_id))
    )
