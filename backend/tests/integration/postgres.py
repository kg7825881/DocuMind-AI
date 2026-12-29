"""A real PostgreSQL, set up by the same script and migrations as production."""

import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from pydantic import SecretStr
from testcontainers.community.postgres import PostgresContainer

from documind.core.settings import Settings
from documind.db.database import Database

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


@contextmanager
def start_postgres() -> Iterator[DatabaseUrls]:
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
