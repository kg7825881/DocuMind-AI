"""Who is calling. Every endpoint declares ``Member`` or ``Admin``, or is on the
short public list in ``tests/integration/test_permissions.py``.
"""

import ipaddress
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

import structlog
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from documind.core.errors import ForbiddenError, UnauthorizedError
from documind.core.settings import ApiSettings
from documind.db.database import Database
from documind.modules.access import Reader
from documind.modules.audit import Actor
from documind.modules.identity.sessions import Principal, SessionService, load_principal
from documind.modules.identity.tokens import read_access_token

_bearer = HTTPBearer(auto_error=False, description="The access token from /auth/login")


@dataclass(frozen=True)
class Caller:
    """A verified person and a transaction limited to their organization.

    The permission check and the work share that transaction.
    """

    principal: Principal
    actor: Actor
    db: AsyncSession

    @property
    def reader(self) -> Reader:
        return Reader(
            self.principal.user_id, self.principal.tenant_id, is_admin=self.principal.is_admin
        )


def client_ip(request: Request) -> str | None:
    try:
        return str(ipaddress.ip_address(request.client.host)) if request.client else None
    except ValueError:
        return None


Credentials = Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]


@asynccontextmanager
async def _verified(
    request: Request, credentials: HTTPAuthorizationCredentials | None
) -> AsyncIterator[Caller]:
    if credentials is None:
        raise UnauthorizedError
    settings: ApiSettings = request.app.state.settings
    database: Database = request.app.state.database
    claims = read_access_token(credentials.credentials, settings)
    async with database.tenant_session(claims.tenant_id, claims.user_id) as db:
        principal = await load_principal(db, claims)
        structlog.contextvars.bind_contextvars(
            user_id=str(principal.user_id), tenant_id=str(principal.tenant_id)
        )
        actor = Actor(principal.tenant_id, principal.user_id, client_ip(request))
        yield Caller(principal, actor, db)


async def _member(request: Request, credentials: Credentials) -> AsyncIterator[Caller]:
    async with _verified(request, credentials) as caller:
        yield caller


# "function" scope commits before the response is sent. Otherwise a client could be
# told that something succeeded when the commit then failed.
Member = Annotated[Caller, Depends(_member, scope="function")]


async def _admin(caller: Member) -> Caller:
    if not caller.principal.is_admin:
        raise ForbiddenError
    return caller


Admin = Annotated[Caller, Depends(_admin, scope="function")]


class AdminUpload:
    """An admin sending a file, which can take minutes.

    The caller is verified before any of the file is read, and again in each
    transaction. No database connection is held while the file arrives.
    """

    def __init__(self, request: Request, credentials: HTTPAuthorizationCredentials | None) -> None:
        self._request = request
        self._credentials = credentials
        self.tenant_id: UUID

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[Caller]:
        async with _verified(self._request, self._credentials) as caller:
            yield await _admin(caller)


async def _admin_upload(request: Request, credentials: Credentials) -> AdminUpload:
    upload = AdminUpload(request, credentials)
    async with upload.transaction() as caller:
        upload.tenant_id = caller.actor.tenant_id
    return upload


Uploader = Annotated[AdminUpload, Depends(_admin_upload)]


def _session_service(request: Request) -> SessionService:
    service: SessionService = request.app.state.sessions
    return service


Sessions = Annotated[SessionService, Depends(_session_service)]


def require_same_origin(request: Request) -> None:
    """Refuse cookie requests that another website made the browser send.

    Browsers always include Origin on such requests. Other clients may omit it, and
    they carry no cookie that they did not add themselves.
    """
    origin = request.headers.get("origin")
    settings: ApiSettings = request.app.state.settings
    if origin is not None and origin not in settings.allowed_origins:
        raise ForbiddenError("Requests from this website are not allowed", code="wrong_origin")
