"""Drives documents through the real API and worker code, one step at a time."""

from dataclasses import dataclass
from typing import Any
from uuid import UUID

from httpx import AsyncClient, Response

from documind.core.settings import Settings
from documind.modules.ingestion import runner
from tests.integration.world import Person, World

HANDBOOK = b"""# Handbook

Welcome to Acme.

## Refunds

Refunds take 30 days.

## Holidays

Everyone gets 25 days.
"""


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
