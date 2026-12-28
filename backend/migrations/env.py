"""Runs migrations as the database owner, a role the services never use."""

import asyncio

from alembic import context
from sqlalchemy import Connection, text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from documind.core.settings import MigrationSettings

# Arbitrary constant. Makes concurrent deployments take turns.
MIGRATION_LOCK_ID = 7203145


def run(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=None)
    with context.begin_transaction():
        connection.execute(text(f"SELECT pg_advisory_xact_lock({MIGRATION_LOCK_ID})"))
        context.run_migrations()


async def main() -> None:
    url = MigrationSettings().migration_database_url.get_secret_value()  # type: ignore[call-arg]
    engine = create_async_engine(url, poolclass=NullPool)
    async with engine.connect() as connection:
        await connection.run_sync(run)
    await engine.dispose()


if context.is_offline_mode():
    raise SystemExit("Offline migrations are not supported")
asyncio.run(main())
