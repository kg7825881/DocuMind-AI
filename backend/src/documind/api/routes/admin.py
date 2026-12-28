from fastapi import APIRouter

from documind.api.dependencies import Admin
from documind.api.pagination import Page, Paging, fetch_page
from documind.api.schemas import AuditEventView
from documind.db.models import AuditEvent
from documind.modules import audit

router = APIRouter(prefix="/admin", tags=["administration"])


@router.get("/audit")
async def list_audit_events(caller: Admin, paging: Paging) -> Page[AuditEventView]:
    """Security and administrative actions, newest first."""
    return await fetch_page(
        caller.db,
        audit.events(caller.actor.tenant_id),
        AuditEvent.id,
        paging,
        AuditEventView,
        newest_first=True,
    )
