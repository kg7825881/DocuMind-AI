"""What admins see about their organization. Never the content of a conversation."""

from typing import Annotated

from fastapi import APIRouter, Query, Request

from documind.api.dependencies import Admin
from documind.api.pagination import Page, Paging, fetch_page
from documind.api.schemas import (
    AuditEventView,
    DocumentUsageView,
    HealthView,
    OverviewView,
    QueueView,
    ServiceView,
    UsageView,
)
from documind.db.models import AuditEvent
from documind.modules import audit, insights
from documind.providers.status import check_services

router = APIRouter(prefix="/admin", tags=["administration"])

Days = Annotated[int, Query(ge=1, le=90, description="Including today")]


@router.get("/overview")
async def read_overview(caller: Admin) -> OverviewView:
    """What is in the library, and what failed to process."""
    found = await insights.overview(caller.db, caller.reader)
    return OverviewView.model_validate(found, from_attributes=True)


@router.get("/usage")
async def read_usage(caller: Admin, days: Days = 30) -> UsageView:
    """Questions, tokens, speed and ratings."""
    found = await insights.usage(caller.db, caller.actor.tenant_id, days)
    return UsageView.model_validate(found, from_attributes=True)


@router.get("/documents/usage")
async def read_document_usage(caller: Admin, days: Days = 30) -> DocumentUsageView:
    """Which documents answers cite, and which they never do."""
    found = await insights.document_usage(caller.db, caller.reader, days)
    return DocumentUsageView.model_validate(found, from_attributes=True)


@router.get("/health")
async def read_health(caller: Admin, request: Request) -> HealthView:
    """Whether each service responds, and this organization's processing queue."""
    waiting = await insights.queue(caller.db, caller.actor.tenant_id)
    services = await check_services(request.app.state.checks)
    return HealthView(
        services=[ServiceView(name=name, status=status) for name, status in services.items()],
        queue=QueueView.model_validate(waiting, from_attributes=True),
    )


@router.get("/audit")
async def list_audit_events(caller: Admin, paging: Paging) -> Page[AuditEventView]:
    """Security and administrative actions, newest first."""
    page = await fetch_page(
        caller.db,
        audit.events(caller.actor.tenant_id),
        AuditEvent.id,
        paging,
        AuditEventView,
        newest_first=True,
    )
    ids = {i for event in page.items for i in (event.actor_id, event.target_id) if i}
    names = await insights.names_of(caller.db, caller.actor.tenant_id, ids)
    for event in page.items:
        event.actor_name = names.get(event.actor_id) if event.actor_id else None
        event.target_name = names.get(event.target_id) if event.target_id else None
    return page
