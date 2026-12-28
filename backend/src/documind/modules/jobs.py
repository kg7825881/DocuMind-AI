"""Background work that survives crashes.

The ``jobs`` table is the truth. Queue messages only wake a worker, which then takes
whatever is due, so losing or repeating a message does no harm.

A worker holds a job through a lease that it keeps renewing. If it dies, the lease
runs out and another worker takes over. Taking a job raises its attempt number, so
if the first worker was only slow, its later writes are refused.

Lock order everywhere is organization, document, job, version. Keep to it, or two
transactions can block each other.
"""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Collection
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

from sqlalchemy import and_, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from documind.db.database import Database
from documind.db.models import Job, JobType

LEASE = timedelta(minutes=5)
RENEW_SECONDS = 30.0
MAX_ATTEMPTS = 5
_FIRST_RETRY = timedelta(seconds=30)
_LONGEST_RETRY = timedelta(hours=1)


class LeaseLostError(Exception):
    """Another worker has this job now, or it was cancelled. Stop without writing."""


@dataclass(frozen=True)
class Claim:
    job_id: UUID
    tenant_id: UUID
    type: JobType
    target_id: UUID
    attempt: int


async def add(
    db: AsyncSession,
    tenant_id: UUID,
    job_type: JobType,
    target_id: UUID,
    *,
    delay: timedelta = timedelta(0),
) -> None:
    """Add a job to the caller's transaction.

    If the same job is already open it starts again, taking it from any worker busy
    with it. That worker may have looked before this change, and would miss it.
    """
    run_after = func.now() + delay
    await db.execute(
        insert(Job)
        .values(tenant_id=tenant_id, type=job_type, target_id=target_id, run_after=run_after)
        .on_conflict_do_update(
            index_elements=[Job.type, Job.target_id],
            index_where=text("status IN ('queued', 'running')"),
            set_={"status": "queued", "lease_expires_at": None, "run_after": run_after},
        )
    )


async def cancel(db: AsyncSession, job_type: JobType, target_ids: Collection[UUID]) -> None:
    await db.execute(
        update(Job)
        .where(
            Job.type == job_type,
            Job.target_id.in_(target_ids),
            Job.status.in_(("queued", "running")),
        )
        .values(status="cancelled", lease_expires_at=None, finished_at=func.now())
    )


async def claim_next(database: Database) -> Claim | None:
    """Take the job that has been due longest, in any organization."""
    due = or_(
        and_(Job.status == "queued", Job.run_after <= func.now()),
        and_(Job.status == "running", Job.lease_expires_at < func.now()),
    )
    while True:
        async with database.session_without_tenant() as db:
            candidates = (
                await db.execute(
                    select(Job.id, Job.tenant_id).where(due).order_by(Job.run_after).limit(10)
                )
            ).all()
        if not candidates:
            return None
        for job_id, tenant_id in candidates:
            async with database.tenant_session(tenant_id) as db:
                # Still conditional: another worker may have taken it a moment ago.
                taken = (
                    await db.execute(
                        update(Job)
                        .where(Job.id == job_id, due)
                        .values(
                            status="running",
                            attempt=Job.attempt + 1,
                            lease_expires_at=func.now() + LEASE,
                        )
                        .returning(Job.type, Job.target_id, Job.attempt)
                    )
                ).one_or_none()
            if taken is not None:
                return Claim(job_id, tenant_id, taken.type, taken.target_id, taken.attempt)


async def hold(db: AsyncSession, claim: Claim) -> None:
    """Renew the lease and lock the job until commit, or raise if it is no longer ours."""
    held = await db.scalar(
        update(Job)
        .where(Job.id == claim.job_id, Job.status == "running", Job.attempt == claim.attempt)
        .values(lease_expires_at=func.now() + LEASE)
        .returning(Job.id)
    )
    if held is None:
        raise LeaseLostError


@asynccontextmanager
async def holding(database: Database, claim: Claim) -> AsyncIterator[AsyncSession]:
    """A transaction that commits only while this worker still holds the job."""
    async with database.tenant_session(claim.tenant_id) as db:
        await hold(db, claim)
        yield db


async def keep[Result](database: Database, claim: Claim, work: Awaitable[Result]) -> Result:
    """Wait for slow work, renewing the lease, and stop the work if the job is lost."""
    task = asyncio.ensure_future(work)
    try:
        while not (await asyncio.wait({task}, timeout=RENEW_SECONDS))[0]:
            async with holding(database, claim):
                pass
        return task.result()
    finally:
        task.cancel()
        await asyncio.wait({task})  # so that nothing is left running behind the next job


async def finish(db: AsyncSession, claim: Claim) -> None:
    await _close(db, claim, "done")


async def fail(db: AsyncSession, claim: Claim, reason: str) -> None:
    await _close(db, claim, "failed", reason)


async def _close(db: AsyncSession, claim: Claim, status: str, reason: str | None = None) -> None:
    await hold(db, claim)
    await db.execute(
        update(Job)
        .where(Job.id == claim.job_id)
        .values(status=status, lease_expires_at=None, last_error=reason, finished_at=func.now())
    )


async def retry_later(db: AsyncSession, claim: Claim, reason: str) -> None:
    """Wait longer after each failure: 30 seconds, 2 minutes, 8 minutes, and so on."""
    await hold(db, claim)
    delay = min(_FIRST_RETRY * 4 ** min(claim.attempt - 1, 10), _LONGEST_RETRY)
    await db.execute(
        update(Job)
        .where(Job.id == claim.job_id)
        .values(
            status="queued",
            lease_expires_at=None,
            last_error=reason,
            run_after=func.now() + delay,
        )
    )
