"""Numbers for admins: what is in the library, how it is used, and what needs attention.

Conversations stay private. Everything here is a count, a duration, or a comment that
its author was told admins can read.
"""

from collections.abc import Collection as AbstractCollection
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import (
    DOUBLE_PRECISION,
    BigInteger,
    ColumnElement,
    ColumnExpressionArgument,
    DateTime,
    Text,
    Uuid,
    case,
    cast,
    column,
    func,
    select,
)
from sqlalchemy.ext.asyncio import AsyncSession

from documind.db.models import (
    AnswerRun,
    Collection,
    Document,
    Invite,
    Job,
    Membership,
    User,
)
from documind.modules import documents
from documind.modules.access import Reader, readable_documents

_LISTED = 10
_COMMENTS = 50


def since(days: int) -> datetime:
    """The start of the first of this many days, today included. Days are in UTC."""
    today = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    return today - timedelta(days=days - 1)


# --- Overview ---------------------------------------------------------------


@dataclass(frozen=True)
class Failure:
    document_id: UUID
    title: str
    version_no: int
    # The version people still read, if an update is what failed.
    active_version: int | None
    error_detail: str | None
    failed_at: datetime


@dataclass(frozen=True)
class Overview:
    documents_ready: int
    documents_processing: int
    documents_failed: int
    documents_deleted: int
    collections: int
    people: int
    failures: list[Failure]


async def overview(db: AsyncSession, reader: Reader) -> Overview:
    """A document being updated counts as ready and as processing."""
    rows = documents.with_versions(readable_documents(reader)).with_only_columns(
        Document.id,
        Document.title,
        documents.ActiveVersion.version_no.label("active_version"),
        documents.LatestVersion.version_no,
        documents.LatestVersion.status,
        documents.LatestVersion.error_detail,
        documents.LatestVersion.created_at,
    )
    current = rows.subquery()
    count = func.count()
    ready, processing, failed = (
        await db.execute(
            select(
                count.filter(current.c.active_version.is_not(None)),
                count.filter(current.c.status.in_(("queued", "processing"))),
                count.filter(current.c.status == "failed"),
            ).select_from(current)
        )
    ).one()
    failures = await db.execute(
        select(current)
        .where(current.c.status == "failed")
        .order_by(current.c.created_at.desc())
        .limit(_LISTED)
    )

    async def total(*conditions: ColumnExpressionArgument[bool]) -> int:
        return await db.scalar(select(func.count()).where(*conditions)) or 0

    return Overview(
        documents_ready=ready,
        documents_processing=processing,
        documents_failed=failed,
        documents_deleted=await total(
            Document.tenant_id == reader.tenant_id, Document.deleted_at.is_not(None)
        ),
        collections=await total(Collection.tenant_id == reader.tenant_id),
        people=await total(Membership.tenant_id == reader.tenant_id, Membership.is_active),
        failures=[
            Failure(
                row.id,
                row.title,
                row.version_no,
                row.active_version,
                row.error_detail,
                row.created_at,
            )
            for row in failures
        ],
    )


# --- Usage ------------------------------------------------------------------


@dataclass
class Totals:
    questions: int = 0
    grounded: int = 0
    uncited: int = 0
    declined: int = 0
    cancelled: int = 0
    failed: int = 0
    input_tokens: int = 0
    output_tokens: int = 0


@dataclass(frozen=True)
class Day:
    date: date
    totals: Totals


@dataclass(frozen=True)
class Latency:
    """Milliseconds. Half of all questions were faster than ``median``, and 95% than ``p95``."""

    median: float
    p95: float


@dataclass(frozen=True)
class Comment:
    rating: str
    comment: str
    grounding: str | None
    created_at: datetime


@dataclass(frozen=True)
class Usage:
    days: list[Day]
    totals: Totals
    people: int
    degraded: int
    search: Latency | None
    answer: Latency | None
    rated_up: int
    rated_down: int
    comments: list[Comment]


_OUTCOMES = ("grounded", "uncited", "declined", "cancelled", "failed")


def _stage(name: str) -> ColumnElement[float]:
    return func.coalesce(cast(AnswerRun.stage_ms[name].astext, DOUBLE_PRECISION), 0.0)


async def usage(db: AsyncSession, tenant_id: UUID, days: int) -> Usage:
    start = since(days)
    recent = (AnswerRun.tenant_id == tenant_id, AnswerRun.created_at >= start)
    day = cast(func.date_trunc("day", AnswerRun.created_at, "UTC"), DateTime(timezone=True))
    rows = await db.execute(
        select(
            day,
            func.count(),
            *(func.count().filter(AnswerRun.outcome == outcome) for outcome in _OUTCOMES),
            func.sum(AnswerRun.input_tokens),
            func.sum(AnswerRun.output_tokens),
        )
        .where(*recent)
        .group_by(day)
    )
    used: dict[date, list[int]] = {
        row[0].astimezone(UTC).date(): [int(number) for number in row[1:]] for row in rows
    }
    dates = [start.date() + timedelta(days=offset) for offset in range(days)]
    by_day = [Day(on, Totals(*used.get(on, []))) for on in dates]
    totals = Totals(*(sum(values) for values in zip(*used.values(), strict=True)))

    # The two searches run side by side, so the slower one counts.
    searching = func.greatest(
        _stage("embed") + _stage("semantic_search"), _stage("keyword_search")
    ) + _stage("rerank")
    whole = _stage("rewrite") + searching + _stage("generate")
    has_searched = AnswerRun.stage_ms.has_key("keyword_search")
    # A stopped answer says nothing about how long answering takes.
    was_answered = AnswerRun.outcome.in_(("grounded", "uncited", "declined"))
    people, degraded, *times = (
        await db.execute(
            select(
                func.count(AnswerRun.user_id.distinct()),
                func.count().filter(func.cardinality(AnswerRun.degraded) > 0),
                *(
                    func.percentile_cont(share).within_group(case((condition, value)))
                    for condition, value in ((has_searched, searching), (was_answered, whole))
                    for share in (0.5, 0.95)
                ),
            ).where(*recent)
        )
    ).one()

    feedback = (
        func.read_feedback(start)
        .table_valued(
            column("rating", Text),
            column("comment", Text),
            column("grounding", Text),
            column("created_at", DateTime(timezone=True)),
        )
        .alias("feedback")
    )
    ratings: dict[str, int] = {
        row[0]: row[1]
        for row in await db.execute(
            select(feedback.c.rating, func.count()).group_by(feedback.c.rating)
        )
    }
    comments = await db.execute(
        select(feedback)
        .where(feedback.c.comment != "")
        .order_by(feedback.c.created_at.desc())
        .limit(_COMMENTS)
    )
    return Usage(
        days=by_day,
        totals=totals,
        people=people,
        degraded=degraded,
        search=_latency(times[0], times[1]),
        answer=_latency(times[2], times[3]),
        rated_up=ratings.get("up", 0),
        rated_down=ratings.get("down", 0),
        comments=[Comment(*row) for row in comments],
    )


def _latency(median: float | None, p95: float | None) -> Latency | None:
    return None if median is None or p95 is None else Latency(median, p95)


@dataclass(frozen=True)
class CitedDocument:
    document_id: UUID
    title: str
    answers: int


@dataclass(frozen=True)
class DocumentUsage:
    most_cited: list[CitedDocument]
    never_cited: list[CitedDocument]
    never_cited_total: int


async def document_usage(db: AsyncSession, reader: Reader, days: int) -> DocumentUsage:
    """How many answers cite each document. Deleting a conversation removes its answers."""
    cited = (
        func.count_citing_answers(since(days))
        .table_valued(column("document_id", Uuid), column("answers", BigInteger))
        .alias("cited")
    )
    ready = (
        readable_documents(reader)
        .where(Document.active_version_id.is_not(None))
        .join(cited, cited.c.document_id == Document.id, isouter=True)
    )
    listed = ready.with_only_columns(
        Document.id, Document.title, func.coalesce(cited.c.answers, 0)
    ).limit(_LISTED)
    never = cited.c.answers.is_(None)
    most = await db.execute(
        listed.where(~never).order_by(cited.c.answers.desc(), Document.title, Document.id)
    )
    # Oldest first: a new document has had little chance to be cited.
    unused = await db.execute(listed.where(never).order_by(Document.id))
    total = await db.scalar(ready.where(never).with_only_columns(func.count()))
    return DocumentUsage(
        [CitedDocument(*row) for row in most], [CitedDocument(*row) for row in unused], total or 0
    )


# --- Background work ---------------------------------------------------------


@dataclass(frozen=True)
class Queue:
    waiting: int
    running: int
    # How long the oldest job has been due without a worker taking it.
    oldest_waiting_seconds: float | None


async def queue(db: AsyncSession, tenant_id: UUID) -> Queue:
    waiting = Job.status == "queued"
    is_due = waiting & (Job.run_after <= func.now())
    age = func.extract("epoch", func.now() - func.min(Job.run_after).filter(is_due))
    row = (
        await db.execute(
            select(
                func.count().filter(waiting),
                func.count().filter(Job.status == "running"),
                cast(age, DOUBLE_PRECISION),
            ).where(Job.tenant_id == tenant_id)
        )
    ).one()
    return Queue(*row)


# --- Names for the audit log ---------------------------------------------------


async def names_of(
    db: AsyncSession, tenant_id: UUID, ids: AbstractCollection[UUID]
) -> dict[UUID, str]:
    """What people, collections and so on are called now. Erased ones are missing."""

    async def add(statement: Any) -> None:
        rows = await db.execute(statement)
        names.update((row[0], row[1]) for row in rows)

    names: dict[UUID, str] = {}
    await add(
        select(User.id, User.display_name)
        .join(Membership, Membership.user_id == User.id)
        .where(Membership.tenant_id == tenant_id, User.id.in_(ids))
    )
    for model, name in (
        (Collection, Collection.name),
        (Document, Document.title),
        (Invite, Invite.email),
    ):
        await add(select(model.id, name).where(model.tenant_id == tenant_id, model.id.in_(ids)))
    return names
