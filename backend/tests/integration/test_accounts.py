"""Inviting, changing and removing people."""

import asyncio
from uuid import UUID

import pytest
from httpx import AsyncClient, Response

from documind.core.errors import AppError
from documind.core.settings import MigrationSettings
from documind.modules import organizations
from tests.integration.postgres import DatabaseUrls
from tests.integration.world import PASSWORD, Person, World

NEW_PASSWORD = "marble otter climbing lanterns"


@pytest.fixture
async def admin(world: World) -> Person:
    return await world.person(await world.tenant(), "admin")


async def login_status(client: AsyncClient, email: str, password: str) -> int:
    body = {"email": email, "password": password}
    return (await client.post("/auth/login", json=body)).status_code


async def invite(client: AsyncClient, admin: Person, email: str, role: str = "user") -> Response:
    return await client.post(
        "/users/invites", json={"email": email, "role": role}, headers=admin.headers
    )


async def accept(
    client: AsyncClient, token: str, password: str = NEW_PASSWORD, name: str | None = "Ada"
) -> Response:
    body = {"token": token, "password": password, "display_name": name}
    return await client.post("/auth/invites/accept", json=body)


def outcome(response: Response) -> tuple[int, str | None]:
    return response.status_code, response.json()["code"] if response.content else None


async def test_invite_then_join_then_login(
    client: AsyncClient, world: World, admin: Person
) -> None:
    created = (await invite(client, admin, "ada.join@example.com")).json()
    listed = (await client.get("/users/invites", headers=admin.headers)).json()["items"]
    assert [i["id"] for i in listed] == [created["id"]]
    assert created["token"] not in str(listed), "the token must be shown only once"

    assert outcome(await accept(client, created["token"])) == (204, None)
    assert await login_status(client, "ada.join@example.com", NEW_PASSWORD) == 200
    assert outcome(await accept(client, created["token"])) == (400, "invalid_link")

    people = (await client.get("/users?q=ada.join", headers=admin.headers)).json()["items"]
    assert [(p["display_name"], p["role"]) for p in people] == [("Ada", "user")]
    assert outcome(await invite(client, admin, "ADA.join@example.com")) == (409, "already_member")
    assert "invite.join_accepted" in await world.actions(admin.tenant_id)


async def test_an_invite_clicked_twice_at_once_works_once(
    client: AsyncClient, admin: Person
) -> None:
    token = (await invite(client, admin, "twice@example.com")).json()["token"]
    responses = await asyncio.gather(*(accept(client, token) for _ in range(4)))
    assert sorted(r.status_code for r in responses) == [204, 400, 400, 400]


async def test_replaced_cancelled_and_expired_invites_do_not_work(
    client: AsyncClient, world: World, admin: Person
) -> None:
    first = (await invite(client, admin, "late@example.com")).json()
    second = (await invite(client, admin, "late@example.com")).json()
    assert outcome(await accept(client, first["token"])) == (400, "invalid_link")

    path = f"/users/invites/{second['id']}"
    assert (await client.delete(path, headers=admin.headers)).status_code == 204
    assert outcome(await accept(client, second["token"])) == (400, "invalid_link")

    third = (await invite(client, admin, "late@example.com")).json()
    await world.sql("UPDATE invites SET expires_at = now() WHERE id = :id", id=UUID(third["id"]))
    assert outcome(await accept(client, third["token"])) == (400, "invalid_link")
    assert outcome(await accept(client, "garbage")) == (400, "invalid_link")


async def test_an_invite_cannot_take_over_an_account_elsewhere(
    client: AsyncClient, world: World, admin: Person
) -> None:
    """Another organization's admin must not be able to set someone's password."""
    victim = await world.person(await world.tenant())
    token = (await invite(client, admin, victim.email, "admin")).json()["token"]
    assert outcome(await accept(client, token)) == (409, "email_in_use")
    assert await login_status(client, victim.email, NEW_PASSWORD) == 401
    assert await login_status(client, victim.email, PASSWORD) == 200


@pytest.mark.parametrize(
    "password",
    ["short", "qwertyuiop12", "aaaaaaaaaaaaaaaa", "ada.weak@example.com", "password1234"],
)
async def test_weak_passwords_are_refused_and_the_link_survives(
    client: AsyncClient, admin: Person, password: str
) -> None:
    created = (await invite(client, admin, "ada.weak@example.com")).json()
    assert outcome(await accept(client, created["token"], password)) == (422, "weak_password")
    still_open = await client.get("/users/invites", headers=admin.headers)
    assert [i["id"] for i in still_open.json()["items"]] == [created["id"]]


async def test_password_reset_replaces_the_password_and_ends_sessions(
    client: AsyncClient, world: World, admin: Person
) -> None:
    user = await world.person(admin.tenant_id)
    created = await client.post(f"/users/{user.id}/password-reset", headers=admin.headers)
    token = created.json()["token"]
    assert (await client.get("/me", headers=user.headers)).status_code == 200

    assert outcome(await accept(client, token, name=None)) == (204, None)
    assert (await client.get("/me", headers=user.headers)).status_code == 401
    assert await login_status(client, user.email, PASSWORD) == 401
    assert await login_status(client, user.email, NEW_PASSWORD) == 200
    assert outcome(await accept(client, token, name=None)) == (400, "invalid_link")


async def test_changing_a_password_ends_other_sessions(
    client: AsyncClient, world: World, admin: Person
) -> None:
    user = await world.person(admin.tenant_id)
    response = await client.post("/auth/login", json={"email": user.email, "password": PASSWORD})
    this_session = {"Authorization": f"Bearer {response.json()['access_token']}"}

    async def change(current: str, new: str) -> tuple[int, str | None]:
        body = {"current_password": current, "new_password": new}
        return outcome(await client.post("/me/password", json=body, headers=this_session))

    assert await change("not my password", NEW_PASSWORD) == (422, "wrong_password")
    assert await change(PASSWORD, "password1234") == (422, "weak_password")
    assert await change(PASSWORD, NEW_PASSWORD) == (204, None)
    assert (await client.get("/me", headers=this_session)).status_code == 200
    assert (await client.get("/me", headers=user.headers)).status_code == 401
    assert await login_status(client, user.email, NEW_PASSWORD) == 200


async def test_deactivating_blocks_the_next_request(
    client: AsyncClient, world: World, admin: Person
) -> None:
    user = await world.person(admin.tenant_id)
    reset = await client.post(f"/users/{user.id}/password-reset", headers=admin.headers)
    path = f"/users/{user.id}"
    assert (await client.get("/me", headers=user.headers)).status_code == 200

    off = await client.patch(path, json={"is_active": False}, headers=admin.headers)
    assert off.json()["is_active"] is False
    assert (await client.get("/me", headers=user.headers)).status_code == 401
    assert await login_status(client, user.email, PASSWORD) == 401
    assert outcome(await accept(client, reset.json()["token"])) == (400, "invalid_link")

    await client.patch(path, json={"is_active": True}, headers=admin.headers)
    # Old sessions stay ended; the person signs in again.
    assert (await client.get("/me", headers=user.headers)).status_code == 401
    assert await login_status(client, user.email, PASSWORD) == 200


async def test_losing_the_admin_role_applies_to_the_next_request(
    client: AsyncClient, world: World, admin: Person
) -> None:
    second = await world.person(admin.tenant_id, "admin")
    assert (await client.get("/users", headers=second.headers)).status_code == 200
    await client.patch(f"/users/{second.id}", json={"role": "user"}, headers=admin.headers)
    assert (await client.get("/users", headers=second.headers)).status_code == 403


@pytest.mark.parametrize("change", [{"role": "user"}, {"is_active": False}])
async def test_the_last_admin_stays(
    client: AsyncClient, world: World, admin: Person, change: dict[str, object]
) -> None:
    await world.person(admin.tenant_id)
    path = f"/users/{admin.id}"
    response = await client.patch(path, json=change, headers=admin.headers)
    assert outcome(response) == (409, "last_admin")
    assert (await client.get("/users", headers=admin.headers)).status_code == 200


async def test_two_admins_cannot_remove_each_other_at_once(
    client: AsyncClient, world: World
) -> None:
    for _ in range(5):
        tenant = await world.tenant()
        a, b = await world.person(tenant, "admin"), await world.person(tenant, "admin")
        await asyncio.gather(
            client.patch(f"/users/{b.id}", json={"role": "user"}, headers=a.headers),
            client.patch(f"/users/{a.id}", json={"role": "user"}, headers=b.headers),
        )
        remaining = await world.sql(
            "SELECT count(*) FROM memberships WHERE tenant_id = :t AND role = 'admin'", t=tenant
        )
        assert remaining == 1


async def test_search_treats_wildcards_as_text(
    client: AsyncClient, world: World, admin: Person
) -> None:
    await world.person(admin.tenant_id)
    for q, count in (("%", 0), ("_", 0), ("sam doe", 2), ("@example", 2)):
        page = await client.get("/users", params={"q": q}, headers=admin.headers)
        assert len(page.json()["items"]) == count


async def test_operator_creates_an_organization_and_recovers_an_admin(
    client: AsyncClient, database_urls: DatabaseUrls, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DOCUMIND_MIGRATION_DATABASE_URL", database_urls.owner)
    email = "founder@example.com"
    async with organizations.owner_session(MigrationSettings()) as db:  # type: ignore[call-arg]
        joining = await organizations.create_organization(db, "Globex Corp.", email)
    assert outcome(await accept(client, joining.value)) == (204, None)

    async with organizations.owner_session(MigrationSettings()) as db:  # type: ignore[call-arg]
        reset = await organizations.create_reset_link(db, email)
    assert outcome(await accept(client, reset.value, PASSWORD)) == (204, None)
    login = await client.post("/auth/login", json={"email": email, "password": PASSWORD})
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    assert (await client.get("/me", headers=headers)).json()["role"] == "admin"
    events = (await client.get("/admin/audit", headers=headers)).json()["items"]
    assert "invite.reset_accepted" in [e["action"] for e in events]

    with pytest.raises(AppError, match="already taken"):
        async with organizations.owner_session(MigrationSettings()) as db:  # type: ignore[call-arg]
            await organizations.create_organization(db, "globex corp", "x@example.com")
