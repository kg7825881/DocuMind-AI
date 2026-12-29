"""What the database itself refuses, even if application code has a bug."""

from collections.abc import AsyncIterator
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError

from documind.core.settings import ApiSettings
from documind.db.database import Database
from documind.db.models import Base
from tests.integration.postgres import DatabaseUrls, connect
from tests.integration.world import Person, World

# These name models and settings, which are the same for every organization.
TABLES = sorted(set(Base.metadata.tables) - {"embedding_profiles", "rag_configs"})


@pytest.fixture
async def api(settings: ApiSettings, database_urls: DatabaseUrls) -> AsyncIterator[Database]:
    database = connect(settings, database_urls.api)
    yield database
    await database.close()


@pytest.fixture
async def person(world: World) -> Person:
    """Someone in an organization that has a row in every table."""
    # Not organization data, so one row is shared by all of these tests.
    await world.sql(
        "INSERT INTO embedding_profiles (model, dimensions) VALUES ('isolation', 1024)"
        " ON CONFLICT DO NOTHING"
    )
    person = await world.person(await world.tenant(), "admin")
    collection = await world.collection(person.tenant_id)
    document = await world.document(person.tenant_id, collection, uploader=person)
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
    version = await world.sql("SELECT active_version_id FROM documents WHERE id = :id", id=document)
    await world.sql(
        "INSERT INTO jobs (tenant_id, type, target_id) VALUES (:t, 'purge', :d)",
        t=person.tenant_id,
        d=document,
    )
    chunk = await world.sql(
        "INSERT INTO chunks (tenant_id, document_id, version_id, ordinal, content,"
        " context_header, heading_path, token_count)"
        " VALUES (:t, :d, :v, 0, 'x', 'x', '{}', 1) RETURNING id",
        t=person.tenant_id,
        d=document,
        v=version,
    )
    await world.sql(
        "INSERT INTO chunk_embeddings (tenant_id, chunk_id, profile_id, version_id, embedding)"
        " SELECT :t, :c, id, :v, array_fill(1, ARRAY[1024])::halfvec FROM embedding_profiles"
        " WHERE model = 'isolation'",
        t=person.tenant_id,
        c=chunk,
        v=version,
    )
    await _add_conversation(world, person, document, version)
    return person


async def _add_conversation(world: World, person: Person, document: UUID, version: UUID) -> None:
    _, answer = await world.conversation(person)
    source = {"t": person.tenant_id, "m": answer, "d": document, "v": version}
    await world.sql(
        "INSERT INTO message_evidence (tenant_id, message_id, rank, document_id, version_id,"
        " was_cited) VALUES (:t, :m, 1, :d, :v, true)",
        **source,
    )
    await world.sql(
        "INSERT INTO message_citations (tenant_id, message_id, marker, document_id, version_id,"
        " version_no, quote, heading_path) VALUES (:t, :m, 1, :d, :v, 1, 'secret', '{}')",
        **source,
    )
    await world.sql(
        "INSERT INTO message_feedback (tenant_id, message_id, rating, comment)"
        " VALUES (:t, :m, 'up', 'x')",
        t=person.tenant_id,
        m=answer,
    )
    await world.sql(
        "INSERT INTO rag_configs (content_hash, settings) VALUES (sha256('isolation'), '{}')"
        " ON CONFLICT DO NOTHING"
    )
    await world.sql(
        "INSERT INTO answer_runs (tenant_id, user_id, message_id, config_id, outcome,"
        " input_tokens, output_tokens, stage_ms, degraded, invalid_citations)"
        " SELECT :t, :u, :m, id, 'grounded', 1, 1, '{}', '{}', 0 FROM rag_configs"
        " WHERE content_hash = sha256('isolation')",
        t=person.tenant_id,
        u=person.id,
        m=answer,
    )


@pytest.mark.parametrize("table", TABLES)
async def test_unfiltered_queries_see_only_the_current_organization(
    api: Database, world: World, person: Person, table: str
) -> None:
    query = text(f"SELECT count(*) FROM {table}")  # noqa: S608 - names come from our models
    async with api.session_without_tenant() as db:
        assert await db.scalar(query) == 0, "visible with no organization set"
    async with api.tenant_session(person.tenant_id, person.id) as db:
        assert await db.scalar(query) >= 1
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
        "DELETE FROM documents",
        "UPDATE document_versions SET storage_key = 'x'",
        "UPDATE document_versions SET sha256 = sha256('x')",
        "INSERT INTO chunks (content) VALUES ('x')",
        "UPDATE message_citations SET quote = 'x'",
        "DELETE FROM answer_runs",
        "UPDATE conversations SET user_id = uuidv7()",
    ],
)
async def test_forbidden_statements(api: Database, person: Person, statement: str) -> None:
    with pytest.raises(ProgrammingError, match="permission denied"):
        async with api.tenant_session(person.tenant_id, person.id) as db:
            await db.execute(text(statement))


@pytest.fixture
async def worker(settings: ApiSettings, database_urls: DatabaseUrls) -> AsyncIterator[Database]:
    database = connect(settings, database_urls.worker)
    yield database
    await database.close()


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT password_hash FROM users",
        "SELECT token_hash FROM invites",
        "SELECT action FROM audit_events",
        "UPDATE documents SET deleted_at = NULL",
        "SELECT content FROM messages",
        "SELECT quote FROM message_citations",
        "SELECT title FROM conversations",
    ],
)
async def test_the_worker_cannot_do_more_than_its_jobs(
    worker: Database, person: Person, statement: str
) -> None:
    with pytest.raises(ProgrammingError, match="permission denied"):
        async with worker.tenant_session(person.tenant_id) as db:
            await db.execute(text(statement))


async def test_the_worker_finds_jobs_everywhere_but_changes_only_its_own(
    worker: Database, world: World, person: Person
) -> None:
    mine = {"t": person.tenant_id}
    async with worker.tenant_session(await world.tenant()) as db:
        found = await db.scalar(text("SELECT count(*) FROM jobs WHERE tenant_id = :t"), mine)
        assert found == 1
        changed = await db.scalars(
            text("UPDATE jobs SET attempt = 9 WHERE tenant_id = :t RETURNING id"), mine
        )
        assert changed.all() == []
        assert await db.scalar(text("SELECT count(*) FROM chunks")) == 0


@pytest.mark.parametrize("table", ["sessions", "invites", "audit_events", "jobs"])
async def test_the_worker_can_delete_only_expired_rows(
    worker: Database, world: World, person: Person, table: str
) -> None:
    async with worker.tenant_session(person.tenant_id) as db:
        await db.execute(text(f"DELETE FROM {table}"))  # noqa: S608
    count = f"SELECT count(*) FROM {table} WHERE tenant_id = :t"  # noqa: S608
    assert await world.sql(count, t=person.tenant_id) == 1
