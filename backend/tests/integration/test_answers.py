"""Asking questions through the real API: who sees what, and what happens on failure."""

import asyncio
import json
import random
import socket
import threading
import time
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
import uvicorn
from fastapi import FastAPI
from httpx import AsyncClient, Response
from sqlalchemy import text

from documind.api.app import create_app
from documind.core.logging import configure_logging
from documind.core.settings import ApiSettings
from documind.db.database import Database
from documind.modules.access import Reader
from documind.modules.conversations import store
from documind.modules.conversations.answering import DECLINED, Question
from documind.modules.retrieval.config import RagConfig
from documind.modules.retrieval.search import Scope, search_by_keyword, search_by_meaning
from tests.integration.library import Library, Worker
from tests.integration.postgres import DatabaseUrls, connect
from tests.integration.world import Person, World
from tests.model_server import ModelServer, embed

POLICY = (
    b"# Policy\n\n## Refunds\n\nRefunds take 30 days.\n\n## Parking\n\nParking costs 9 euros.\n"
)


@dataclass
class Answer:
    status: int
    events: list[tuple[str, dict[str, Any]]]
    body: dict[str, Any]

    @property
    def names(self) -> list[str]:
        """Without repeats: a long answer has many pieces."""
        names = [name for name, _ in self.events]
        return [name for i, name in enumerate(names) if i == 0 or names[i - 1] != name]

    @property
    def text(self) -> str:
        return "".join(data["text"] for name, data in self.events if name == "delta")

    def all(self, name: str) -> list[dict[str, Any]]:
        return [data for event, data in self.events if event == name]

    def one(self, name: str) -> dict[str, Any]:
        (data,) = self.all(name)
        return data


def parse(response: Response) -> Answer:
    if response.status_code != 200:
        return Answer(response.status_code, [], response.json())
    events = []
    for block in response.text.strip().split("\n\n"):
        if not block.startswith(":"):
            name, data = block.split("\n")
            events.append((name.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
    return Answer(200, events, {})


class Chat:
    def __init__(self, client: AsyncClient, person: Person) -> None:
        self.client, self.person = client, person
        self.id = ""

    async def call(self, method: str, path: str, body: Any = None) -> Response:
        return await self.client.request(method, path, json=body, headers=self.person.headers)

    async def start(
        self, collections: list[UUID] | None = None, documents: list[UUID] | None = None
    ) -> "Chat":
        body = {
            "collection_ids": [str(c) for c in collections or []],
            "document_ids": [str(d) for d in documents or []],
        }
        response = await self.call("POST", "/conversations", body)
        assert response.status_code == 201, response.text
        self.id = response.json()["id"]
        return self

    async def ask(self, question: str, key: UUID | None = None) -> Answer:
        body = {"content": question, "client_message_id": str(key or uuid4())}
        return parse(await self.call("POST", f"/conversations/{self.id}/messages", body))

    async def messages(self) -> list[dict[str, Any]]:
        """Oldest first."""
        response = await self.call("GET", f"/conversations/{self.id}/messages")
        assert response.status_code == 200
        return list(reversed(response.json()["items"]))


async def until_answering(models: ModelServer) -> None:
    for _ in range(500):
        if "chat" in models.calls:
            return
        await asyncio.sleep(0.02)
    raise AssertionError("the model was never asked")


@pytest.fixture
async def chat(client: AsyncClient, library: Library) -> Chat:
    return await Chat(client, library.user).start()


@pytest.fixture
async def policy(library: Library, worker: Worker) -> str:
    document = await library.add(POLICY, "policy.md")
    await worker.finish()
    return document


# --- A good answer ----------------------------------------------------------


async def test_an_answer_is_streamed_cited_and_saved(chat: Chat, policy: str, world: World) -> None:
    answer = await chat.ask("How many days do refunds take?")
    assert answer.names == ["accepted", "status", "delta", "citation", "delta", "done"]
    assert answer.text == "Refunds take 30 days. [S1]"
    source = answer.one("citation")
    assert (source["document_id"], source["title"]) == (policy, "policy")
    assert (source["quote"], source["heading_path"]) == (
        "Refunds take 30 days.",
        ["Policy", "Refunds"],
    )
    assert (source["line_start"], source["version_no"]) == (5, 1)
    assert answer.one("done")["grounding"] == "grounded"
    assert answer.one("done")["degraded"] == []

    question, saved = await chat.messages()
    assert (question["role"], question["content"]) == ("user", "How many days do refunds take?")
    assert (saved["content"], saved["status"]) == (answer.text, "complete")
    assert saved["citations"] == [source]
    assert (await chat.call("GET", "/conversations")).json()["items"][0]["title"] == (
        "How many days do refunds take?"
    )
    run = await world.sql(
        "SELECT to_jsonb(r) || jsonb_build_object('config', c.settings) FROM answer_runs r"
        " JOIN rag_configs c ON c.id = r.config_id WHERE message_id = :id",
        id=UUID(saved["id"]),
    )
    assert (run["outcome"], run["input_tokens"], run["output_tokens"]) == ("grounded", 100, 20)
    assert {"embed", "semantic_search", "keyword_search", "rerank", "generate"} <= set(
        run["stage_ms"]
    )
    assert run["config"]["llm_model"] == "test-llm"
    assert "refund" not in json.dumps(run).lower(), "admins can see this table"


async def test_a_question_without_evidence_is_declined_without_the_model(
    chat: Chat, policy: str, models: ModelServer
) -> None:
    answer = await chat.ask("zebra migration?")
    assert (answer.text, answer.one("done")["grounding"]) == (DECLINED, "declined")
    assert answer.all("citation") == []
    assert "chat" not in models.calls


async def test_the_model_can_decline(chat: Chat, policy: str, models: ModelServer) -> None:
    models.reply = "NOT_FOUND"
    answer = await chat.ask("Do refunds take weekends into account?")
    assert (answer.text, answer.one("done")["grounding"]) == (DECLINED, "declined")


async def test_invented_sources_are_removed_and_reported(
    chat: Chat, policy: str, models: ModelServer, world: World
) -> None:
    models.reply = "Thirty days [S7]. Promise."
    answer = await chat.ask("How long do refunds take?")
    assert answer.text == "Thirty days. Promise."
    assert answer.one("done")["grounding"] == "uncited"
    invalid = await world.sql(
        "SELECT invalid_citations FROM answer_runs WHERE message_id = :id",
        id=UUID(answer.one("accepted")["answer_id"]),
    )
    assert invalid == 1


async def test_a_follow_up_is_searched_as_a_complete_question(
    chat: Chat, policy: str, models: ModelServer
) -> None:
    await chat.ask("How much does parking cost?")
    answer = await chat.ask("And per week?")
    assert "Parking costs 9 euros" in answer.text, "found only because of the first question"
    rewriting, answering = models.prompts[-2:]
    assert "<last_question>\nAnd per week?" in rewriting
    assert "Assistant: Parking costs 9 euros." in answering
    assert "[S1]" not in answering.partition("</passages>")[2]

    models.prompts.clear()
    fresh = await Chat(chat.client, chat.person).start()
    await fresh.ask("How long do refunds take?")
    assert "arking" not in models.prompts[-1].partition("</passages>")[2], "another conversation"


# --- Who sees what ----------------------------------------------------------


@pytest.mark.parametrize("seed", range(3))
async def test_nobody_is_shown_a_passage_they_cannot_read(
    client: AsyncClient, world: World, models: ModelServer, seed: int
) -> None:
    """Random organizations. Every passage matches the question equally well."""
    pick = random.Random(seed)  # noqa: S311
    everyone: list[Person] = []
    secrets: dict[str, UUID] = {}
    for _ in range(2):
        tenant = await world.tenant()
        people = [await world.person(tenant, role) for role in ("admin", "user", "user")]
        everyone += people
        for _ in range(3):
            collection = await world.collection(tenant, pick.choice(["organization", "restricted"]))
            for person in pick.sample(people, pick.randint(0, 2)):
                await world.grant("collection", collection, person)
            for _ in range(3):
                document = await world.document(
                    tenant,
                    collection,
                    pick.choice(["inherit", "restricted"]),
                    deleted=pick.random() < 0.2,
                )
                for person in pick.sample(people, pick.randint(0, 1)):
                    await world.grant("document", document, person)
                secret = f"code{uuid4().hex[:8]}"
                await world.passage(document, f"The vault code is {secret}.")
                secrets[secret] = document

    for person in everyone:
        # What this person can read according to the document list, tested elsewhere.
        listed = await client.get("/documents?limit=100", headers=person.headers)
        readable = {item["id"] for item in listed.json()["items"]}
        models.prompts.clear()
        for broken in ("", "rerank", "embeddings"):
            models.failing = {broken}
            chat = await Chat(client, person).start()
            answer = await chat.ask(f"What is the vault code? {uuid4().hex}")
            assert answer.status == 200
        shown = {s for s in secrets if any(s in prompt for prompt in models.prompts)}
        expected = {s for s, document in secrets.items() if str(document) in readable}
        assert shown <= expected, "a passage leaked"
        assert len(shown) == min(len(expected), 10), "readable passages were crowded out"


async def test_a_conversation_can_be_limited_to_collections(
    client: AsyncClient, library: Library, world: World
) -> None:
    other = await world.collection(library.admin.tenant_id, "organization")
    hidden = await world.collection(library.admin.tenant_id)
    for collection, answer in ((library.collection, "red"), (other, "blue")):
        document = await world.document(library.admin.tenant_id, collection)
        await world.passage(document, f"The badge colour is {answer}.")
    limited = await Chat(client, library.user).start([other])
    assert (await limited.ask("Which badge colour?")).text == "The badge colour is blue. [S1]"
    response = await limited.call("POST", "/conversations", {"collection_ids": [str(hidden)]})
    assert (response.status_code, response.json()["code"]) == (422, "unknown_collection")


async def test_a_conversation_can_be_limited_to_documents(
    client: AsyncClient, library: Library, world: World
) -> None:
    tenant = library.admin.tenant_id
    red, blue = [await world.document(tenant, library.collection) for _ in range(2)]
    await world.passage(red, "The badge colour is red.")
    await world.passage(blue, "The badge colour is blue.")
    closed = await world.document(tenant, await world.collection(tenant))
    await world.passage(closed, "The badge colour is secret.")

    listed = await client.get(f"/documents?id={red}&id={closed}", headers=library.user.headers)
    assert [item["id"] for item in listed.json()["items"]] == [str(red)]

    chat = await Chat(client, library.user).start(documents=[red])
    assert (await chat.ask("Which badge colour?")).text == "The badge colour is red. [S1]"

    path = f"/conversations/{chat.id}"
    changed = await chat.call("PATCH", path, {"document_ids": [str(blue)]})
    assert changed.json()["document_ids"] == [str(blue)]
    assert (await chat.ask("Which badge colour?")).text == "The badge colour is blue. [S1]"
    renamed = await chat.call("PATCH", path, {"title": "Badges"})
    assert renamed.json()["document_ids"] == [str(blue)]

    for method, target in (("POST", "/conversations"), ("PATCH", path)):
        response = await chat.call(method, target, {"document_ids": [str(red), str(closed)]})
        assert (response.status_code, response.json()["code"]) == (422, "unknown_document")

    # Losing the only chosen document must not widen the search to everything else.
    deleted = await client.delete(f"/documents/{blue}", headers=library.admin.headers)
    assert deleted.status_code == 204
    answer = await chat.ask("Which badge colour is it now?")
    assert answer.one("done")["grounding"] == "declined"
    assert "red" not in answer.text


async def test_conversations_belong_to_one_person(
    client: AsyncClient, chat: Chat, library: Library, policy: str, api: Database
) -> None:
    """Admins included, both through the API and in the database itself."""
    answer = (await chat.ask("How long do refunds take?")).one("accepted")["answer_id"]
    admin = Chat(client, library.admin)
    assert (await admin.call("GET", "/conversations")).json()["items"] == []
    for method, path, body in (
        ("GET", f"/conversations/{chat.id}", None),
        ("GET", f"/conversations/{chat.id}/messages", None),
        ("PATCH", f"/conversations/{chat.id}", {"title": "x"}),
        ("DELETE", f"/conversations/{chat.id}", None),
        (
            "POST",
            f"/conversations/{chat.id}/messages",
            {"content": "x", "client_message_id": str(uuid4())},
        ),
        ("PUT", f"/messages/{answer}/feedback", {"rating": "up"}),
    ):
        assert (await admin.call(method, path, body)).status_code == 404, (method, path)
    assert (await admin.call("DELETE", "/conversations")).status_code == 204
    assert len(await chat.messages()) == 2

    tables = (
        "conversations",
        "messages",
        "message_evidence",
        "message_citations",
    )
    for person, expected in ((library.admin, False), (library.user, True)):
        async with api.tenant_session(person.tenant_id, person.id) as db:
            for table in tables:
                count = await db.scalar(text(f"SELECT count(*) FROM {table}"))  # noqa: S608
                assert bool(count) is expected, table


async def test_answers_are_redacted_when_a_source_becomes_unreadable(
    chat: Chat, policy: str, library: Library, models: ModelServer
) -> None:
    await chat.ask("How much does parking cost?")
    headers = library.admin.headers

    async def restrict(mode: str) -> None:
        response = await chat.client.patch(
            f"/documents/{policy}", json={"access_mode": mode}, headers=headers
        )
        assert response.status_code == 200

    await restrict("restricted")
    _, saved = await chat.messages()
    assert (saved["is_redacted"], saved["content"], saved["citations"]) == (True, "", [])
    models.prompts.clear()
    await chat.ask("And per week?")
    assert "9 euros" not in "".join(models.prompts), "nor may the model repeat it"

    await restrict("inherit")
    assert "9 euros" in (await chat.messages())[1]["content"], "access came back"


async def test_an_uncited_answer_is_hidden_with_any_of_its_evidence(
    chat: Chat, policy: str, library: Library, models: ModelServer
) -> None:
    models.reply = "Thirty days."
    await chat.ask("How long do refunds take?")
    await library.call("DELETE", policy)
    assert (await chat.messages())[1]["is_redacted"]


async def test_an_updated_source_is_marked_and_not_repeated(
    chat: Chat, policy: str, library: Library, worker: Worker, models: ModelServer
) -> None:
    await chat.ask("How much does parking cost?")
    await library.upload(POLICY.replace(b"9 euros", b"12 euros"), document=policy)
    await worker.finish()
    saved = (await chat.messages())[1]
    assert "9 euros" in saved["content"]
    assert saved["citations"][0]["is_current"] is False

    # The exact version it quotes stays open to this person, and only to them.
    path = f"{policy}/content?version=1"
    assert (await library.call("GET", path, library.user)).content == POLICY
    other = await library.world.person(library.user.tenant_id)
    assert (await library.call("GET", path, other)).status_code == 404

    answer = await chat.ask("How much does parking cost now?")
    assert "12 euros" in answer.text
    rewriting, answering = models.prompts[-2:]
    assert "9 euros" in rewriting
    assert "9 euros" not in answering


async def test_erasing_a_document_removes_what_answers_quoted(
    chat: Chat, policy: str, library: Library, worker: Worker, world: World, app: FastAPI
) -> None:
    await chat.ask("How much does parking cost?")
    app.state.settings.deleted_retention_days = 0
    await library.call("DELETE", policy)
    await worker.finish()
    left = await world.sql(
        "SELECT (SELECT count(*) FROM message_citations c WHERE c.tenant_id = :t)"
        " + (SELECT count(*) FROM messages WHERE tenant_id = :t AND content LIKE '%euros%')",
        t=library.user.tenant_id,
    )
    assert left == 0
    saved = (await chat.messages())[1]
    assert (saved["is_redacted"], saved["content"]) == (True, "")


async def test_losing_access_while_the_answer_is_written_discards_it(
    chat: Chat, policy: str, library: Library, models: ModelServer, app: FastAPI
) -> None:
    models.pause_seconds = 0.2
    asking = asyncio.create_task(chat.ask("How long do refunds take?"))
    await until_answering(models)
    await library.call("DELETE", policy)
    answer = await asking
    assert answer.one("error") == {"code": "sources_changed", "retry": True}
    saved = (await chat.messages())[1]
    assert (saved["content"], saved["status"]) == ("", "failed")


async def test_cached_results_do_not_outlive_access(
    app: FastAPI, chat: Chat, policy: str, library: Library, models: ModelServer
) -> None:
    """With a cache that works, because the tests' Redis address refuses connections."""
    stored: dict[str, Any] = {}

    class Memory:
        async def get(self, key: str) -> Any:
            return json.loads(stored[key]) if key in stored else None

        async def set(self, key: str, value: Any, *, ttl_seconds: int) -> None:
            stored[key] = json.dumps(value)

    app.state.answers._retriever._cache = Memory()
    question = "How long do refunds take?"
    await chat.ask(question)
    assert len(stored) == 1
    assert "30 days" not in "".join(stored.values())
    before = models.calls.count("rerank")
    again = await Chat(chat.client, chat.person).start()
    assert "30 days" in (await again.ask(question)).text
    assert models.calls.count("rerank") == before, "answered from the cache"
    # With the same role, so that only the person differs.
    colleague = await library.world.person(library.user.tenant_id, "user")
    await (await Chat(chat.client, colleague).start()).ask(question)
    assert len(stored) == 2, "never shared between people"

    models.failing = {"rerank"}
    during_outage = await Chat(chat.client, chat.person).start()
    await during_outage.ask("How long do refunds take today?")
    assert len(stored) == 2, "worse results must not outlast an outage"
    models.failing = set()

    # Even if a change forgot to advance the epoch, the text is not readable.
    await library.world.sql(
        "UPDATE documents SET access_mode = 'restricted' WHERE id = :id", id=UUID(policy)
    )
    after = await Chat(chat.client, chat.person).start()
    assert (await after.ask(question)).one("done")["grounding"] == "declined"
    assert len(stored) == 2


# --- Failures ---------------------------------------------------------------


async def test_search_works_without_the_embedder_or_reranker(
    chat: Chat, policy: str, models: ModelServer
) -> None:
    for broken in ({"rerank"}, {"embeddings"}, {"rerank", "embeddings"}):
        models.failing = broken
        fresh = await Chat(chat.client, chat.person).start()
        answer = await fresh.ask("How long do refunds take?")
        assert "30 days" in answer.text
        names = {"rerank": "reranker", "embeddings": "embedder"}
        assert set(answer.one("done")["degraded"]) == {names[name] for name in broken}


async def test_without_the_language_model_the_passages_are_still_listed(
    chat: Chat, policy: str, models: ModelServer
) -> None:
    models.failing = {"chat"}
    answer = await chat.ask("How long do refunds take?")
    assert answer.names == ["accepted", "status", "error"]
    error = answer.one("error")
    assert (error["code"], error["retry"]) == ("model_unavailable", True)
    assert error["sources"][0]["title"] == "policy"
    assert (await chat.messages())[1]["status"] == "failed"
    models.failing = set()
    assert "30 days" in (await chat.ask("How long do refunds take?")).text


async def test_questions_and_answers_never_reach_the_logs(
    chat: Chat, policy: str, models: ModelServer, capsys: pytest.CaptureFixture[str]
) -> None:
    configure_logging("INFO", include_exception_messages=False)
    for number, broken in enumerate((set[str](), {"rerank"}, {"embeddings"}, {"chat"})):
        models.failing = broken
        # A new question each time, or the search would come from the cache.
        await chat.ask(f"How long do zebra refunds take in case {number}?")
        await chat.ask(f"And for giraffes in case {number}?")
    logged = "".join(capsys.readouterr())
    for event in ("search_degraded", "rewrite_failed"):
        assert event in logged, "the test itself does not work"
    for unwanted in ("zebra", "giraffe", "30 days", "Logging error"):
        assert unwanted not in logged


async def test_repeating_a_question_returns_the_saved_answer(
    chat: Chat, policy: str, models: ModelServer
) -> None:
    key = uuid4()
    first = await chat.ask("How long do refunds take?", key)
    calls = len(models.calls)
    again = await chat.ask("How long do refunds take?", key)
    assert again.names == ["accepted", "saved"]
    assert again.one("accepted") == first.one("accepted")
    assert again.one("saved")["content"] == first.text
    assert len(again.one("saved")["citations"]) == 1
    assert len(models.calls) == calls
    assert len(await chat.messages()) == 2


async def test_one_answer_at_a_time(chat: Chat, policy: str, models: ModelServer) -> None:
    models.pause_seconds = 0.1
    other = await Chat(chat.client, chat.person).start()
    answers = await asyncio.gather(
        *(c.ask("How long do refunds take?") for c in (chat, other, chat))
    )
    assert sorted(a.status for a in answers) == [200, 409, 409]
    assert {a.body.get("code") for a in answers} == {None, "answer_running"}
    assert (await chat.ask("How long do refunds take?")).status == 200


async def test_an_abandoned_answer_does_not_block_the_next(
    chat: Chat, policy: str, world: World
) -> None:
    accepted = (await chat.ask("How long do refunds take?")).one("accepted")
    await world.sql(
        "UPDATE messages SET status = 'streaming', created_at = now() - interval '1 hour'"
        " WHERE id = :id",
        id=UUID(accepted["answer_id"]),
    )
    saved = (await chat.messages())[1]
    assert (saved["status"], saved["error_code"]) == ("failed", "interrupted")
    assert (await chat.ask("How long do refunds take?")).status == 200


async def test_limits_on_questions_and_tokens(
    app: FastAPI, chat: Chat, policy: str, library: Library
) -> None:
    app.state.settings.daily_tokens_per_user = 100
    assert (await chat.ask("How long do refunds take?")).status == 200
    # Deleting the evidence of past questions does not refill the budget.
    await chat.call("DELETE", "/conversations")
    await chat.start()
    refused = await chat.ask("How long do refunds take?")
    assert (refused.status, refused.body["code"]) == (429, "token_budget_reached")
    colleague = await Chat(chat.client, library.admin).start()
    assert (await colleague.ask("How long do refunds take?")).status == 200
    app.state.settings.daily_tokens_per_organization = 100
    assert (await colleague.ask("How long do refunds take?")).status == 429

    app.state.settings.questions_per_minute = 1
    refused = await colleague.ask("How long do refunds take?")
    assert (refused.status, refused.body["code"]) == (429, "too_many_attempts")


async def test_an_endless_answer_is_stopped(
    chat: Chat, policy: str, models: ModelServer, app: FastAPI
) -> None:
    app.state.answers._timeout_seconds = 3
    models.reply, models.pause_seconds = "word " * 100, 0.1
    answer = await chat.ask("How long do refunds take?")
    assert answer.one("error")["code"] == "answer_timeout"
    assert (await chat.messages())[1]["content"].startswith("word")


async def test_an_answer_that_is_too_long_is_marked(
    chat: Chat, policy: str, models: ModelServer
) -> None:
    models.finish_reason = "length"
    answer = await chat.ask("How long do refunds take?")
    assert answer.one("done")["is_cut_off"]
    saved = (await chat.messages())[1]
    assert (saved["status"], saved["error_code"]) == ("complete", "cut_off")


async def test_deleting_a_conversation_during_its_answer(
    chat: Chat, policy: str, models: ModelServer, world: World
) -> None:
    models.pause_seconds = 0.1
    asking = asyncio.create_task(chat.ask("How long do refunds take?"))
    await until_answering(models)
    assert (await chat.call("DELETE", f"/conversations/{chat.id}")).status_code == 204
    assert (await asking).names[-1] == "done"
    kept = await world.sql(
        "SELECT count(*) FROM answer_runs WHERE user_id = :u AND message_id IS NULL",
        u=chat.person.id,
    )
    assert kept == 1, "the tokens were used, so they still count"


async def test_rating_an_answer(chat: Chat, policy: str) -> None:
    accepted = (await chat.ask("How long do refunds take?")).one("accepted")
    path = f"/messages/{accepted['answer_id']}/feedback"
    for rating in ("up", "down"):
        assert (await chat.call("PUT", path, {"rating": rating})).status_code == 204
    assert (await chat.messages())[1]["rating"] == "down"
    question = f"/messages/{accepted['question_id']}/feedback"
    assert (await chat.call("PUT", question, {"rating": "up"})).status_code == 404


# --- Over a real connection -------------------------------------------------


@pytest.fixture
def server(api_settings: ApiSettings) -> Iterator[str]:
    """The real web server: a client leaving cannot be simulated without one."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    server = uvicorn.Server(
        uvicorn.Config(create_app(api_settings), host="127.0.0.1", port=port, log_config=None)
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.02)
    yield f"http://127.0.0.1:{port}/api/v1"
    server.should_exit = True
    thread.join(10)


async def test_leaving_stops_the_model_and_keeps_what_was_written(
    server: str, chat: Chat, policy: str, models: ModelServer
) -> None:
    models.reply, models.pause_seconds = "Refunds take thirty days [S1]. " + "word " * 500, 0.02
    body = {"content": "How long do refunds take?", "client_message_id": str(uuid4())}
    url = f"{server}/conversations/{chat.id}/messages"
    received = ""
    async with (
        httpx.AsyncClient(headers=chat.person.headers) as browser,
        browser.stream("POST", url, json=body) as response,
    ):
        async for piece in response.aiter_text():
            received += piece
            if received.count("event: delta") > 10:
                break
    assert "event: done" not in received
    assert await asyncio.to_thread(models.interrupted.wait, 5), "the model kept writing"
    for _ in range(50):
        saved = (await chat.messages())[1]
        if saved["status"] != "streaming":
            break
        await asyncio.sleep(0.1)
    assert saved["status"] == "cancelled"
    assert saved["content"].startswith("Refunds take thirty days [S1].")
    assert len(saved["citations"]) == 1


async def test_leaving_before_the_answer_begins_does_not_block_the_next(
    app: FastAPI, chat: Chat, policy: str
) -> None:
    person = chat.person
    reader = Reader(person.id, person.tenant_id, is_admin=False)
    text = "How long do refunds take?"
    async with app.state.database.tenant_session(person.tenant_id, person.id) as db:
        conversation = await store.get(db, reader, UUID(chat.id))
        limits = store.Limits(60, 10**9, 10**9)
        asked = await store.ask(db, reader, conversation, text, uuid4(), limits)
    unread = app.state.answers.stream(reader, Question(text, UUID(chat.id), asked, ()))
    await unread.aclose()
    for _ in range(50):
        if (await chat.messages())[1]["status"] != "streaming":
            break
        await asyncio.sleep(0.1)
    assert (await chat.ask(text)).status == 200


# --- The searches themselves ------------------------------------------------


@pytest.fixture
async def api(settings: ApiSettings, database_urls: DatabaseUrls) -> AsyncIterator[Database]:
    database = connect(settings, database_urls.api)
    yield database
    await database.close()


async def test_the_approximate_index_finds_the_same_as_exact_search(
    api: Database, world: World
) -> None:
    tenant = await world.tenant()
    user = await world.person(tenant)
    for visibility in ("organization", "restricted"):
        document = await world.document(tenant, await world.collection(tenant, visibility))
        for number in range(30):
            await world.passage(document, f"{visibility} item {number} " + "word " * (number % 7))
    scope = Scope(Reader(user.id, tenant, is_admin=False))
    vector = embed("item 4 word word", 1024)
    found = []
    for limit in (100_000, 0):
        config = RagConfig(exact_search_limit=limit, search_results=20)
        async with api.tenant_session(tenant) as db:
            results = await search_by_meaning(db, scope, vector, "test-model", config)
        assert [s for _, s in results] == sorted((s for _, s in results), reverse=True)
        found.append([round(similarity, 3) for _, similarity in results])
    assert len(found[0]) == 20
    assert found[0] == found[1]


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("what does ERR-4032 mean", "Code ERR-4032 means the disk is full."),
        ("O'Brien's desk", "O'Brien sits at the back."),
        (r"path C:\temp\x", r"Logs are in C:\temp\x on the server."),
        ("refunding", "Refunds need a form."),
        ("the and of", None),
        ("'; DROP TABLE chunks; -- | & ! ( <->", None),
        ("", None),
    ],
)
async def test_keyword_search_accepts_any_text(
    api: Database, world: World, question: str, expected: str | None
) -> None:
    tenant = await world.tenant()
    user = await world.person(tenant)
    document = await world.document(tenant, await world.collection(tenant, "organization"))
    passages = {
        await world.passage(document, content): content
        for content in (
            "Code ERR-4032 means the disk is full.",
            "Code ERR-4033 means the disk is slow.",
            "O'Brien sits at the back.",
            r"Logs are in C:\temp\x on the server.",
            "Refunds need a form.",
            "The code of the back door means nothing.",
        )
    }
    async with api.tenant_session(tenant) as db:
        found = await search_by_keyword(
            db, Scope(Reader(user.id, tenant, is_admin=False)), question, RagConfig()
        )
    assert (passages[found[0]] if found else None) == expected


async def test_the_keyword_function_cannot_reach_another_organization(
    api: Database, world: World
) -> None:
    """It runs without row-level security, so it is called here as an attacker would."""
    tenant, other = await world.tenant(), await world.tenant()
    document = await world.document(other, await world.collection(other, "organization"))
    await world.passage(document, "The vault code is 1234.")
    version = await world.sql("SELECT active_version_id FROM documents WHERE id = :d", d=document)
    # The word must also occur in the attacker's organization. Otherwise it is skipped as
    # unknown, which would hide a missing check.
    own = await world.document(tenant, await world.collection(tenant, "organization"))
    await world.passage(own, "Our vault is blue.")
    call = text(
        "SELECT count(*) FROM search_chunks_by_keyword('vault', ARRAY[CAST(:v AS uuid)], 10)"
    )
    async with api.tenant_session(other) as db:
        assert await db.scalar(call, {"v": version}) == 1
    async with api.tenant_session(tenant) as db:
        assert await db.scalar(call, {"v": version}) == 0
    async with api.session_without_tenant() as db:
        assert await db.scalar(call, {"v": version}) == 0
