"""People in an organization, and the one-time links that let them in."""

from datetime import timedelta
from typing import Literal
from uuid import UUID

from sqlalchemy import Row, Select, Uuid, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from documind.core.errors import AppError, ConflictError, InvalidInputError, NotFoundError
from documind.db.database import Database, set_current_user
from documind.db.models import Invite, Membership, Role, User
from documind.modules import audit
from documind.modules.access import bump_knowledge_epoch
from documind.modules.audit import Actor
from documind.modules.identity.passwords import check_strength, hash_password
from documind.modules.identity.sessions import revoke_sessions
from documind.modules.identity.tokens import OpaqueToken

JOIN_LINK_LIFETIME = timedelta(days=7)
RESET_LINK_LIFETIME = timedelta(hours=24)


def members(tenant_id: UUID, search: str | None = None) -> Select[UUID, str, str, Role, bool]:
    statement = (
        select(User.id, User.email, User.display_name, Membership.role, Membership.is_active)
        .join(Membership, Membership.user_id == User.id)
        .where(Membership.tenant_id == tenant_id)
    )
    if search:
        statement = statement.where(
            or_(
                User.email.icontains(search, autoescape=True),
                User.display_name.icontains(search, autoescape=True),
            )
        )
    return statement


async def get_member(
    db: AsyncSession, tenant_id: UUID, user_id: UUID
) -> Row[UUID, str, str, Role, bool]:
    member = (await db.execute(members(tenant_id).where(User.id == user_id))).one_or_none()
    if member is None:
        raise NotFoundError
    return member


async def update_member(
    db: AsyncSession,
    actor: Actor,
    user_id: UUID,
    *,
    role: Role | None = None,
    is_active: bool | None = None,
) -> Row[UUID, str, str, Role, bool]:
    # Also locks the organization's row, so two admins removing each other at the
    # same moment take turns and the second one is refused.
    await bump_knowledge_epoch(db, actor.tenant_id)
    membership = await db.scalar(
        select(Membership).where(
            Membership.tenant_id == actor.tenant_id, Membership.user_id == user_id
        )
    )
    if membership is None:
        raise NotFoundError

    changes: dict[str, object] = {}
    if role is not None and role != membership.role:
        membership.role = changes["role"] = role
    if is_active is not None and is_active != membership.is_active:
        membership.is_active = changes["is_active"] = is_active
    if changes:
        await db.flush()
        await _require_an_active_admin(db, actor.tenant_id)
        if not membership.is_active:
            await revoke_sessions(db, user_id)
            await _expire_links(db, actor.tenant_id, "reset", user_id=user_id)
        audit.record(db, actor, "user.updated", ("user", user_id), **changes)
    return await get_member(db, actor.tenant_id, user_id)


async def _require_an_active_admin(db: AsyncSession, tenant_id: UUID) -> None:
    remaining = await db.scalar(
        select(Membership.user_id)
        .where(Membership.tenant_id == tenant_id, Membership.role == "admin", Membership.is_active)
        .limit(1)
    )
    if remaining is None:
        raise ConflictError("An organization needs at least one active admin", code="last_admin")


# --- One-time links ---------------------------------------------------------


async def invite(
    db: AsyncSession, actor: Actor, email: str, role: Role
) -> tuple[Invite, OpaqueToken]:
    if await db.scalar(members(actor.tenant_id).where(User.email == email)) is not None:
        raise ConflictError("This person is already a member", code="already_member")
    return await _create_link(db, actor, "join", email=email, role=role)


async def create_password_reset(
    db: AsyncSession, actor: Actor, user_id: UUID
) -> tuple[Invite, OpaqueToken]:
    member = await get_member(db, actor.tenant_id, user_id)
    if not member.is_active:
        raise ConflictError("Reactivate this person first", code="user_inactive")
    return await _create_link(db, actor, "reset", email=member.email, user_id=user_id)


async def _create_link(
    db: AsyncSession,
    actor: Actor,
    purpose: Literal["join", "reset"],
    *,
    email: str,
    role: Role | None = None,
    user_id: UUID | None = None,
) -> tuple[Invite, OpaqueToken]:
    # A new link replaces earlier ones, so a lost link can be made useless.
    await _expire_links(db, actor.tenant_id, purpose, email=email)
    token = OpaqueToken.generate(actor.tenant_id)
    lifetime = JOIN_LINK_LIFETIME if purpose == "join" else RESET_LINK_LIFETIME
    link = Invite(
        tenant_id=actor.tenant_id,
        purpose=purpose,
        email=email,
        role=role,
        user_id=user_id,
        token_hash=token.hash,
        created_by=actor.user_id,
        expires_at=func.now() + lifetime,
    )
    db.add(link)
    await db.flush()
    await db.refresh(link)
    audit.record(db, actor, f"invite.{purpose}_created", ("invite", link.id))
    return link, token


async def _expire_links(
    db: AsyncSession,
    tenant_id: UUID,
    purpose: str,
    *,
    email: str | None = None,
    user_id: UUID | None = None,
) -> None:
    statement = update(Invite).where(Invite.tenant_id == tenant_id, Invite.purpose == purpose)
    if email is not None:
        statement = statement.where(Invite.email == email)
    if user_id is not None:
        statement = statement.where(Invite.user_id == user_id)
    await db.execute(
        statement.where(Invite.used_at.is_(None), Invite.expires_at > func.now()).values(
            expires_at=func.now()
        )
    )


def open_invites(tenant_id: UUID) -> Select[Invite]:
    return select(Invite).where(
        Invite.tenant_id == tenant_id,
        Invite.purpose == "join",
        Invite.used_at.is_(None),
        Invite.expires_at > func.now(),
    )


async def cancel_invite(db: AsyncSession, actor: Actor, invite_id: UUID) -> None:
    link = await db.scalar(open_invites(actor.tenant_id).where(Invite.id == invite_id))
    if link is None:
        raise NotFoundError
    link.expires_at = func.now()
    audit.record(db, actor, "invite.cancelled", ("invite", link.id))


async def accept_link(
    database: Database,
    token_value: str,
    password: str,
    display_name: str | None,
    *,
    ip: str | None,
) -> None:
    """Create the account a link invites, or set a new password for an existing one."""
    token = OpaqueToken.parse(token_value)
    if token is None:
        raise _invalid_link()
    async with database.tenant_session(token.tenant_id) as db:
        # Locked, so a link clicked twice at once works only once.
        link = await db.scalar(
            select(Invite)
            .where(
                Invite.token_hash == token.hash,
                Invite.used_at.is_(None),
                Invite.expires_at > func.now(),
            )
            .with_for_update()
        )
        if link is None:
            raise _invalid_link()
        # A rejected password rolls back, leaving the link usable for another try.
        check_strength(password, link.email, display_name or "")
        password_hash = await hash_password(password)
        link.used_at = func.now()
        if link.purpose == "join":
            user_id = await _join(db, link, password_hash, display_name)
        else:
            user_id = await _reset(db, link, password_hash)
        audit.record(
            db,
            Actor(link.tenant_id, user_id, ip),
            f"invite.{link.purpose}_accepted",
            ("invite", link.id),
        )


async def _join(
    db: AsyncSession, link: Invite, password_hash: str, display_name: str | None
) -> UUID:
    if not display_name:
        raise InvalidInputError("Enter your name", code="display_name_required")
    user_id = (await db.scalars(select(func.uuidv7(type_=Uuid())))).one()
    await set_current_user(db, user_id)
    db.add(
        User(id=user_id, email=link.email, display_name=display_name, password_hash=password_hash)
    )
    try:
        await db.flush()
    except IntegrityError as error:
        # Never attach to the existing account: whoever holds this link has not
        # proved that the account is theirs.
        raise ConflictError("This email already has an account", code="email_in_use") from error
    db.add(Membership(tenant_id=link.tenant_id, user_id=user_id, role=link.role))
    await db.flush()
    return user_id


async def _reset(db: AsyncSession, link: Invite, password_hash: str) -> UUID:
    assert link.user_id is not None  # noqa: S101 - guaranteed by a database constraint
    member = await get_member(db, link.tenant_id, link.user_id)
    if not member.is_active:
        raise _invalid_link()
    await set_password(db, link.user_id, password_hash)
    await revoke_sessions(db, link.user_id)
    return link.user_id


async def set_password(db: AsyncSession, user_id: UUID, password_hash: str) -> None:
    await set_current_user(db, user_id)
    await db.execute(update(User).where(User.id == user_id).values(password_hash=password_hash))


async def change_password(
    db: AsyncSession, actor: Actor, user: User, session_id: UUID, new_password: str
) -> None:
    """Set a new password and end every other session. ``user`` must be confirmed."""
    check_strength(new_password, user.email, user.display_name)
    await set_password(db, user.id, await hash_password(new_password))
    await revoke_sessions(db, user.id, keep=session_id)
    audit.record(db, actor, "user.password_changed", ("user", user.id))


def _invalid_link() -> AppError:
    return AppError("This link is invalid, already used or expired", code="invalid_link")
