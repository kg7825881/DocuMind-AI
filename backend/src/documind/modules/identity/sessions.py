"""Login sessions: starting, continuing, checking and ending them."""

import hashlib
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

import structlog
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from documind.core.errors import InvalidInputError, TooManyAttemptsError, UnauthorizedError
from documind.core.settings import ApiSettings
from documind.db.database import Database, set_current_user
from documind.db.models import Membership, RefreshToken, Role, Session, User
from documind.modules import audit
from documind.modules.audit import Actor
from documind.modules.identity.passwords import verify_password
from documind.modules.identity.tokens import AccessClaims, OpaqueToken, create_access_token
from documind.providers.rate_limit import RateLimiter

logger = structlog.get_logger(__name__)

# Two tabs may refresh together with the same token. Within this window the second
# gets an access token but no new refresh token, so a chain never forks.
REUSE_GRACE = timedelta(seconds=10)


@dataclass(frozen=True)
class Principal:
    """A verified caller. Built from the database on every request."""

    user_id: UUID
    tenant_id: UUID
    session_id: UUID
    role: Role

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"


@dataclass(frozen=True)
class SessionTokens:
    access_token: str
    refresh_token: str | None


class SessionService:
    def __init__(self, database: Database, settings: ApiSettings, limiter: RateLimiter) -> None:
        self._database = database
        self._settings = settings
        self._limiter = limiter

    async def login(
        self, email: str, password: str, *, ip: str | None, user_agent: str | None
    ) -> SessionTokens:
        await self._count_attempt(f"login-ip:{ip}", self._settings.login_attempts_per_ip)
        # Applies equally to unknown emails, so it does not reveal who has an account.
        account_key = _account_key(email)
        await self._count_attempt(account_key, self._settings.login_attempts_per_account)

        async with self._database.login_session(email) as db:
            account = (
                await db.execute(select(User.id, User.password_hash).where(User.email == email))
            ).one_or_none()
        # Hashing takes a while, so no connection is held during it.
        if not await verify_password(password, account.password_hash if account else None):
            logger.warning("login_failed", user_id=str(account.id) if account else None)
            raise _wrong_credentials()
        assert account is not None  # noqa: S101 - verify_password is false without a hash

        async with self._database.session_without_tenant() as db:
            await set_current_user(db, account.id)
            tenant_id = await db.scalar(
                select(Membership.tenant_id).where(
                    Membership.user_id == account.id, Membership.is_active
                )
            )
        if tenant_id is None:
            logger.warning("login_failed", user_id=str(account.id))
            raise _wrong_credentials()

        async with self._database.tenant_session(tenant_id, account.id) as db:
            session = Session(
                tenant_id=tenant_id,
                user_id=account.id,
                user_agent=user_agent[:300] if user_agent else None,
                expires_at=func.now() + timedelta(days=self._settings.session_idle_days),
            )
            db.add(session)
            await db.flush()
            refresh_token = _add_refresh_token(db, session)
            audit.record(
                db, Actor(tenant_id, account.id, ip), "session.started", ("session", session.id)
            )
            claims = AccessClaims(account.id, tenant_id, session.id)
        await self._limiter.clear(account_key)
        return SessionTokens(create_access_token(claims, self._settings), refresh_token)

    async def refresh(self, cookie: str | None, *, ip: str | None) -> SessionTokens:
        token = OpaqueToken.parse(cookie) if cookie else None
        if token is None:
            raise UnauthorizedError
        async with self._database.tenant_session(token.tenant_id) as db:
            tokens = await self._rotate(db, token, ip)
        # Raised only after committing, because detecting reuse revokes the session.
        if tokens is None:
            raise UnauthorizedError
        return tokens

    async def _rotate(
        self, db: AsyncSession, token: OpaqueToken, ip: str | None
    ) -> SessionTokens | None:
        # Locking the session makes simultaneous refreshes take turns. The token is
        # read afterwards, so the second one sees that the first has used it.
        session = await db.scalar(
            select(Session)
            .join(RefreshToken, RefreshToken.session_id == Session.id)
            .join(
                Membership,
                (Membership.tenant_id == Session.tenant_id)
                & (Membership.user_id == Session.user_id),
            )
            .where(
                RefreshToken.token_hash == token.hash,
                Session.revoked_at.is_(None),
                Session.expires_at > func.now(),
                Membership.is_active,
            )
            .with_for_update(of=Session)
        )
        if session is None:
            return None
        claims = AccessClaims(session.user_id, session.tenant_id, session.id)
        access_token = create_access_token(claims, self._settings)

        first_use = await db.scalar(
            update(RefreshToken)
            .where(RefreshToken.token_hash == token.hash, RefreshToken.used_at.is_(None))
            .values(used_at=func.now())
            .returning(RefreshToken.token_hash)
        )
        if first_use is not None:
            session.expires_at = func.least(
                func.now() + timedelta(days=self._settings.session_idle_days),
                Session.created_at + timedelta(days=self._settings.session_max_days),
            )
            return SessionTokens(access_token, _add_refresh_token(db, session))

        recently_used = await db.scalar(
            select(RefreshToken.used_at > func.clock_timestamp() - REUSE_GRACE).where(
                RefreshToken.token_hash == token.hash
            )
        )
        if recently_used:
            return SessionTokens(access_token, None)

        # An old token came back: either the owner's copy or a thief's. End both.
        await revoke_sessions(db, session.user_id, only=session.id)
        audit.record(
            db,
            Actor(session.tenant_id, session.user_id, ip),
            "session.token_reuse_detected",
            ("session", session.id),
        )
        logger.warning("refresh_token_reused", user_id=str(session.user_id))
        return None

    async def logout(self, cookie: str | None) -> None:
        """End the session behind this cookie. An unknown cookie is already logged out."""
        token = OpaqueToken.parse(cookie) if cookie else None
        if token is None:
            return
        async with self._database.tenant_session(token.tenant_id) as db:
            await db.execute(
                update(Session)
                .where(
                    Session.id
                    == select(RefreshToken.session_id)
                    .where(RefreshToken.token_hash == token.hash)
                    .scalar_subquery(),
                    Session.revoked_at.is_(None),
                )
                .values(revoked_at=func.now())
            )

    async def confirm_password(self, db: AsyncSession, user_id: UUID, password: str) -> User:
        """Check the caller's current password, with the same limit as logging in."""
        user = (await db.scalars(select(User).where(User.id == user_id))).one()
        key = _account_key(user.email)
        await self._count_attempt(key, self._settings.login_attempts_per_account)
        if not await verify_password(password, user.password_hash):
            # Not 401, which tells a browser client that its session has ended.
            raise InvalidInputError("Your current password is incorrect", code="wrong_password")
        await self._limiter.clear(key)
        return user

    async def _count_attempt(self, key: str, limit: int) -> None:
        wait = await self._limiter.hit(
            key, limit=limit, window_seconds=self._settings.login_window_seconds
        )
        if wait is not None:
            raise TooManyAttemptsError(wait)


async def load_principal(db: AsyncSession, claims: AccessClaims) -> Principal:
    """Check that the session, membership and role still hold, right now."""
    role = await db.scalar(
        select(Membership.role)
        .join(
            Session,
            (Session.tenant_id == Membership.tenant_id) & (Session.user_id == Membership.user_id),
        )
        .where(
            Session.id == claims.session_id,
            Session.user_id == claims.user_id,
            Session.tenant_id == claims.tenant_id,
            Session.revoked_at.is_(None),
            Session.expires_at > func.now(),
            Membership.is_active,
        )
    )
    if role is None:
        raise UnauthorizedError
    return Principal(claims.user_id, claims.tenant_id, claims.session_id, role)


async def revoke_sessions(
    db: AsyncSession, user_id: UUID, *, only: UUID | None = None, keep: UUID | None = None
) -> None:
    statement = update(Session).where(Session.user_id == user_id, Session.revoked_at.is_(None))
    if only is not None:
        statement = statement.where(Session.id == only)
    if keep is not None:
        statement = statement.where(Session.id != keep)
    await db.execute(statement.values(revoked_at=func.now()))


def _add_refresh_token(db: AsyncSession, session: Session) -> str:
    token = OpaqueToken.generate(session.tenant_id)
    db.add(RefreshToken(token_hash=token.hash, tenant_id=session.tenant_id, session_id=session.id))
    return token.value


def _account_key(email: str) -> str:
    # Hashed so that Redis holds no email addresses.
    return f"login-account:{hashlib.sha256(email.lower().encode()).hexdigest()}"


def _wrong_credentials() -> UnauthorizedError:
    return UnauthorizedError("The email or password is incorrect", code="invalid_credentials")
