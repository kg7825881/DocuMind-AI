"""Database connections, and the organization context row-level security needs."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from documind.core.settings import Settings


async def _set_context(session: AsyncSession, name: str, value: str) -> None:
    # "true" limits the setting to this transaction, so a pooled connection never
    # carries one person's identity into another request.
    await session.execute(
        text("SELECT set_config(:name, :value, true)"), {"name": f"app.{name}", "value": value}
    )


async def set_current_user(session: AsyncSession, user_id: UUID) -> None:
    """Act as this person for the rest of the transaction. Call only once verified."""
    await _set_context(session, "user_id", str(user_id))


class Database:
    def __init__(self, settings: Settings) -> None:
        self._engine = create_async_engine(
            settings.database_url.get_secret_value(),
            pool_size=settings.database_pool_size,
            max_overflow=settings.database_max_overflow,
            # Replaces connections that died while idle, such as after a restart.
            pool_pre_ping=True,
            # Keeps query values, which may be user content, out of error messages.
            hide_parameters=True,
            connect_args={
                "timeout": settings.database_connect_timeout_seconds,
                "server_settings": {
                    "application_name": "documind",
                    "statement_timeout": str(settings.database_statement_timeout_ms),
                },
            },
        )
        self._sessions = async_sessionmaker(self._engine, expire_on_commit=False)

    @asynccontextmanager
    async def tenant_session(
        self, tenant_id: UUID, user_id: UUID | None = None
    ) -> AsyncIterator[AsyncSession]:
        """One transaction that can see only this organization's rows.

        ``user_id`` additionally allows that person to change their own account.
        """
        async with self._sessions.begin() as session:
            await _set_context(session, "tenant_id", str(tenant_id))
            if user_id is not None:
                await set_current_user(session, user_id)
            yield session

    @asynccontextmanager
    async def login_session(self, email: str) -> AsyncIterator[AsyncSession]:
        """One transaction with no organization that can see only this email's account."""
        async with self._sessions.begin() as session:
            await _set_context(session, "login_email", email)
            yield session

    @asynccontextmanager
    async def session_without_tenant(self) -> AsyncIterator[AsyncSession]:
        """One transaction with no organization: protected tables appear empty."""
        async with self._sessions.begin() as session:
            yield session

    async def ping(self, timeout_seconds: float) -> None:
        """Raise if PostgreSQL does not answer in time."""
        async with asyncio.timeout(timeout_seconds):
            async with self._engine.connect() as connection:
                await connection.execute(text("SELECT 1"))

    async def close(self) -> None:
        await self._engine.dispose()
