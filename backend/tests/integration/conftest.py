import subprocess
import sys
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from testcontainers.community.postgres import PostgresContainer

from documind.api.app import create_app
from documind.core.settings import ApiSettings, Settings
from documind.db.database import Database
from tests.integration.world import World

BACKEND = Path(__file__).parents[2]
BOOTSTRAP = BACKEND.parent / "infra/postgres/bootstrap.sh"
IMAGE = "pgvector/pgvector:0.8.7-pg18"


@dataclass(frozen=True)
class DatabaseUrls:
    owner: str
    api: str
    worker: str


def alembic(owner_url: str, *arguments: str) -> None:
    subprocess.run(  # noqa: S603
        [sys.executable, "-m", "alembic", *arguments],
        cwd=BACKEND,
        env={"DOCUMIND_MIGRATION_DATABASE_URL": owner_url},
        check=True,
    )


@pytest.fixture(scope="session")
def database_urls() -> Iterator[DatabaseUrls]:
    """A real PostgreSQL, set up by the same script and migrations as production."""
    container = PostgresContainer(IMAGE, username="postgres", password="test", dbname="documind")
    container.with_volume_mapping(str(BOOTSTRAP), "/docker-entrypoint-initdb.d/bootstrap.sh", "ro")
    for role in ("OWNER", "API", "WORKER"):
        container.with_env(f"DOCUMIND_{role}_PASSWORD", "test")
    with container:
        address = f"{container.get_container_host_ip()}:{container.get_exposed_port(5432)}"
        urls = DatabaseUrls(
            **{
                role: f"postgresql+asyncpg://documind_{role}:test@{address}/documind"
                for role in ("owner", "api", "worker")
            }
        )
        alembic(urls.owner, "upgrade", "head")
        yield urls


def connect(settings: Settings, url: str, **overrides: object) -> Database:
    return Database(settings.model_copy(update={"database_url": SecretStr(url), **overrides}))


@pytest.fixture
async def owner(settings: ApiSettings, database_urls: DatabaseUrls) -> AsyncIterator[Database]:
    """Bypasses row-level security, to arrange data and inspect results."""
    database = connect(settings, database_urls.owner)
    yield database
    await database.close()


@pytest.fixture
async def app(settings: ApiSettings, database_urls: DatabaseUrls) -> AsyncIterator[FastAPI]:
    """The real API, connected with the same limited role as in production."""
    app = create_app(settings.model_copy(update={"database_url": SecretStr(database_urls.api)}))
    yield app
    await app.state.database.close()


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    # https, or the client would refuse to return a Secure cookie.
    async with AsyncClient(transport=ASGITransport(app), base_url="https://test/api/v1") as client:
        yield client


@pytest.fixture
def world(owner: Database, settings: ApiSettings) -> World:
    return World(owner, settings)
