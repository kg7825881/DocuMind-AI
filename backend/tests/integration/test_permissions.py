"""Every endpoint against every kind of caller."""

from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from tests.integration.world import Person, World

# Reachable without an access token. Adding to this list is a security decision.
PUBLIC = {
    ("GET", "/health/live"),
    ("GET", "/health/ready"),
    ("POST", "/api/v1/auth/login"),
    ("POST", "/api/v1/auth/refresh"),
    ("POST", "/api/v1/auth/logout"),
    ("POST", "/api/v1/auth/invites/accept"),
}


@dataclass(frozen=True)
class Rule:
    method: str
    path: str
    admin: int
    user: int
    body: Any = None
    # What an admin of another organization gets. Only for paths containing an ID.
    outsider: int | None = None


# The document and collection are readable by the ordinary user, so a 403 shows that
# the role was refused rather than the resource being hidden.
RULES = [
    Rule("GET", "/me", 200, 200),
    Rule("POST", "/me/password", 422, 422, {}),
    Rule("POST", "/auth/logout-all", 204, 204),
    Rule("GET", "/users", 200, 403),
    Rule("GET", "/users/invites", 200, 403),
    Rule("POST", "/users/invites", 201, 403, {"email": "new@example.com"}),
    Rule("DELETE", "/users/invites/{invite_id}", 204, 403, outsider=404),
    Rule("PATCH", "/users/{user_id}", 200, 403, {"role": "admin"}, outsider=404),
    Rule("POST", "/users/{user_id}/password-reset", 201, 403, outsider=404),
    Rule("GET", "/collections", 200, 200),
    Rule("POST", "/collections", 201, 403, {"name": "New"}),
    Rule("PATCH", "/collections/{collection_id}", 200, 403, {"name": "New"}, outsider=404),
    Rule("DELETE", "/collections/{collection_id}", 409, 403, outsider=404),
    Rule("GET", "/collections/{collection_id}/grants", 200, 403, outsider=404),
    Rule("PUT", "/collections/{collection_id}/grants", 200, 403, {"user_ids": []}, outsider=404),
    Rule("GET", "/documents", 200, 200),
    Rule("GET", "/documents/{document_id}", 200, 200, outsider=404),
    Rule("PATCH", "/documents/{document_id}", 200, 403, {"title": "New"}, outsider=404),
    Rule("GET", "/documents/{document_id}/grants", 200, 403, outsider=404),
    Rule("PUT", "/documents/{document_id}/grants", 200, 403, {"user_ids": []}, outsider=404),
    Rule("GET", "/admin/audit", 200, 403),
]


@pytest.fixture
async def people(world: World) -> dict[str, Person]:
    tenant, other_tenant = await world.tenant(), await world.tenant()
    return {
        "admin": await world.person(tenant, "admin"),
        "user": await world.person(tenant),
        "outsider": await world.person(other_tenant, "admin"),
    }


@pytest.fixture
async def ids(world: World, people: dict[str, Person]) -> dict[str, UUID]:
    tenant = people["admin"].tenant_id
    collection = await world.collection(tenant, "organization")
    return {
        "user_id": (await world.person(tenant)).id,
        "collection_id": collection,
        "document_id": await world.document(tenant, collection),
        "invite_id": await world.sql(
            "INSERT INTO invites (tenant_id, purpose, email, role, token_hash, expires_at)"
            " VALUES (:tenant, 'join', 'a@example.com', 'user', sha256(:random),"
            "         now() + interval '1 day') RETURNING id",
            tenant=tenant,
            random=uuid4().bytes,
        ),
    }


def test_every_endpoint_has_a_rule(app: FastAPI) -> None:
    """A new endpoint fails this until someone decides who may use it."""
    actual = {
        (method.upper(), path)
        for path, operations in app.openapi()["paths"].items()
        for method in operations
    }
    assert actual == PUBLIC | {(rule.method, f"/api/v1{rule.path}") for rule in RULES}


@pytest.mark.parametrize("rule", RULES, ids=lambda rule: f"{rule.method} {rule.path}")
async def test_each_role_gets_the_expected_answer(
    client: AsyncClient, people: dict[str, Person], ids: dict[str, UUID], rule: Rule
) -> None:
    async def call(headers: dict[str, str]) -> int:
        path = rule.path.format(**ids)
        response = await client.request(rule.method, path, json=rule.body, headers=headers)
        return response.status_code

    # Refusals first: they must not have changed anything for the admin's turn.
    assert await call({}) == 401
    assert await call({"Authorization": "Bearer nonsense"}) == 401
    assert ("{" in rule.path) == (rule.outsider is not None)
    if rule.outsider is not None:
        assert await call(people["outsider"].headers) == rule.outsider
    assert await call(people["user"].headers) == rule.user
    assert await call(people["admin"].headers) == rule.admin


async def test_refused_calls_change_nothing(
    client: AsyncClient, world: World, people: dict[str, Person], ids: dict[str, UUID]
) -> None:
    tenant = people["admin"].tenant_id
    before = await world.epoch(tenant)
    for rule in RULES:
        if rule.user == 403 and rule.method != "GET":
            for caller in ("user", "outsider"):
                if caller == "user" or rule.outsider:
                    await client.request(
                        rule.method,
                        rule.path.format(**ids),
                        json=rule.body,
                        headers=people[caller].headers,
                    )
    assert await world.epoch(tenant) == before
    assert await world.actions(tenant) == []
