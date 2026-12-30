import json
from collections.abc import AsyncGenerator
from contextlib import aclosing
from uuid import UUID

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from documind.api.dependencies import Member
from documind.api.pagination import Page, PageRequest, Paging, fetch_page
from documind.api.schemas import (
    CitationView,
    ConversationCreate,
    ConversationUpdate,
    ConversationView,
    Feedback,
    MessageView,
    QuestionRequest,
)
from documind.core.errors import TooManyAttemptsError
from documind.core.settings import ApiSettings
from documind.db.models import Conversation, Message
from documind.modules.conversations import store
from documind.modules.conversations.answering import AnswerService, Event, Question
from documind.providers.rate_limit import RateLimiter

router = APIRouter(tags=["conversations"])


@router.get("/conversations")
async def list_conversations(caller: Member, paging: Paging) -> Page[ConversationView]:
    """Your own conversations, newest first."""
    return await fetch_page(
        caller.db,
        store.conversations_of(caller.reader),
        Conversation.id,
        paging,
        ConversationView,
        newest_first=True,
    )


@router.post("/conversations", status_code=201)
async def create_conversation(body: ConversationCreate, caller: Member) -> ConversationView:
    conversation = await store.create(
        caller.db, caller.reader, body.title, body.collection_ids, body.document_ids
    )
    return ConversationView.model_validate(conversation, from_attributes=True)


@router.delete("/conversations", status_code=204)
async def delete_all_conversations(caller: Member) -> None:
    await store.delete_all(caller.db, caller.reader)


@router.get("/conversations/{conversation_id}")
async def read_conversation(conversation_id: UUID, caller: Member) -> ConversationView:
    conversation = await store.get(caller.db, caller.reader, conversation_id)
    return ConversationView.model_validate(conversation, from_attributes=True)


@router.patch("/conversations/{conversation_id}")
async def update_conversation(
    conversation_id: UUID, body: ConversationUpdate, caller: Member
) -> ConversationView:
    """Rename it, or change what the next questions search."""
    conversation = await store.get(caller.db, caller.reader, conversation_id)
    if body.title is not None:
        conversation.title = body.title
    if body.collection_ids is not None or body.document_ids is not None:
        await store.limit(
            caller.db,
            caller.reader,
            conversation,
            conversation.collection_ids if body.collection_ids is None else body.collection_ids,
            conversation.document_ids if body.document_ids is None else body.document_ids,
        )
    return ConversationView.model_validate(conversation, from_attributes=True)


@router.delete("/conversations/{conversation_id}", status_code=204)
async def delete_conversation(conversation_id: UUID, caller: Member) -> None:
    await caller.db.delete(await store.get(caller.db, caller.reader, conversation_id))


@router.get("/conversations/{conversation_id}/messages")
async def list_messages(
    conversation_id: UUID, caller: Member, paging: Paging, request: Request
) -> Page[MessageView]:
    """Newest first. Answers from documents you can no longer read are redacted."""
    await store.get(caller.db, caller.reader, conversation_id)
    settings: ApiSettings = request.app.state.settings
    page = await fetch_page(
        caller.db,
        store.messages_of(conversation_id, settings.answer_timeout_seconds),
        Message.id,
        paging,
        MessageView,
        newest_first=True,
    )
    await _add_sources(caller, page.items)
    return page


async def _add_sources(caller: Member, messages: list[MessageView]) -> None:
    ids = [message.id for message in messages if message.role == "assistant"]
    hidden = await store.hidden_answers(caller.db, caller.reader, ids)
    by_id = {message.id: message for message in messages}
    for message_id in hidden:
        by_id[message_id].is_redacted = True
        by_id[message_id].content = ""
    for citation, title, is_current in await store.citations_of(caller.db, caller.reader, ids):
        if citation.message_id not in hidden:
            by_id[citation.message_id].citations.append(
                CitationView.model_validate(
                    {**vars(citation), "title": title, "is_current": is_current}
                )
            )


@router.post(
    "/conversations/{conversation_id}/messages",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {}}}},
)
async def ask(
    conversation_id: UUID, body: QuestionRequest, caller: Member, request: Request
) -> StreamingResponse:
    """Ask a question. The answer arrives as server-sent events.

    Close the connection to stop the answer. What was written so far is kept.
    """
    settings: ApiSettings = request.app.state.settings
    limiter: RateLimiter = request.app.state.limiter
    conversation = await store.get(caller.db, caller.reader, conversation_id)
    wait = await limiter.hit(
        f"question:{caller.reader.user_id}",
        limit=settings.questions_per_minute,
        window_seconds=60,
    )
    if wait is not None:
        raise TooManyAttemptsError(wait)
    asked = await store.ask(
        caller.db,
        caller.reader,
        conversation,
        body.content,
        body.client_message_id,
        store.Limits(
            settings.answer_timeout_seconds,
            settings.daily_tokens_per_user,
            settings.daily_tokens_per_organization,
        ),
    )
    accepted = Event(
        "accepted", {"question_id": str(asked.question_id), "answer_id": str(asked.answer_id)}
    )
    if asked.is_repeat:
        page = await fetch_page(
            caller.db,
            store.messages_of(conversation_id, settings.answer_timeout_seconds).where(
                Message.id == asked.answer_id
            ),
            Message.id,
            PageRequest(limit=1),
            MessageView,
        )
        await _add_sources(caller, page.items)
        return _events(_repeated(accepted, page.items[0]))

    answers: AnswerService = request.app.state.answers
    question = Question(
        body.content,
        conversation.id,
        asked,
        tuple(conversation.collection_ids),
        tuple(conversation.document_ids),
    )
    return _events(_answered(accepted, answers.stream(caller.reader, question)))


async def _answered(first: Event, rest: AsyncGenerator[Event]) -> AsyncGenerator[Event]:
    async with aclosing(rest):
        yield first
        async for event in rest:
            yield event


async def _repeated(first: Event, answer: MessageView) -> AsyncGenerator[Event]:
    yield first
    yield Event("saved", answer.model_dump(mode="json"))


def _events(events: AsyncGenerator[Event]) -> StreamingResponse:
    async def lines() -> AsyncGenerator[str]:
        async with aclosing(events):
            async for event in events:
                if event.name is None:
                    yield ": still working\n\n"
                else:
                    data = json.dumps(event.data, ensure_ascii=False)
                    yield f"event: {event.name}\ndata: {data}\n\n"

    return StreamingResponse(lines(), media_type="text/event-stream")


@router.put("/messages/{message_id}/feedback", status_code=204)
async def rate_answer(message_id: UUID, body: Feedback, caller: Member) -> None:
    await store.rate(caller.db, caller.reader, message_id, body.rating, body.comment)
