"""The life of a document through the real API, storage, database and worker code.

The worker is run step by step, so that a test controls exactly when each job happens.
"""

import asyncio
import io
import threading
import time
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from httpx import AsyncClient, Response
from pydantic import SecretStr

from documind.core.settings import ApiSettings, Settings
from documind.db.database import Database
from documind.modules import jobs
from documind.modules.ingestion import cleanup, pipeline, runner
from documind.parser.server import ParserServer
from documind.providers.embedding import Embedder
from documind.providers.storage import BlobStorage
from tests.embedding_server import EmbeddingServer, embed
from tests.integration.conftest import DatabaseUrls
from tests.integration.world import Person, World
from tests.unit.test_parser import word_file

HANDBOOK = b"""# Handbook

Welcome to Acme.

## Refunds

Refunds take 30 days.

## Holidays

Everyone gets 25 days.
"""


@pytest.fixture(scope="module")
def embeddings() -> Iterator[EmbeddingServer]:
    server = EmbeddingServer()
    server.start()
    yield server
    server.shutdown()


@pytest.fixture(scope="module")
def parser_url() -> Iterator[str]:
    server = ParserServer("127.0.0.1", 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


@dataclass
class Worker:
    settings: Settings
    world: World

    async def step(self) -> bool:
        return await runner.run_next(self.settings)

    async def finish(self) -> None:
        """Do everything that is due now."""
        for _ in range(50):
            if not await self.step():
                return
        raise AssertionError("the queue never became empty")

    async def skip_waiting(self) -> None:
        """Pretend that every delay and lease has run out."""
        await self.world.sql("UPDATE jobs SET run_after = now() WHERE status = 'queued'")
        await self.world.sql(
            "UPDATE jobs SET lease_expires_at = now() - interval '1 second'"
            " WHERE status = 'running'"
        )


@pytest.fixture
async def worker(
    world: World,
    storage_settings: ApiSettings,
    database_urls: DatabaseUrls,
    embeddings: EmbeddingServer,
    parser_url: str,
) -> Worker:
    embeddings.failing, embeddings.dimensions = False, None
    await world.sql("DELETE FROM jobs")  # left by other tests
    settings = storage_settings.model_copy(
        update={
            "database_url": SecretStr(database_urls.worker),
            "embedding_base_url": embeddings.url,
            "embedding_batch_size": 2,
            "parser_url": parser_url,
        }
    )
    return Worker(settings, world)


@pytest.fixture
async def worker_database(worker: Worker) -> AsyncIterator[Database]:
    database = Database(worker.settings)
    yield database
    await database.close()


class Library:
    """One organization with an open collection, an admin and an ordinary user."""

    def __init__(self, client: AsyncClient, world: World, admin: Person, user: Person) -> None:
        self.client, self.world, self.admin, self.user = client, world, admin, user
        self.collection: UUID

    async def upload(
        self,
        content: bytes = HANDBOOK,
        name: str = "handbook.md",
        *,
        document: str | None = None,
        key: str | None = None,
        **fields: str,
    ) -> Response:
        path = f"/documents/{document}/versions" if document else "/documents"
        data = {} if document else {"collection_id": str(self.collection)} | fields
        headers = self.admin.headers | ({"Idempotency-Key": key} if key else {})
        return await self.client.post(
            path, data=data, files={"file": (name, content)}, headers=headers
        )

    async def add(self, content: bytes = HANDBOOK, name: str = "handbook.md") -> str:
        response = await self.upload(content, name)
        assert response.status_code == 202, response.text
        document: str = response.json()["id"]
        return document

    async def call(self, method: str, path: str, person: Person | None = None) -> Response:
        return await self.client.request(
            method, f"/documents/{path}", headers=(person or self.admin).headers
        )

    async def get(self, document: str) -> dict[str, Any]:
        response = await self.call("GET", document)
        assert response.status_code == 200
        body: dict[str, Any] = response.json()
        return body

    async def user_reads(self, document: str) -> bytes | None:
        """What an ordinary user downloads, or None if the document is not there."""
        response = await self.call("GET", f"{document}/content", self.user)
        assert response.status_code in (200, 404)
        return response.content if response.status_code == 200 else None

    async def chunks(self, document: str) -> list[tuple[int, int]]:
        """Version number and ordinal of every stored chunk, including unreachable ones."""
        rows = await self.world.sql(
            "SELECT array_agg(ARRAY[v.version_no, c.ordinal] ORDER BY v.version_no, c.ordinal)"
            " FROM chunks c JOIN document_versions v ON v.id = c.version_id"
            " JOIN chunk_embeddings e ON e.chunk_id = c.id WHERE c.document_id = :id",
            id=UUID(document),
        )
        return [(version, ordinal) for version, ordinal in rows or []]


@pytest.fixture
async def library(client: AsyncClient, world: World) -> Library:
    tenant = await world.tenant()
    library = Library(
        client, world, await world.person(tenant, "admin"), await world.person(tenant)
    )
    library.collection = await world.collection(tenant, "organization")
    return library


# --- Uploading and processing -----------------------------------------------


async def test_upload_becomes_readable_once_processed(library: Library, worker: Worker) -> None:
    response = await library.upload(name="C:\\files\\Über uns.md")
    assert response.status_code == 202
    uploaded = response.json()
    document = uploaded["id"]
    assert uploaded["title"] == "Über uns"
    assert uploaded["active_version"] is None
    assert uploaded["latest_version"]["status"] == "queued"
    assert await library.user_reads(document) is None

    before = await library.world.epoch(library.admin.tenant_id)
    await worker.finish()
    assert await library.world.epoch(library.admin.tenant_id) > before
    ready = await library.get(document)
    assert ready["active_version"] == 1
    assert ready["latest_version"]["status"] == "active"
    assert ready["latest_version"]["chunk_count"] == 3

    seen = (await library.call("GET", document, library.user)).json()
    assert seen["latest_version"] is None, "processing details are for admins"
    download = await library.call("GET", f"{document}/content", library.user)
    assert download.content == HANDBOOK
    assert download.headers["content-disposition"].startswith("attachment;")
    assert "sandbox" in download.headers["content-security-policy"]
    assert download.headers["x-content-type-options"] == "nosniff"

    preview = (await library.call("GET", f"{document}/versions/1/preview")).json()["items"]
    refunds = preview[1]
    assert refunds["heading_path"] == ["Handbook", "Refunds"]
    assert refunds["content"] == "Refunds take 30 days."
    assert (refunds["line_start"], refunds["line_end"]) == (7, 7)


async def test_chunks_are_searchable_by_title_heading_and_meaning(
    library: Library, worker: Worker, embeddings: EmbeddingServer
) -> None:
    document = await library.add(name="staff.md")
    await worker.finish()
    for words in ("staff & refunds", "refund"):  # exact title words, and a stemmed form
        found = await library.world.sql(
            "SELECT content FROM chunks WHERE document_id = :id AND tsv @@"
            " (to_tsquery('simple', :words) || to_tsquery('english', :words))",
            id=UUID(document),
            words=words,
        )
        assert found == "Refunds take 30 days."
    nearest = await library.world.sql(
        "SELECT c.content FROM chunk_embeddings e JOIN chunks c ON c.id = e.chunk_id"
        " WHERE c.document_id = :id ORDER BY e.embedding <=> CAST(:query AS halfvec) LIMIT 1",
        id=UUID(document),
        query=str(embed("everyone gets holidays", 1024)),
    )
    assert nearest == "Everyone gets 25 days."


@pytest.mark.parametrize(
    ("name", "content", "status", "code"),
    [
        ("page.pdf", b"<html>", 415, "unsupported_file"),
        ("old.docx", b"\xd0\xcf\x11\xe0 Word 97", 415, "unsupported_file"),
        ("table.csv", b"PK\x03\x04\x00", 415, "unsupported_file"),
        ("empty.pdf", b"", 422, "empty_file"),
        ("script.md.exe", b"hello", 415, "unsupported_file"),
        ("program.txt", b"MZ\x90\x00\x03", 415, "unsupported_file"),
        ("empty.txt", b"", 422, "empty_file"),
        ("large.txt", b"a" * 2001, 413, "file_too_large"),
        ("very-large.txt", b"a" * 200_000, 413, "file_too_large"),
    ],
)
async def test_unacceptable_files_are_refused_and_not_kept(
    library: Library, app: FastAPI, name: str, content: bytes, status: int, code: str
) -> None:
    app.state.settings.max_upload_bytes = 2000
    response = await library.upload(content, name)
    assert (response.status_code, response.json()["code"]) == (status, code)
    assert await stored_files(app.state.storage, library) == set()


async def stored_files(storage: BlobStorage, library: Library) -> set[str]:
    keys: set[str] = set()
    async for page in storage.keys_before(datetime.now(UTC) + timedelta(days=1)):
        keys.update(key for key in page if key.startswith(str(library.admin.tenant_id)))
    return keys


async def test_a_refused_upload_leaves_no_file(library: Library, app: FastAPI) -> None:
    library.collection = uuid4()
    response = await library.upload()
    assert (response.status_code, response.json()["code"]) == (422, "unknown_collection")
    bad = await library.upload(access_mode="everyone")
    assert (bad.status_code, bad.json()["errors"][0]["field"]) == (422, "body.access_mode")
    assert await stored_files(app.state.storage, library) == set()


async def test_repeating_an_upload_with_the_same_key_creates_it_once(
    library: Library, app: FastAPI
) -> None:
    key = uuid4().hex
    first, second = [await library.upload(key=key) for _ in range(2)]
    assert first.json()["id"] == second.json()["id"]
    other = await library.upload(key=uuid4().hex)
    assert other.json()["id"] != first.json()["id"]

    key = uuid4().hex
    answers = await asyncio.gather(*(library.upload(key=key) for _ in range(4)))
    created = {answer.json()["id"] for answer in answers if answer.status_code == 202}
    assert len(created) == 1
    assert {answer.status_code for answer in answers} <= {202, 409}
    assert len(await stored_files(app.state.storage, library)) == 3


async def test_a_queue_outage_does_not_slow_uploads(library: Library) -> None:
    """Redis is unreachable in all of these tests."""
    await library.add()  # the first file ever stored takes seconds, whatever the queue does
    started = time.monotonic()
    await library.add()
    assert time.monotonic() - started < 1


async def test_storage_outage_is_reported(library: Library, app: FastAPI, worker: Worker) -> None:
    document = await library.add()
    await worker.finish()
    app.state.storage = BlobStorage(
        app.state.settings.model_copy(update={"s3_endpoint_url": "http://127.0.0.1:1"})
    )
    assert (await library.upload(b"other")).status_code == 503
    assert (await library.call("GET", f"{document}/content")).status_code == 503


async def test_a_file_without_text_fails_with_a_reason(library: Library, worker: Worker) -> None:
    document = await library.add(b"\n\n   \n", "blank.txt")
    await worker.finish()
    latest = (await library.get(document))["latest_version"]
    assert (latest["status"], latest["error_code"]) == ("failed", "no_text")


async def test_csv_answers_can_cite_rows(library: Library, worker: Worker) -> None:
    document = await library.add(b"City,Limit\nRome,90\nOslo,140\n", "limits.csv")
    await worker.finish()
    preview = (await library.call("GET", f"{document}/versions/1/preview")).json()["items"]
    assert [(p["content"], p["row_start"], p["row_end"], p["line_start"]) for p in preview] == [
        ("City: Rome; Limit: 90\nCity: Oslo; Limit: 140", 2, 3, None)
    ]


async def test_a_word_file_is_read_only_once(
    library: Library, worker: Worker, app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    file = word_file()
    document = await library.add(file, "travel.docx")
    await worker.finish()
    assert await library.user_reads(document) == file
    assert len(await stored_files(app.state.storage, library)) == 2, "the file and its text"

    await library.call("DELETE", document)
    await worker.finish()
    assert await library.chunks(document) == []

    async def unexpected(*_: Any) -> None:
        raise AssertionError("read again")

    with monkeypatch.context() as patch:
        patch.setattr(pipeline, "read_file", unexpected)
        await library.call("POST", f"{document}/restore")
        await worker.skip_waiting()
        await worker.finish()
    assert len(await library.chunks(document)) == 2

    app.state.settings.deleted_retention_days = 0
    await library.call("DELETE", document)
    await worker.finish()
    assert await stored_files(app.state.storage, library) == set()


async def test_a_parser_outage_is_retried_then_reported(library: Library, worker: Worker) -> None:
    working = worker.settings
    worker.settings = working.model_copy(update={"parser_url": "http://127.0.0.1:9"})
    document = await library.add()
    for _ in range(jobs.MAX_ATTEMPTS):
        await worker.skip_waiting()
        await worker.finish()
    latest = (await library.get(document))["latest_version"]
    assert (latest["status"], latest["error_code"]) == ("failed", "parser_unavailable")

    worker.settings = working
    await library.call("POST", f"{document}/versions/1/retry")
    await worker.finish()
    assert await library.user_reads(document) == HANDBOOK


async def test_a_slow_file_keeps_its_job_and_stops_when_deleted(
    library: Library, worker: Worker, monkeypatch: pytest.MonkeyPatch
) -> None:
    document = await library.add()
    started, stopped = asyncio.Event(), asyncio.Event()

    async def endless(*_: Any) -> None:
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()

    monkeypatch.setattr(jobs, "RENEW_SECONDS", 0.05)
    monkeypatch.setattr(pipeline, "read_file", endless)
    lease = "SELECT max(lease_expires_at) FROM jobs WHERE status = 'running'"
    async with asyncio.timeout(20), asyncio.TaskGroup() as tasks:
        tasks.create_task(worker.finish())
        await started.wait()
        first = await library.world.sql(lease)
        while await library.world.sql(lease) == first:  # noqa: ASYNC110
            await asyncio.sleep(0.02)
        assert not stopped.is_set()
        await library.call("DELETE", document)
    assert stopped.is_set()


# --- Replacing --------------------------------------------------------------


async def test_the_old_version_serves_until_the_new_one_is_ready(
    library: Library, worker: Worker
) -> None:
    document = await library.add()
    await worker.finish()
    same = await library.upload(document=document)
    assert (same.status_code, same.json()["code"]) == (409, "identical_content")

    assert (await library.upload(b"# New", document=document)).status_code == 202
    assert await library.user_reads(document) == HANDBOOK
    await worker.step()  # processing, but not yet the cleanup
    assert await library.user_reads(document) == b"# New"
    await worker.finish()
    assert await library.chunks(document) == [(2, 0)], "chunks of version 1 are gone"

    old = await library.call("GET", f"{document}/content?version=1")
    assert old.content == HANDBOOK
    refused = await library.call("GET", f"{document}/content?version=1", library.user)
    assert refused.status_code == 403


async def test_a_failed_update_leaves_the_old_version_serving(
    library: Library, worker: Worker
) -> None:
    document = await library.add()
    await worker.finish()
    await library.upload(b"   \n", document=document)
    await worker.finish()
    after = await library.get(document)
    assert (after["active_version"], after["latest_version"]["status"]) == (1, "failed")
    assert await library.user_reads(document) == HANDBOOK
    assert len(await library.chunks(document)) == 3


async def test_an_older_version_that_finishes_late_does_not_win(
    library: Library, worker: Worker
) -> None:
    document = await library.add()
    await library.upload(b"# Newer", document=document)
    await library.world.sql(
        "UPDATE jobs SET run_after = now() + interval '1 hour' WHERE target_id ="
        " (SELECT id FROM document_versions WHERE document_id = :id AND version_no = 1)",
        id=UUID(document),
    )
    await worker.finish()
    assert await library.user_reads(document) == b"# Newer"
    await worker.skip_waiting()
    await worker.finish()
    assert await library.user_reads(document) == b"# Newer"
    assert await library.chunks(document) == [(2, 0)]


async def test_old_versions_can_be_restored_until_their_file_is_removed(
    library: Library, worker: Worker, app: FastAPI
) -> None:
    worker.settings = worker.settings.model_copy(update={"kept_versions": 1})
    document = await library.add(b"one")
    for content in (b"two", b"three"):
        await library.upload(content, document=document)
        await worker.finish()

    gone = await library.call("POST", f"{document}/versions/1/restore")
    assert (gone.status_code, gone.json()["code"]) == (409, "file_removed")
    assert (await library.call("GET", f"{document}/content?version=1")).status_code == 409
    active = await library.call("POST", f"{document}/versions/3/restore")
    assert (active.status_code, active.json()["code"]) == (409, "already_active")
    assert len(await stored_files(app.state.storage, library)) == 2

    assert (await library.call("POST", f"{document}/versions/2/restore")).status_code == 202
    await worker.finish()
    assert (await library.get(document))["active_version"] == 4
    assert await library.user_reads(document) == b"two"


# --- Failures and crashes ---------------------------------------------------


async def test_an_embedding_outage_is_retried_then_reported(
    library: Library, worker: Worker, embeddings: EmbeddingServer
) -> None:
    document = await library.add()
    embeddings.failing = True
    assert await worker.step()
    assert not await worker.step(), "it waits before trying again"
    for _ in range(jobs.MAX_ATTEMPTS - 1):
        await worker.skip_waiting()
        await worker.finish()
    latest = (await library.get(document))["latest_version"]
    assert (latest["status"], latest["error_code"]) == ("failed", "embedding_unavailable")
    assert await library.chunks(document) == []

    embeddings.failing = False
    assert (await library.call("POST", f"{document}/versions/1/retry")).status_code == 202
    again = await library.call("POST", f"{document}/versions/1/retry")
    assert (again.status_code, again.json()["code"]) == (409, "not_failed")
    await worker.finish()
    assert await library.user_reads(document) == HANDBOOK


async def test_vectors_of_the_wrong_size_are_never_stored(
    library: Library, worker: Worker, embeddings: EmbeddingServer
) -> None:
    document = await library.add()
    embeddings.dimensions = 768
    await worker.finish()
    assert await library.chunks(document) == []
    assert (await library.get(document))["active_version"] is None


class Killed(BaseException):
    """Like a killed process: nothing gets the chance to clean up or report."""


@pytest.mark.parametrize("stage", ["read_file", "chunk", "_save", "_activate"])
@pytest.mark.parametrize("moment", ["before", "after"])
async def test_a_killed_worker_loses_and_repeats_nothing(
    library: Library,
    worker: Worker,
    monkeypatch: pytest.MonkeyPatch,
    stage: str,
    moment: str,
) -> None:
    document = await library.add()
    await worker.finish()
    await library.upload(HANDBOOK + b"\n## More\n\nText.\n", document=document)

    original = getattr(pipeline, stage)

    async def killed_async(*args: Any, **kwargs: Any) -> None:
        if moment == "after":
            await original(*args, **kwargs)
        raise Killed

    def killed(*args: Any, **kwargs: Any) -> None:
        raise Killed

    with monkeypatch.context() as patch:
        patch.setattr(pipeline, stage, killed if stage == "chunk" else killed_async)
        with pytest.raises(Killed):
            await worker.step()

    finished = (stage, moment) == ("_activate", "after")
    assert (await library.get(document))["active_version"] == (2 if finished else 1)
    if not finished:
        assert not await worker.step(), "another worker must wait for the lease"
        await worker.skip_waiting()
    await worker.finish()
    assert (await library.get(document))["active_version"] == 2
    assert await library.chunks(document) == [(2, 0), (2, 1), (2, 2), (2, 3)]


async def test_a_job_that_keeps_killing_workers_is_given_up(
    library: Library, worker: Worker, monkeypatch: pytest.MonkeyPatch
) -> None:
    document = await library.add()

    async def killed(*_: Any) -> None:
        raise Killed

    monkeypatch.setattr(pipeline, "read_file", killed)
    for _ in range(jobs.MAX_ATTEMPTS):
        with pytest.raises(Killed):
            await worker.step()
        await worker.skip_waiting()
    await worker.finish()
    latest = (await library.get(document))["latest_version"]
    assert (latest["status"], latest["error_code"]) == ("failed", "processing_failed")


async def test_a_slow_worker_cannot_write_after_losing_its_job(
    library: Library, worker: Worker, monkeypatch: pytest.MonkeyPatch
) -> None:
    document = await library.add()
    embed = Embedder.embed
    interrupted = False

    async def slow(self: Embedder, texts: list[str]) -> list[list[float]]:
        nonlocal interrupted
        if not interrupted:
            interrupted = True
            await worker.skip_waiting()
            await worker.finish()  # another worker does the whole job meanwhile
        return await embed(self, texts)

    monkeypatch.setattr(Embedder, "embed", slow)
    await worker.finish()
    assert interrupted
    assert (await library.get(document))["active_version"] == 1
    assert await library.chunks(document) == [(1, 0), (1, 1), (1, 2)]


async def test_a_slow_worker_cannot_write_while_another_has_its_job(
    library: Library,
    worker: Worker,
    worker_database: Database,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    document = await library.add()
    embed = Embedder.embed

    async def slow(self: Embedder, texts: list[str]) -> list[list[float]]:
        await worker.skip_waiting()
        assert await jobs.claim_next(worker_database) is not None
        return await embed(self, texts)

    with monkeypatch.context() as patch:
        patch.setattr(Embedder, "embed", slow)
        await worker.step()
    assert await library.chunks(document) == []
    assert (await library.get(document))["active_version"] is None
    await worker.skip_waiting()
    await worker.finish()
    assert await library.chunks(document) == [(1, 0), (1, 1), (1, 2)]


async def test_a_job_is_given_to_one_worker_only(
    library: Library, worker: Worker, worker_database: Database
) -> None:
    await library.add()
    claims = await asyncio.gather(*(jobs.claim_next(worker_database) for _ in range(5)))
    assert sum(claim is not None for claim in claims) == 1


# --- Deleting ---------------------------------------------------------------


async def test_deleting_hides_at_once_then_removes_chunks(
    library: Library, worker: Worker, app: FastAPI
) -> None:
    document = await library.add()
    await worker.finish()
    before = await library.world.epoch(library.admin.tenant_id)
    assert (await library.call("DELETE", document)).status_code == 204
    assert await library.world.epoch(library.admin.tenant_id) > before
    for person in (library.admin, library.user):
        for path in ("", "/content"):
            assert (await library.call("GET", document + path, person)).status_code == 404
    listing = await library.client.get("/documents?deleted=true", headers=library.admin.headers)
    deleted = listing.json()["items"]
    assert [item["id"] for item in deleted] == [document]

    await worker.finish()
    assert await library.chunks(document) == []
    assert len(await stored_files(app.state.storage, library)) == 1, "it can still be restored"

    assert (await library.call("POST", f"{document}/restore")).status_code == 202
    assert await library.user_reads(document) is None, "not until it is processed again"
    await worker.skip_waiting()
    await worker.finish()
    assert await library.user_reads(document) == HANDBOOK
    assert len(await library.chunks(document)) == 3
    assert await library.world.actions(library.admin.tenant_id) == [
        "document.uploaded",
        "document.deleted",
        "document.restored",
    ]


async def test_restoring_brings_back_the_version_that_was_active(
    library: Library, worker: Worker
) -> None:
    document = await library.add(b"one")
    await library.upload(b"two", document=document)
    await worker.finish()
    await library.upload(b"  \n", document=document)  # fails
    await worker.finish()
    await library.call("DELETE", document)
    await worker.finish()
    await library.call("POST", f"{document}/restore")
    await worker.finish()
    assert await library.user_reads(document) == b"two"


async def test_deleting_during_processing_stops_it(
    library: Library, worker: Worker, monkeypatch: pytest.MonkeyPatch
) -> None:
    document = await library.add()
    embed = Embedder.embed
    calls = 0

    async def deleted_meanwhile(self: Embedder, texts: list[str]) -> list[list[float]]:
        nonlocal calls
        calls += 1
        await library.call("DELETE", document)
        return await embed(self, texts)

    monkeypatch.setattr(Embedder, "embed", deleted_meanwhile)
    await worker.finish()
    assert calls == 1, "the second half was never sent"
    assert (await library.call("GET", document)).status_code == 404
    assert await library.chunks(document) == []


async def test_erasing_removes_every_trace(library: Library, worker: Worker, app: FastAPI) -> None:
    app.state.settings.deleted_retention_days = 0
    document = await library.add(b"one")
    await worker.finish()
    await library.upload(b"two", document=document)
    await worker.finish()
    await library.call("DELETE", document)
    await worker.finish()
    assert await stored_files(app.state.storage, library) == set()
    for table in ("documents", "document_versions", "chunks"):
        left = await library.world.sql(
            f"SELECT count(*) FROM {table} WHERE tenant_id = :t",  # noqa: S608
            t=library.admin.tenant_id,
        )
        assert left == 0
    assert (await library.call("POST", f"{document}/restore")).status_code == 404


# --- Housekeeping -----------------------------------------------------------


async def test_only_old_files_without_a_version_are_removed(
    library: Library,
    worker: Worker,
    worker_database: Database,
    app: FastAPI,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    storage: BlobStorage = app.state.storage
    await library.add(word_file(), "travel.docx")
    await worker.finish()
    known = await stored_files(storage, library)
    assert len(known) == 2, "the file and the text read from it"
    orphan = f"{library.admin.tenant_id}/{uuid4().hex}"
    await storage.save(orphan, io.BytesIO(b"x"))
    await cleanup.delete_orphaned_files(worker_database, storage)
    assert await stored_files(storage, library) == known | {orphan}, "it may be an upload"

    monkeypatch.setattr(cleanup, "_ORPHAN_AGE", timedelta(seconds=-5))
    await cleanup.delete_orphaned_files(worker_database, storage)
    assert await stored_files(storage, library) == known


async def test_expired_rows_are_removed_and_others_kept(
    world: World, worker_database: Database
) -> None:
    tenant = await world.tenant()
    old, current = await world.person(tenant), await world.person(tenant)
    await world.sql(
        "UPDATE sessions SET expires_at = now() - interval '1 day' WHERE id = :id",
        id=old.session_id,
    )
    await world.sql(
        "INSERT INTO refresh_tokens (token_hash, tenant_id, session_id)"
        " VALUES (sha256(uuid_send(:s)), :t, :s)",
        t=tenant,
        s=old.session_id,
    )
    for days in (1, 500):
        await world.sql(
            "INSERT INTO audit_events (tenant_id, action, created_at)"
            " VALUES (:t, :action, now() - make_interval(days => :days))",
            t=tenant,
            action=f"{days} days old",
            days=days,
        )
    await cleanup.delete_expired_rows(worker_database)
    sessions = await world.sql("SELECT array_agg(id) FROM sessions WHERE tenant_id = :t", t=tenant)
    assert sessions == [current.session_id]
    tokens = "SELECT count(*) FROM refresh_tokens WHERE tenant_id = :t"
    assert await world.sql(tokens, t=tenant) == 0
    assert await world.actions(tenant) == ["1 days old"]
