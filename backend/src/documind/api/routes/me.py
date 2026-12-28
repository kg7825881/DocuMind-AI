"""The caller's own account."""

from fastapi import APIRouter
from sqlalchemy import select

from documind.api.dependencies import Member, Sessions
from documind.api.schemas import ChangePasswordRequest, Me, Organization
from documind.db.models import Tenant
from documind.modules.identity import accounts

router = APIRouter(prefix="/me", tags=["account"])


@router.get("")
async def read_me(caller: Member) -> Me:
    principal = caller.principal
    member = await accounts.get_member(caller.db, principal.tenant_id, principal.user_id)
    tenant = (await caller.db.scalars(select(Tenant).where(Tenant.id == principal.tenant_id))).one()
    return Me(
        id=member.id,
        email=member.email,
        display_name=member.display_name,
        role=member.role,
        organization=Organization(id=tenant.id, name=tenant.name),
    )


@router.post("/password", status_code=204)
async def change_password(body: ChangePasswordRequest, caller: Member, sessions: Sessions) -> None:
    """Change the password and end every other session."""
    user = await sessions.confirm_password(
        caller.db, caller.principal.user_id, body.current_password.get_secret_value()
    )
    await accounts.change_password(
        caller.db,
        caller.actor,
        user,
        caller.principal.session_id,
        body.new_password.get_secret_value(),
    )
