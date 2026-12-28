"""The rule for who can read which document, through the real API."""

import random
from uuid import UUID

import pytest
from httpx import AsyncClient
from sqlalchemy.exc import IntegrityError

from tests.integration.world import Person, World


async def readable(client: AsyncClient, person: Person, kind: str = "documents") -> set[UUID]:
    found: set[UUID] = set()
    cursor = None
    while True:
        query = {"limit": "7"} | ({"cursor": cursor} if cursor else {})
        page = (await client.get(f"/{kind}", params=query, headers=person.headers)).json()
        ids = {UUID(item["id"]) for item in page["items"]}
        assert not ids & found, "an item was repeated on two pages"
        found |= ids
        cursor = page["next_cursor"]
        if cursor is None:
            return found


@pytest.mark.parametrize("seed", range(5))
async def test_matches_a_simple_reference_implementation(
    client: AsyncClient, world: World, seed: int
) -> None:
    """Random organizations, compared with the rule written as plain Python."""
    pick = random.Random(seed)  # noqa: S311
    everyone: list[tuple[Person, str]] = []
    documents: dict[UUID, tuple[UUID, UUID, str, bool]] = {}
    collections: dict[UUID, tuple[UUID, str]] = {}
    collection_grants: set[tuple[UUID, UUID]] = set()
    document_grants: set[tuple[UUID, UUID]] = set()

    for _ in range(2):
        tenant = await world.tenant()
        people = [await world.person(tenant, role) for role in ("admin", "user", "user", "user")]
        everyone += zip(people, ("admin", "user", "user", "user"), strict=True)
        for _ in range(4):
            visibility = pick.choice(["organization", "restricted"])
            collection = await world.collection(tenant, visibility)
            collections[collection] = (tenant, visibility)
            for person in pick.sample(people, pick.randint(0, 2)):
                await world.grant("collection", collection, person)
                collection_grants.add((collection, person.id))
            for _ in range(4):
                mode = pick.choice(["inherit", "restricted"])
                deleted = pick.random() < 0.2
                document = await world.document(tenant, collection, mode, deleted=deleted)
                documents[document] = (tenant, collection, mode, deleted)
                for person in pick.sample(people, pick.randint(0, 2)):
                    await world.grant("document", document, person)
                    document_grants.add((document, person.id))

    for person, role in everyone:

        def sees_collection(collection: UUID, person: Person = person, role: str = role) -> bool:
            tenant, visibility = collections[collection]
            return tenant == person.tenant_id and (
                role == "admin"
                or visibility == "organization"
                or (collection, person.id) in collection_grants
            )

        expected = set()
        for document, (tenant, collection, mode, deleted) in documents.items():
            if deleted or tenant != person.tenant_id:
                continue
            if (
                role == "admin"
                or (document, person.id) in document_grants
                or (mode == "inherit" and sees_collection(collection))
            ):
                expected.add(document)

        assert await readable(client, person) == expected
        assert await readable(client, person, "collections") == {
            c for c in collections if sees_collection(c)
        }
        for document in documents:
            response = await client.get(f"/documents/{document}", headers=person.headers)
            assert response.status_code == (200 if document in expected else 404)


async def test_only_admins_see_documents_that_are_not_ready(
    client: AsyncClient, world: World
) -> None:
    tenant = await world.tenant()
    admin, user = await world.person(tenant, "admin"), await world.person(tenant)
    collection = await world.collection(tenant, "organization")
    document = await world.document(tenant, collection, processed=False)
    await world.version(tenant, document, 1, "queued")
    assert await readable(client, admin) == {document}
    assert await readable(client, user) == set()
    for query in ("status=failed", "deleted=true"):
        response = await client.get(f"/documents?{query}", headers=user.headers)
        assert response.status_code == 403


async def test_hidden_and_missing_documents_look_the_same(
    client: AsyncClient, world: World
) -> None:
    tenant = await world.tenant()
    user = await world.person(tenant)
    hidden = await world.document(tenant, await world.collection(tenant))
    missing = UUID(int=0)
    answers = []
    for document in (hidden, missing):
        response = await client.get(f"/documents/{document}", headers=user.headers)
        body = response.json()
        del body["request_id"]
        answers.append((response.status_code, body))
    assert answers[0] == answers[1]


async def test_changes_apply_to_the_next_request(client: AsyncClient, world: World) -> None:
    tenant = await world.tenant()
    admin, user = await world.person(tenant, "admin"), await world.person(tenant)
    collection = await world.collection(tenant)
    document = await world.document(tenant, collection)

    async def change(method: str, path: str, body: dict[str, object]) -> bool:
        """Apply a change, then report whether the user can now read the document."""
        before = await world.epoch(tenant)
        response = await client.request(method, path, json=body, headers=admin.headers)
        assert response.status_code == 200
        assert await world.epoch(tenant) > before, "cached search results would stay valid"
        return document in await readable(client, user)

    ids = {"user_ids": [str(user.id)]}
    nobody: dict[str, object] = {"user_ids": []}
    assert not await readable(client, user)
    assert await change("PUT", f"/collections/{collection}/grants", {**ids})
    assert not await change("PATCH", f"/documents/{document}", {"access_mode": "restricted"})
    assert await change("PUT", f"/documents/{document}/grants", {**ids})
    assert not await change("PUT", f"/documents/{document}/grants", nobody)
    assert await change("PATCH", f"/documents/{document}", {"access_mode": "inherit"})
    assert not await change("PUT", f"/collections/{collection}/grants", nobody)
    assert await change("PATCH", f"/collections/{collection}", {"visibility": "organization"})
    closed = str(await world.collection(tenant))
    assert not await change("PATCH", f"/documents/{document}", {"collection_id": closed})
    assert await change("PATCH", f"/users/{user.id}", {"role": "admin"})
    assert not await change("PATCH", f"/users/{user.id}", {"role": "user"})


async def test_grants_and_moves_cannot_cross_organizations(
    client: AsyncClient, world: World
) -> None:
    tenant, other = await world.tenant(), await world.tenant()
    admin, stranger = await world.person(tenant, "admin"), await world.person(other)
    collection = await world.collection(tenant)
    document = await world.document(tenant, collection)

    for path in (f"/collections/{collection}/grants", f"/documents/{document}/grants"):
        response = await client.put(
            path, json={"user_ids": [str(stranger.id)]}, headers=admin.headers
        )
        assert (response.status_code, response.json()["code"]) == (422, "unknown_user")

    foreign = str(await world.collection(other, "organization"))
    response = await client.patch(
        f"/documents/{document}", json={"collection_id": foreign}, headers=admin.headers
    )
    assert (response.status_code, response.json()["code"]) == (422, "unknown_collection")

    # Even the database owner, who bypasses every policy, cannot store such a grant.
    with pytest.raises(IntegrityError):
        await world.grant("document", document, stranger)


async def test_collection_lifecycle(client: AsyncClient, world: World) -> None:
    tenant = await world.tenant()
    admin = await world.person(tenant, "admin")
    created = await client.post("/collections", json={"name": " HR "}, headers=admin.headers)
    assert created.status_code == 201
    assert created.json()["name"] == "HR"
    assert created.json()["visibility"] == "restricted"

    duplicate = await client.post("/collections", json={"name": "hr"}, headers=admin.headers)
    assert (duplicate.status_code, duplicate.json()["code"]) == (409, "name_taken")
    typo = await client.post(
        "/collections", json={"name": "Legal", "visibilty": "restricted"}, headers=admin.headers
    )
    assert typo.status_code == 422

    path = f"/collections/{created.json()['id']}"
    assert (await client.delete(path, headers=admin.headers)).status_code == 204
    assert (await client.delete(path, headers=admin.headers)).status_code == 404
    assert await world.actions(tenant) == ["collection.created", "collection.deleted"]
