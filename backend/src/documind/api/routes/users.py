"""Managing the people in an organization. Admins only."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query

from documind.api.dependencies import Admin
from documind.api.pagination import Page, Paging, fetch_page
from documind.api.schemas import InviteRequest, InviteView, OneTimeLink, UserUpdate, UserView
from documind.db.models import Invite, User
from documind.modules.identity import accounts
from documind.modules.identity.tokens import OpaqueToken

router = APIRouter(prefix="/users", tags=["users"])


@router.get("")
async def list_users(
    caller: Admin, paging: Paging, q: Annotated[str | None, Query(max_length=100)] = None
) -> Page[UserView]:
    statement = accounts.members(caller.actor.tenant_id, q)
    return await fetch_page(caller.db, statement, User.id, paging, UserView)


@router.get("/invites")
async def list_invites(caller: Admin, paging: Paging) -> Page[InviteView]:
    """Invites that can still be used."""
    statement = accounts.open_invites(caller.actor.tenant_id)
    return await fetch_page(caller.db, statement, Invite.id, paging, InviteView)


@router.post("/invites", status_code=201)
async def create_invite(body: InviteRequest, caller: Admin) -> OneTimeLink:
    """Create a link valid for 7 days. It replaces any earlier link for this email."""
    link, token = await accounts.invite(caller.db, caller.actor, body.email, body.role)
    return _one_time_link(link, token)


@router.delete("/invites/{invite_id}", status_code=204)
async def cancel_invite(invite_id: UUID, caller: Admin) -> None:
    await accounts.cancel_invite(caller.db, caller.actor, invite_id)


@router.patch("/{user_id}")
async def update_user(user_id: UUID, body: UserUpdate, caller: Admin) -> UserView:
    """Change a role, deactivate or reactivate. Applies to the person's next request."""
    member = await accounts.update_member(
        caller.db, caller.actor, user_id, role=body.role, is_active=body.is_active
    )
    return UserView.model_validate(member, from_attributes=True)


@router.post("/{user_id}/password-reset", status_code=201)
async def create_password_reset(user_id: UUID, caller: Admin) -> OneTimeLink:
    """Create a link valid for 24 hours. The old password works until it is used."""
    link, token = await accounts.create_password_reset(caller.db, caller.actor, user_id)
    return _one_time_link(link, token)


def _one_time_link(link: Invite, token: OpaqueToken) -> OneTimeLink:
    return OneTimeLink(id=link.id, email=link.email, expires_at=link.expires_at, token=token.value)
