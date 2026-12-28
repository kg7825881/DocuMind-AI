"""What the database itself refuses, even if application code has a bug."""

from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError

from documind.core.settings import ApiSettings
from documind.db.database import Database
from documind.db.models import Base
from tests.integration.conftest import DatabaseUrls, connect
from tests.integration.world import Person, World

TABLES = sorted(Base.metadata.tables)


@pytest.fixture
async def api(settings: ApiSettings, database_urls: DatabaseUrls) -> AsyncIterator[Database]:
    database = connect(settings, database_urls.api)
    yield database
    await database.close()


@pytest.fixture
async def person(world: World) -> Person:
    """Someone in an organization that has a row in every table."""
    person = await world.person(await world.tenant(), "admin")
    collection = await world.collection(person.tenant_id)
    document = await world.document(person.tenant_id, collection)
    await world.grant("collection", collection, person)
    await world.grant("document", document, person)
    await world.sql(
        "INSERT INTO refresh_tokens (token_hash, tenant_id, session_id)"
        " VALUES (sha256(uuid_send(:s)), :t, :s)",
        t=person.tenant_id,
        s=person.session_id,
    )
    await world.sql(
        "INSERT INTO invites (tenant_id, purpose, email, role, token_hash, expires_at)"
        " VALUES (:t, 'join', 'a@example.com', 'user', sha256(uuid_send(:t)), now())",
        t=person.tenant_id,
    )
    await world.sql(
        "INSERT INTO audit_events (tenant_id, action) VALUES (:t, 'x')", t=person.tenant_id
    )
    return person


@pytest.mark.parametrize("table", TABLES)
async def test_unfiltered_queries_see_only_the_current_organization(
    api: Database, world: World, person: Person, table: str
) -> None:
    query = text(f"SELECT count(*) FROM {table}")  # noqa: S608 - names come from our models
    async with api.session_without_tenant() as db:
        assert await db.scalar(query) == 0, "visible with no organization set"
    async with api.tenant_session(person.tenant_id) as db:
        assert await db.scalar(query) == 1
    async with api.tenant_session(await world.tenant()) as db:
        assert await db.scalar(query) == (1 if table == "tenants" else 0)


async def test_login_sees_one_account_and_no_organization(
    api: Database, world: World, person: Person
) -> None:
    await world.person(person.tenant_id)
    async with api.login_session(person.email.upper()) as db:
        assert (await db.scalars(text("SELECT id FROM users"))).all() == [person.id]
        assert await db.scalar(text("SELECT count(*) FROM memberships")) == 0


async def test_one_member_cannot_change_another_ones_password(
    api: Database, world: World, person: Person
) -> None:
    other = await world.person(person.tenant_id)
    async with api.tenant_session(person.tenant_id, person.id) as db:
        changed = await db.scalars(text("UPDATE users SET password_hash = 'x' RETURNING id"))
        assert changed.all() == [person.id]
        assert await db.scalar(text("SELECT count(*) FROM users WHERE id = :i"), {"i": other.id})
        await db.rollback()


async def test_a_person_cannot_change_their_role_outside_their_organization(
    api: Database, person: Person
) -> None:
    async with api.session_without_tenant() as db:
        await db.execute(
            text("SELECT set_config('app.user_id', :id, true)"), {"id": str(person.id)}
        )
        assert await db.scalar(text("SELECT count(*) FROM memberships")) == 1
        changed = await db.scalars(text("UPDATE memberships SET role = 'admin' RETURNING role"))
        assert changed.all() == []


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE audit_events SET action = 'y'",
        "DELETE FROM audit_events",
        "DELETE FROM users",
        "UPDATE users SET email = 'x@example.com'",
        "UPDATE sessions SET user_id = uuidv7()",
        "UPDATE documents SET deleted_at = NULL",
    ],
)
async def test_forbidden_statements(api: Database, person: Person, statement: str) -> None:
    with pytest.raises(ProgrammingError, match="permission denied"):
        async with api.tenant_session(person.tenant_id, person.id) as db:
            await db.execute(text(statement))


async def test_the_worker_cannot_read_accounts(
    settings: ApiSettings, database_urls: DatabaseUrls, person: Person
) -> None:
    worker = connect(settings, database_urls.worker)
    with pytest.raises(ProgrammingError, match="permission denied"):
        async with worker.tenant_session(person.tenant_id) as db:
            await db.execute(text("SELECT password_hash FROM users"))
    await worker.close()
