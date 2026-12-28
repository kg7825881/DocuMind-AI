"""Operator actions that no API user can perform. They run as the database owner."""

import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from documind.core.errors import ConflictError, NotFoundError
from documind.core.settings import MigrationSettings
from documind.db.models import Membership, Tenant, User
from documind.modules.audit import Actor
from documind.modules.identity import accounts
from documind.modules.identity.tokens import OpaqueToken


@asynccontextmanager
async def owner_session(settings: MigrationSettings) -> AsyncIterator[AsyncSession]:
    engine = create_async_engine(
        settings.migration_database_url.get_secret_value(),
        poolclass=NullPool,
        hide_parameters=True,
    )
    try:
        async with AsyncSession(engine, expire_on_commit=False) as db, db.begin():
            yield db
    finally:
        await engine.dispose()


async def create_organization(db: AsyncSession, name: str, admin_email: str) -> OpaqueToken:
    """Create an organization and a link for its first admin."""
    tenant = Tenant(name=name, slug=re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-"))
    db.add(tenant)
    try:
        await db.flush()
    except IntegrityError as error:
        raise ConflictError("The name is already taken or has no letters or digits") from error
    _, token = await accounts.invite(db, Actor(tenant.id, None), admin_email, "admin")
    return token


async def create_reset_link(db: AsyncSession, email: str) -> OpaqueToken:
    """For an admin who is locked out with no other admin to help."""
    found = (
        await db.execute(
            select(Membership.tenant_id, User.id)
            .join(User, User.id == Membership.user_id)
            .where(User.email == email)
        )
    ).one_or_none()
    if found is None:
        raise NotFoundError("No account has this email")
    tenant_id, user_id = found
    _, token = await accounts.create_password_reset(db, Actor(tenant_id, None), user_id)
    return token
