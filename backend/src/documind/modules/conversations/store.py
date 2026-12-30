"""Saved conversations. Only their owner can see them, admins included."""

import textwrap
from collections.abc import Collection as AbstractCollection
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import (
    ColumnElement,
    Select,
    and_,
    case,
    delete,
    exists,
    func,
    or_,
    select,
    text,
    update,
)
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from documind.core.errors import AppError, ConflictError, InvalidInputError, NotFoundError
from documind.db.models import (
    AnswerRun,
    Collection,
    Conversation,
    Document,
    DocumentVersion,
    Message,
    MessageCitation,
    MessageEvidence,
    MessageFeedback,
    Rating,
)
from documind.modules.access import Reader, readable_collections, readable_documents
from documind.modules.conversations.prompting import Turn

_TITLE_LENGTH = 80


class BudgetReachedError(AppError):
    status = 429
    code = "token_budget_reached"
    title = "The daily limit for questions has been reached. It resets at midnight UTC"


def conversations_of(reader: Reader) -> Select[Conversation]:
    # The database hides other people's too. This is the first of two locks, not the only one.
    return select(Conversation).where(
        Conversation.tenant_id == reader.tenant_id, Conversation.user_id == reader.user_id
    )


async def get(db: AsyncSession, reader: Reader, conversation_id: UUID) -> Conversation:
    found = await db.scalar(conversations_of(reader).where(Conversation.id == conversation_id))
    if found is None:
        raise NotFoundError
    return found


async def create(
    db: AsyncSession,
    reader: Reader,
    title: str,
    collection_ids: AbstractCollection[UUID],
    document_ids: AbstractCollection[UUID],
) -> Conversation:
    conversation = Conversation(tenant_id=reader.tenant_id, user_id=reader.user_id, title=title)
    await limit(db, reader, conversation, collection_ids, document_ids)
    db.add(conversation)
    await db.flush()
    await db.refresh(conversation)
    return conversation


async def limit(
    db: AsyncSession,
    reader: Reader,
    conversation: Conversation,
    collection_ids: AbstractCollection[UUID],
    document_ids: AbstractCollection[UUID],
) -> None:
    """Search only these from the next question on. Both empty means everything."""
    collections, documents = set(collection_ids), set(document_ids)
    known = await db.scalars(
        readable_collections(reader)
        .where(Collection.id.in_(collections))
        .with_only_columns(Collection.id)
    )
    if set(known) != collections:
        raise InvalidInputError("Some of these collections do not exist", code="unknown_collection")
    known = await db.scalars(
        readable_documents(reader).where(Document.id.in_(documents)).with_only_columns(Document.id)
    )
    if set(known) != documents:
        raise InvalidInputError("Some of these documents do not exist", code="unknown_document")
    conversation.collection_ids = sorted(collections)
    conversation.document_ids = sorted(documents)


async def delete_all(db: AsyncSession, reader: Reader) -> None:
    await db.execute(
        delete(Conversation).where(
            Conversation.tenant_id == reader.tenant_id, Conversation.user_id == reader.user_id
        )
    )


# --- Asking -----------------------------------------------------------------


@dataclass(frozen=True)
class Limits:
    answer_seconds: int
    daily_tokens_per_user: int
    daily_tokens_per_organization: int


@dataclass(frozen=True)
class Asked:
    question_id: UUID
    answer_id: UUID
    # This question was already answered, so the saved answer is sent again.
    is_repeat: bool


async def ask(
    db: AsyncSession,
    reader: Reader,
    conversation: Conversation,
    question: str,
    client_message_id: UUID,
    limits: Limits,
) -> Asked:
    """Save the question and an empty answer. One answer per person at a time."""
    # Held until commit, so two simultaneous questions cannot both pass the checks.
    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:user, 0))"),
        {"user": str(reader.user_id)},
    )
    mine = Message.conversation_id.in_(conversations_of(reader).with_only_columns(Conversation.id))
    # Left behind by a process that stopped before it could save anything.
    await db.execute(
        update(Message)
        .where(mine, Message.status == "streaming", _is_abandoned(limits.answer_seconds))
        .values(status="failed", error_code="interrupted")
    )
    repeated = (
        await db.execute(
            select(Message.question_id, Message.id, Message.status).where(
                Message.conversation_id == conversation.id,
                Message.question_id
                == select(Message.id)
                .where(
                    Message.conversation_id == conversation.id,
                    Message.client_message_id == client_message_id,
                )
                .scalar_subquery(),
            )
        )
    ).one_or_none()
    if repeated is not None and repeated.status != "streaming":
        return Asked(repeated.question_id, repeated.id, is_repeat=True)
    if await db.scalar(select(exists().where(mine, Message.status == "streaming"))):
        raise ConflictError("Another answer is still being written", code="answer_running")
    await _check_budget(db, reader, limits)

    asked = Message(
        tenant_id=reader.tenant_id,
        conversation_id=conversation.id,
        role="user",
        content=question,
        status="complete",
        client_message_id=client_message_id,
    )
    db.add(asked)
    await db.flush()
    answer = Message(
        tenant_id=reader.tenant_id,
        conversation_id=conversation.id,
        role="assistant",
        question_id=asked.id,
        content="",
        status="streaming",
    )
    db.add(answer)
    await db.flush()
    conversation.last_message_at = func.now()
    if not conversation.title:
        conversation.title = _title(question)
    await db.flush()
    return Asked(asked.id, answer.id, is_repeat=False)


def _is_abandoned(answer_seconds: int) -> ColumnElement[bool]:
    return Message.created_at < func.now() - timedelta(seconds=answer_seconds + 60)


def _title(question: str) -> str:
    return textwrap.shorten(question, _TITLE_LENGTH, placeholder="…") or question[:_TITLE_LENGTH]


async def _check_budget(db: AsyncSession, reader: Reader, limits: Limits) -> None:
    tokens = AnswerRun.input_tokens + AnswerRun.output_tokens
    everyone, person = (
        await db.execute(
            select(
                func.coalesce(func.sum(tokens), 0),
                func.coalesce(func.sum(tokens).filter(AnswerRun.user_id == reader.user_id), 0),
            ).where(
                AnswerRun.tenant_id == reader.tenant_id,
                AnswerRun.created_at >= func.date_trunc("day", func.now(), "UTC"),
            )
        )
    ).one()
    if person >= limits.daily_tokens_per_user or everyone >= limits.daily_tokens_per_organization:
        raise BudgetReachedError


# --- Reading back -----------------------------------------------------------


async def earlier_turns(
    db: AsyncSession, reader: Reader, conversation_id: UUID, before: UUID, limit: int
) -> list[Turn]:
    """Recent questions and usable answers, oldest first.

    An answer is left out if any document behind it, cited or not, can no longer be read.
    """
    answer = select(Message).where(Message.role == "assistant").subquery()
    rows = (
        await db.execute(
            select(Message.content, answer.c.id, answer.c.content, answer.c.status)
            .join(answer, answer.c.question_id == Message.id)
            .where(
                Message.conversation_id == conversation_id,
                Message.role == "user",
                Message.id < before,
            )
            .order_by(Message.id.desc())
            .limit(limit // 2)
        )
    ).all()
    readable = (
        readable_documents(reader)
        .with_only_columns(Document.id, Document.active_version_id)
        .subquery()
    )
    sources = await db.execute(
        select(
            MessageEvidence.message_id,
            func.bool_or(readable.c.id.is_(None)),
            func.bool_or(readable.c.active_version_id.is_distinct_from(MessageEvidence.version_id)),
        )
        .join(readable, readable.c.id == MessageEvidence.document_id, isouter=True)
        .where(MessageEvidence.message_id.in_([row[1] for row in rows]))
        .group_by(MessageEvidence.message_id)
    )
    state = {message_id: (hidden, outdated) for message_id, hidden, outdated in sources}
    turns = []
    for question, answer_id, content, status in reversed(rows):
        hidden, outdated = state.get(answer_id, (False, False))
        usable = status == "complete" and content and not hidden
        turns.append(Turn(question, content if usable else None, is_outdated=bool(outdated)))
    return turns


async def hidden_answers(
    db: AsyncSession, reader: Reader, message_ids: Sequence[UUID]
) -> set[UUID]:
    """Answers that quote a document the person can no longer read.

    Without citations nothing shows where the text came from, so all evidence counts.
    """
    readable = readable_documents(reader).with_only_columns(Document.id)
    cited = exists().where(MessageCitation.message_id == MessageEvidence.message_id)
    rows = await db.scalars(
        select(MessageEvidence.message_id)
        .where(
            MessageEvidence.message_id.in_(message_ids),
            MessageEvidence.document_id.not_in(readable),
            or_(MessageEvidence.was_cited, ~cited),
        )
        .distinct()
    )
    return set(rows)


async def citations_of(
    db: AsyncSession, reader: Reader, message_ids: Sequence[UUID]
) -> list[tuple[MessageCitation, str, bool]]:
    """With each document's title, and whether the cited version is still the current one."""
    rows = await db.execute(
        readable_documents(reader)
        .join(MessageCitation, MessageCitation.document_id == Document.id)
        .where(MessageCitation.message_id.in_(message_ids))
        .with_only_columns(
            MessageCitation,
            Document.title,
            func.coalesce(Document.active_version_id == MessageCitation.version_id, False),
        )
        .order_by(MessageCitation.message_id, MessageCitation.marker)
    )
    return [(row[0], row[1], row[2]) for row in rows]


async def has_cited(db: AsyncSession, reader: Reader, version: DocumentVersion) -> bool:
    """An old version stays open to someone whose own answer quotes it."""
    return bool(
        await db.scalar(
            select(
                exists().where(
                    MessageCitation.version_id == version.id,
                    MessageCitation.message_id == Message.id,
                    Message.conversation_id == Conversation.id,
                    Conversation.user_id == reader.user_id,
                )
            )
        )
    )


def messages_of(conversation_id: UUID, answer_seconds: int) -> Select[*tuple[Any, ...]]:
    """An abandoned answer is shown as failed, not as still running."""
    is_dead = and_(Message.status == "streaming", _is_abandoned(answer_seconds))
    return (
        select(
            Message.id,
            Message.role,
            Message.question_id,
            Message.content,
            case((is_dead, "failed"), else_=Message.status).label("status"),
            Message.grounding,
            case((is_dead, "interrupted"), else_=Message.error_code).label("error_code"),
            Message.created_at,
            Message.erased_at,
            MessageFeedback.rating,
        )
        .join(MessageFeedback, MessageFeedback.message_id == Message.id, isouter=True)
        .where(Message.conversation_id == conversation_id)
    )


async def rate(
    db: AsyncSession, reader: Reader, message_id: UUID, rating: Rating, comment: str
) -> None:
    found = await db.scalar(
        select(Message.id)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(
            Message.id == message_id,
            Message.role == "assistant",
            Conversation.user_id == reader.user_id,
        )
    )
    if found is None:
        raise NotFoundError
    values = {"rating": rating, "comment": comment}
    await db.execute(
        insert(MessageFeedback)
        .values(message_id=message_id, tenant_id=reader.tenant_id, **values)
        .on_conflict_do_update(index_elements=[MessageFeedback.message_id], set_=values)
    )
