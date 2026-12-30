"""What admins learn about usage, and what they must not."""

from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import text

from tests.integration.library import Library
from tests.integration.world import Person, World
from tests.model_server import ModelServer


async def answer(
    world: World,
    person: Person,
    outcome: str = "grounded",
    *,
    cites: UUID | None = None,
    comment: str | None = None,
    days_ago: int = 0,
    stages: str = '{"embed": 100, "semantic_search": 50, "keyword_search": 400,'
    ' "rerank": 200, "generate": 1000}',
) -> UUID:
    """A finished answer with everything the application would save about it."""
    _, message = await world.conversation(person)
    at = {"tenant": person.tenant_id, "message": message, "days": days_ago}
    ago = "now() - make_interval(days => :days)"
    await world.sql(
        "INSERT INTO rag_configs (content_hash, settings) VALUES (sha256('x'), '{}')"
        " ON CONFLICT DO NOTHING"
    )
    await world.sql(
        "INSERT INTO answer_runs (tenant_id, user_id, message_id, config_id, created_at, outcome,"  # noqa: S608
        " input_tokens, output_tokens, stage_ms, degraded, invalid_citations)"
        f" SELECT :tenant, :user, :message, id, {ago}, :outcome, 100, 20,"
        " CAST(:stages AS jsonb), '{}', 0 FROM rag_configs WHERE content_hash = sha256('x')",
        user=person.id,
        outcome=outcome,
        stages=stages,
        **at,
    )
    await world.sql(
        f"UPDATE messages SET created_at = {ago} WHERE id = :message"  # noqa: S608
        " AND tenant_id = :tenant",
        **at,
    )
    if cites:
        await world.sql(
            "INSERT INTO message_evidence (tenant_id, message_id, rank, document_id, version_id,"
            " was_cited) VALUES (:tenant, :message, 1, :document, uuidv7(), true),"
            " (:tenant, :message, 2, :document, uuidv7(), true)",
            tenant=person.tenant_id,
            message=message,
            document=cites,
        )
    if comment is not None:
        await world.sql(
            "INSERT INTO message_feedback (tenant_id, message_id, rating, comment)"
            " VALUES (:tenant, :message, 'down', :comment)",
            tenant=person.tenant_id,
            message=message,
            comment=comment,
        )
    return message


@pytest.fixture
async def admin(client: AsyncClient, library: Library) -> Any:
    async def read(path: str) -> Any:
        response = await client.get(f"/admin/{path}", headers=library.admin.headers)
        assert response.status_code == 200, response.text
        return response.json()

    return read


async def test_the_overview_counts_each_document_where_it_belongs(
    admin: Any, library: Library, world: World
) -> None:
    tenant = library.admin.tenant_id
    await world.document(tenant, library.collection)
    updating = await world.document(tenant, library.collection)
    await world.version(tenant, updating, 2, "processing")
    broken = await world.document(tenant, library.collection)
    await world.version(tenant, broken, 2, "failed")
    await world.document(tenant, library.collection, deleted=True)
    # Another organization's documents must not count.
    other = await world.tenant()
    await world.document(other, await world.collection(other))

    overview = await admin("overview")
    assert overview["documents_ready"] == 3
    assert overview["documents_processing"] == 1
    assert overview["documents_failed"] == 1
    assert overview["documents_deleted"] == 1
    assert overview["collections"] == 1
    [failure] = overview["failures"]
    assert (failure["document_id"], failure["version_no"]) == (str(broken), 2)
    assert failure["active_version"] == 1


async def test_usage_adds_up(admin: Any, library: Library, world: World) -> None:
    await answer(world, library.user)
    await answer(world, library.user, "declined", stages="{}")
    await answer(world, library.admin, "cancelled", stages='{"generate": 900000}')
    await answer(world, library.user, "failed", days_ago=2)
    await answer(world, library.user, days_ago=7)  # just before the period
    await answer(world, await world.person(await world.tenant()))

    usage = await admin("usage?days=7")
    assert len(usage["days"]) == 7
    assert usage["days"][-1]["date"] == datetime.now(UTC).date().isoformat()
    assert [day["totals"]["questions"] for day in usage["days"]] == [0, 0, 0, 0, 1, 0, 3]
    totals = usage["totals"]
    assert totals["questions"] == 4
    assert [totals[k] for k in ("grounded", "declined", "cancelled", "failed")] == [1, 1, 1, 1]
    assert (totals["input_tokens"], totals["output_tokens"]) == (400, 80)
    assert usage["people"] == 2
    # The slower of the two searches, then sorting. Not their sum.
    assert usage["search"] == {"median": 600, "p95": 600}
    # 1600 for the grounded answer and 0 for the declined one. The stopped one is left out.
    assert usage["answer"]["median"] == 800


async def test_an_unused_organization_has_no_numbers_to_divide_by(admin: Any) -> None:
    usage = await admin("usage")
    assert len(usage["days"]) == 30
    assert usage["totals"]["questions"] == 0
    assert usage["search"] is None
    assert (await admin("documents/usage"))["most_cited"] == []


async def test_documents_are_ranked_by_how_many_answers_cite_them(
    admin: Any, library: Library, world: World
) -> None:
    tenant = library.admin.tenant_id
    popular, rare, unused = [await world.document(tenant, library.collection) for _ in range(3)]
    deleted = await world.document(tenant, library.collection, deleted=True)
    for document in (popular, popular, rare, deleted):
        await answer(world, library.user, cites=document)
    await answer(world, library.user, cites=unused, days_ago=60)

    usage = await admin("documents/usage")
    # Citing two passages of one document in one answer counts once.
    assert [(d["document_id"], d["answers"]) for d in usage["most_cited"]] == [
        (str(popular), 2),
        (str(rare), 1),
    ]
    assert [d["document_id"] for d in usage["never_cited"]] == [str(unused)]
    assert usage["never_cited_total"] == 1


async def test_comments_arrive_without_the_person_or_the_question(
    admin: Any, library: Library, world: World
) -> None:
    message = await answer(world, library.user, comment="The date is wrong")
    await answer(world, await world.person(await world.tenant()), comment="Not yours")

    usage = await admin("usage")
    assert usage["rated_down"] == 1
    [comment] = usage["comments"]
    assert comment.keys() == {"rating", "comment", "grounding", "created_at"}
    assert comment["comment"] == "The date is wrong"
    for hidden in (str(message), str(library.user.id), "secret"):
        assert hidden not in str(usage)


@pytest.mark.parametrize("function", ["count_citing_answers", "read_feedback"])
async def test_the_database_itself_answers_only_an_active_admin(
    app: FastAPI, library: Library, world: World, function: str
) -> None:
    """Even if the application forgot to check the role."""
    tenant = library.admin.tenant_id
    document = await world.document(tenant, library.collection)
    await answer(world, library.user, cites=document, comment="Hello")
    former = await world.person(tenant, "admin")
    await world.sql(
        "UPDATE memberships SET is_active = false WHERE user_id = :id AND tenant_id = :tenant",
        id=former.id,
        tenant=tenant,
    )
    outsider = await world.person(await world.tenant(), "admin")

    async def rows(tenant_id: UUID, user_id: UUID | None) -> int:
        async with app.state.database.tenant_session(tenant_id, user_id) as db:
            query = text(f"SELECT * FROM {function}('2000-01-01')")  # noqa: S608
            return len((await db.execute(query)).all())

    assert await rows(tenant, library.admin.id) == 1
    assert await rows(tenant, library.user.id) == 0
    assert await rows(tenant, former.id) == 0
    assert await rows(tenant, outsider.id) == 0
    assert await rows(outsider.tenant_id, outsider.id) == 0
    assert await rows(tenant, None) == 0


async def test_health_names_what_is_down(
    admin: Any, library: Library, world: World, models: ModelServer
) -> None:
    models.failing = {"chat"}
    await world.sql(
        "INSERT INTO jobs (tenant_id, type, target_id, run_after) VALUES"
        " (:tenant, 'ingest', :due, now() - interval '5 minutes'),"
        " (:tenant, 'erase', :later, now() + interval '1 day')",
        tenant=library.admin.tenant_id,
        due=uuid4(),
        later=uuid4(),
    )
    health = await admin("health")
    status = {service["name"]: service["status"] for service in health["services"]}
    assert status == {
        "answering": "down",
        "embedding": "working",
        "reranking": "working",
        "storage": "working",
        "cache": "down",  # tests have no Redis
    }
    assert health["queue"]["waiting"] == 2
    assert 299 < health["queue"]["oldest_waiting_seconds"] < 330

    models.failing = set()
    models.models = ["another-model"]
    services = (await admin("health"))["services"]
    assert {"name": "answering", "status": "down"} in services


async def test_the_audit_log_uses_names(client: AsyncClient, admin: Any, library: Library) -> None:
    created = await client.post(
        "/collections", json={"name": "Contracts"}, headers=library.admin.headers
    )
    event = (await admin("audit"))["items"][0]
    assert event["actor_name"] == "Sam Doe"
    assert event["target_name"] == "Contracts"
    collection = created.json()["id"]
    await client.delete(f"/collections/{collection}", headers=library.admin.headers)
    event = (await admin("audit"))["items"][0]
    assert (event["target_id"], event["target_name"]) == (collection, None)

    invite = {"email": "new@example.com"}
    await client.post("/users/invites", json=invite, headers=library.admin.headers)
    assert (await admin("audit"))["items"][0]["target_name"] == "new@example.com"
