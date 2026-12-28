"""Record of administrative and security actions. Holds IDs, never content."""

from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from documind.db.models import AuditEvent


@dataclass(frozen=True)
class Actor:
    """Who did something, and from where. ``user_id`` is None for operator commands."""

    tenant_id: UUID
    user_id: UUID | None
    ip: str | None = None


def record(
    session: AsyncSession,
    actor: Actor,
    action: str,
    target: tuple[str, UUID] | None = None,
    **details: Any,
) -> None:
    """Add an event to the caller's transaction, so it is saved only if the action is."""
    target_type, target_id = target or (None, None)
    session.add(
        AuditEvent(
            tenant_id=actor.tenant_id,
            actor_id=actor.user_id,
            action=action,
            target_type=target_type,
            target_id=target_id,
            details=details,
            ip=actor.ip,
        )
    )


def events(tenant_id: UUID) -> Select[AuditEvent]:
    return select(AuditEvent).where(AuditEvent.tenant_id == tenant_id)
