from collections.abc import AsyncIterator
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import Connection, inspect, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import DBAPIError, ProgrammingError

from documind.api.app import create_app
from documind.cli import check_database
from documind.core.settings import ApiSettings, Settings
from documind.db.database import Database
from documind.db.models import Base
from tests.integration.postgres import DatabaseUrls, alembic, connect


@pytest.fixture
async def api(settings: Settings, database_urls: DatabaseUrls) -> AsyncIterator[Database]:
    # One connection, so consecutive sessions are certain to reuse it.
    database = connect(settings, database_urls.api, database_pool_size=1, database_max_overflow=0)
    yield database
    await database.close()


@pytest.fixture
async def two_tenants(owner: Database) -> tuple[UUID, UUID]:
    async with owner.session_without_tenant() as session:
        rows = await session.scalars(
            text("INSERT INTO tenants (name, slug) VALUES ('A', :a), ('B', :b) RETURNING id"),
            {"a": f"a-{uuid4().hex}", "b": f"b-{uuid4().hex}"},
        )
        first, second = rows.all()
    return first, second


async def visible_tenants(session: object) -> set[UUID]:
    return set(await session.scalars(text("SELECT id FROM tenants")))  # type: ignore[attr-defined]


async def test_session_sees_only_its_own_tenant(
    api: Database, two_tenants: tuple[UUID, UUID]
) -> None:
    for tenant in two_tenants:
        async with api.tenant_session(tenant) as session:
            assert await visible_tenants(session) == {tenant}


async def test_without_a_tenant_nothing_is_visible(
    api: Database, two_tenants: tuple[UUID, UUID]
) -> None:
    async with api.session_without_tenant() as session:
        assert await visible_tenants(session) == set()


async def test_tenant_does_not_survive_on_a_pooled_connection(
    api: Database, two_tenants: tuple[UUID, UUID]
) -> None:
    async with api.tenant_session(two_tenants[0]) as session:
        first_backend = await session.scalar(text("SELECT pg_backend_pid()"))
    async with api.session_without_tenant() as session:
        assert await session.scalar(text("SELECT pg_backend_pid()")) == first_backend
        assert await visible_tenants(session) == set()


async def test_one_tenant_cannot_update_another(
    api: Database, two_tenants: tuple[UUID, UUID]
) -> None:
    async with api.tenant_session(two_tenants[0]) as session:
        updated = await session.scalars(
            text("UPDATE tenants SET knowledge_epoch = 99 WHERE id = :id RETURNING id"),
            {"id": two_tenants[1]},
        )
        assert updated.all() == []


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO tenants (name, slug) VALUES ('x', 'x')",
        "DELETE FROM tenants",
        "ALTER TABLE tenants DISABLE ROW LEVEL SECURITY",
        "CREATE TABLE sneaky (id int)",
    ],
)
async def test_api_role_cannot_do_owner_work(
    api: Database, two_tenants: tuple[UUID, UUID], statement: str
) -> None:
    with pytest.raises(ProgrammingError):
        async with api.tenant_session(two_tenants[0]) as session:
            await session.execute(text(statement))


async def test_every_table_has_row_level_security(owner: Database) -> None:
    """Fails when a future migration adds a table and forgets its policy."""
    async with owner.session_without_tenant() as session:
        unprotected = await session.scalars(
            text(
                "SELECT c.relname FROM pg_class c"
                " WHERE c.relnamespace = 'public'::regnamespace AND c.relkind IN ('r', 'p')"
                " AND c.relname <> 'alembic_version'"
                " AND NOT (c.relrowsecurity AND EXISTS"
                "          (SELECT 1 FROM pg_policy p WHERE p.polrelid = c.oid))"
            )
        )
        assert unprotected.all() == []


async def test_models_match_the_migrated_tables(owner: Database) -> None:
    def describe(connection: Connection) -> dict[str, dict[str, tuple[str, bool]]]:
        inspector = inspect(connection)
        return {
            table: {
                column["name"]: (
                    column["type"].compile(dialect=connection.dialect),
                    bool(column["nullable"]),
                )
                for column in inspector.get_columns(table)
            }
            for table in inspector.get_table_names()
            if table != "alembic_version"
        }

    async with owner.session_without_tenant() as session:
        migrated = await (await session.connection()).run_sync(describe)
    dialect = postgresql.dialect()
    assert migrated == {
        table.name: {
            column.name: (column.type.compile(dialect=dialect), bool(column.nullable))
            for column in table.columns
        }
        for table in Base.metadata.sorted_tables
    }


async def test_errors_do_not_contain_query_values(api: Database) -> None:
    with pytest.raises(DBAPIError) as caught:
        async with api.session_without_tenant() as session:
            await session.execute(text("SELECT 1 / 0 WHERE :q = :q"), {"q": "private question"})
    assert "private question" not in str(caught.value)


async def test_check_accepts_runtime_roles_and_rejects_the_owner(
    settings: Settings, database_urls: DatabaseUrls
) -> None:
    def using(url: str) -> Settings:
        return settings.model_copy(update={"database_url": SecretStr(url)})

    assert "documind_api" in await check_database(using(database_urls.api))
    assert "documind_worker" in await check_database(using(database_urls.worker))
    with pytest.raises(RuntimeError, match="bypasses row-level security"):
        await check_database(using(database_urls.owner))


async def test_api_is_ready_with_a_database(
    settings: ApiSettings, database_urls: DatabaseUrls
) -> None:
    app = create_app(settings.model_copy(update={"database_url": SecretStr(database_urls.api)}))
    async with AsyncClient(transport=ASGITransport(app), base_url="http://test") as client:
        assert (await client.get("/health/ready")).status_code == 200
    await app.state.database.close()


def test_migrations_can_be_reversed_and_reapplied(database_urls: DatabaseUrls) -> None:
    alembic(database_urls.owner, "downgrade", "base")
    alembic(database_urls.owner, "upgrade", "head")
