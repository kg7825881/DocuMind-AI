"""Answers a question step by step, reporting progress as it goes."""

import asyncio
import hashlib
import json
from collections.abc import AsyncGenerator
from contextlib import aclosing
from dataclasses import asdict, dataclass, field
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from documind.core.metrics import ANSWERS, TOKENS
from documind.db.database import Database
from documind.db.models import (
    AnswerRun,
    Document,
    Grounding,
    Message,
    MessageCitation,
    MessageEvidence,
    MessageStatus,
)
from documind.db.models import RagConfig as SavedConfig
from documind.modules.access import Reader, current_reader, readable_documents
from documind.modules.conversations import store
from documind.modules.conversations.citations import CitationReader, Cited, DeclineReader
from documind.modules.conversations.prompting import (
    Turn,
    answer_prompt,
    rewrite_prompt,
    standalone_question,
)
from documind.modules.retrieval.config import RagConfig
from documind.modules.retrieval.retriever import Evidence, Retrieval, Retriever
from documind.modules.retrieval.search import Passage, Scope
from documind.providers.llm import Finished, LanguageModel, ModelError, complete

logger = structlog.get_logger(__name__)

DECLINED = "I could not find this in the documents you can read."
# A quiet connection may be closed by something in between.
_HEARTBEAT_SECONDS = 15


@dataclass(frozen=True)
class Event:
    """One step of progress. ``name`` is None for a heartbeat."""

    name: str | None
    data: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Question:
    text: str
    conversation_id: UUID
    asked: store.Asked
    collection_ids: tuple[UUID, ...]
    document_ids: tuple[UUID, ...] = ()


@dataclass
class _Draft:
    """The answer so far, so that it can be saved whenever it ends."""

    retrieval: Retrieval = field(default_factory=Retrieval)
    citations: CitationReader = field(default_factory=lambda: CitationReader(0))
    text: str = ""
    status: MessageStatus = "complete"
    grounding: Grounding | None = None
    error_code: str | None = None
    model: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0

    def count(self, finished: Finished) -> None:
        self.input_tokens += finished.input_tokens
        self.output_tokens += finished.output_tokens

    @property
    def outcome(self) -> str:
        return self.grounding if self.status == "complete" and self.grounding else self.status


def place(passage: Passage) -> dict[str, Any]:
    """Where a passage is, for showing a source."""
    return {
        "heading_path": list(passage.heading_path),
        **{
            f"{unit}_{side}": getattr(passage, f"{unit}_{side}")
            for unit in ("line", "page", "row")
            for side in ("start", "end")
        },
    }


class AnswerService:
    def __init__(
        self,
        database: Database,
        retriever: Retriever,
        model: LanguageModel,
        rewriter: LanguageModel,
        config: RagConfig,
        *,
        described_models: dict[str, Any],
        timeout_seconds: int,
    ) -> None:
        self._database = database
        self._retriever = retriever
        self._model = model
        self._rewriter = rewriter
        self._config = config
        self._timeout_seconds = timeout_seconds
        self._settings = {**asdict(config), **described_models}
        self._running: set[asyncio.Task[None]] = set()

    def stream(self, reader: Reader, question: Question) -> AsyncGenerator[Event]:
        """Closing this, as a disconnect does, stops the model and saves what there is.

        The answer starts now, even if the person leaves before reading any of it.
        Otherwise it would stay unfinished and block their next question.
        """
        events: asyncio.Queue[Event | None] = asyncio.Queue()
        # A task of its own, so that it can still save after the request is cancelled.
        task = asyncio.create_task(self._run(reader, question, events))
        self._running.add(task)
        task.add_done_callback(self._running.discard)
        return self._listen(task, events)

    @staticmethod
    async def _listen(
        task: asyncio.Task[None], events: asyncio.Queue[Event | None]
    ) -> AsyncGenerator[Event]:
        try:
            while True:
                try:
                    event = await asyncio.wait_for(events.get(), _HEARTBEAT_SECONDS)
                except TimeoutError:
                    event = Event(None)
                if event is None:
                    return
                yield event
        finally:
            task.cancel()

    async def close(self) -> None:
        """Stop running answers and wait until they are saved."""
        running = list(self._running)
        for task in running:
            task.cancel()
        await asyncio.gather(*running, return_exceptions=True)

    async def _run(
        self, reader: Reader, question: Question, events: asyncio.Queue[Event | None]
    ) -> None:
        draft = _Draft()
        closing: Event | None = None
        try:
            try:
                async with asyncio.timeout(self._timeout_seconds):
                    await self._answer(reader, question, draft, events)
            except asyncio.CancelledError:
                draft.status = "cancelled"
            except ModelError as error:
                closing = self._failed(draft, error.code)
            except TimeoutError:
                closing = self._failed(draft, "answer_timeout")
            except Exception as error:
                logger.error("answer_failed", exc_info=error)
                closing = self._failed(draft, "internal_error")
            if draft.status == "complete" and not draft.grounding:
                draft.grounding = "grounded" if draft.citations.markers else "uncited"
            # Stopping an answer that is just being saved must not lose it.
            saving = asyncio.create_task(self._save(reader, question, draft))
            try:
                is_saved = await asyncio.shield(saving)
            except asyncio.CancelledError:
                is_saved = await saving
            if not is_saved:
                closing = Event("error", {"code": "sources_changed", "retry": True})
            events.put_nowait(closing or self._done(draft))
        except Exception as error:
            logger.error("answer_not_saved", exc_info=error)
            events.put_nowait(Event("error", {"code": "internal_error", "retry": True}))
        finally:
            events.put_nowait(None)

    @staticmethod
    def _failed(draft: _Draft, code: str) -> Event:
        draft.status, draft.error_code = "failed", code
        # What was found is still useful to someone who can open the documents.
        sources = [
            {
                "document_id": str(item.passage.document_id),
                "title": item.passage.title,
                **place(item.passage),
            }
            for item in draft.retrieval.evidence
        ]
        can_retry = code != "model_refused"
        return Event("error", {"code": code, "retry": can_retry, "sources": sources})

    @staticmethod
    def _done(draft: _Draft) -> Event:
        return Event(
            "done",
            {
                "grounding": draft.grounding,
                # The answer reached the length limit and stops in the middle.
                "is_cut_off": draft.error_code == "cut_off",
                "degraded": draft.retrieval.degraded,
                "input_tokens": draft.input_tokens,
                "output_tokens": draft.output_tokens,
            },
        )

    async def _answer(
        self,
        reader: Reader,
        question: Question,
        draft: _Draft,
        events: asyncio.Queue[Event | None],
    ) -> None:
        async with self._database.tenant_session(reader.tenant_id, reader.user_id) as db:
            history = await store.earlier_turns(
                db,
                reader,
                question.conversation_id,
                question.asked.question_id,
                self._config.history_messages,
            )
        events.put_nowait(Event("status", {"stage": "searching"}))
        standalone, rewriting_ms = question.text, None
        if history:
            timer = Retrieval()
            with timer.timed("rewrite"):
                standalone = await self._rewrite(question.text, history, draft)
            rewriting_ms = timer.stage_ms["rewrite"]
        draft.retrieval = await self._retriever.find(
            Scope(reader, question.collection_ids, question.document_ids), standalone
        )
        if rewriting_ms is not None:
            draft.retrieval.stage_ms["rewrite"] = rewriting_ms
        evidence = draft.retrieval.evidence
        if not evidence:
            self._decline(draft, events)
            return
        events.put_nowait(Event("status", {"stage": "answering", "passages": len(evidence)}))
        draft.citations = CitationReader(len(evidence))
        await self._write(standalone, evidence, history, draft, events)

    async def _rewrite(self, question: str, history: list[Turn], draft: _Draft) -> str:
        try:
            text, finished = await complete(
                self._rewriter, rewrite_prompt(question, history, self._config)
            )
            draft.count(finished)
        except ModelError as error:
            logger.warning("rewrite_failed", code=error.code)
            text = None
        return standalone_question(question, history, text)

    async def _write(
        self,
        question: str,
        evidence: list[Evidence],
        history: list[Turn],
        draft: _Draft,
        events: asyncio.Queue[Event | None],
    ) -> None:
        prompt = answer_prompt(question, evidence, history, self._config)
        decline = DeclineReader()

        def show(text: str, *, is_last: bool = False) -> None:
            pieces = [*draft.citations.read(text)] if text else []
            if is_last:
                pieces += draft.citations.finish()
            for piece in pieces:
                if isinstance(piece, Cited):
                    source = evidence[piece.passage - 1].passage
                    events.put_nowait(Event("citation", _citation(piece.marker, source)))
                else:
                    draft.text += piece
                    events.put_nowait(Event("delta", {"text": piece}))

        with draft.retrieval.timed("generate"):
            # aclosing ends the request to the model at once if this is cancelled.
            async with aclosing(self._model.stream(prompt)) as stream:
                async for item in stream:
                    if isinstance(item, Finished):
                        draft.count(item)
                        draft.model = item.model
                        if item.was_cut_off:
                            draft.error_code = "cut_off"
                    else:
                        show(decline.read(item))
        show(decline.finish(), is_last=True)
        if decline.declined:
            self._decline(draft, events)
        elif not draft.text:
            raise ModelError("empty_answer")

    @staticmethod
    def _decline(draft: _Draft, events: asyncio.Queue[Event | None]) -> None:
        draft.text, draft.grounding = DECLINED, "declined"
        events.put_nowait(Event("delta", {"text": DECLINED}))

    async def _save(self, reader: Reader, question: Question, draft: _Draft) -> bool:
        """Returns False, keeping no text, if a source became unreadable meanwhile."""
        answer_id = question.asked.answer_id
        evidence = draft.retrieval.evidence
        async with self._database.tenant_session(reader.tenant_id, reader.user_id) as db:
            is_allowed = await self._still_readable(db, reader, evidence)
            if not is_allowed:
                draft.text, draft.grounding = "", None
                draft.status, draft.error_code = "failed", "sources_changed"
            saved = await db.scalar(
                update(Message)
                .where(Message.id == answer_id, Message.status == "streaming")
                .values(
                    content=draft.text,
                    status=draft.status,
                    grounding=draft.grounding,
                    error_code=draft.error_code,
                )
                .returning(Message.id)
            )
            # Nothing to attach these to if the conversation was deleted meanwhile.
            if saved is not None and evidence and is_allowed:
                await self._save_sources(db, reader, answer_id, draft)
            db.add(
                AnswerRun(
                    tenant_id=reader.tenant_id,
                    user_id=reader.user_id,
                    message_id=saved,
                    config_id=await self._saved_config(db),
                    outcome=draft.outcome,
                    error_code=draft.error_code,
                    model=draft.model,
                    input_tokens=draft.input_tokens,
                    output_tokens=draft.output_tokens,
                    stage_ms=draft.retrieval.stage_ms,
                    degraded=draft.retrieval.degraded,
                    invalid_citations=draft.citations.invalid,
                )
            )
        ANSWERS.labels(draft.outcome).inc()
        TOKENS.labels("input").inc(draft.input_tokens)
        TOKENS.labels("output").inc(draft.output_tokens)
        return is_allowed

    @staticmethod
    async def _still_readable(db: AsyncSession, reader: Reader, evidence: list[Evidence]) -> bool:
        wanted = {item.passage.document_id for item in evidence}
        if not wanted:
            return True
        now = await current_reader(db, reader)
        if now is None:
            return False
        readable = await db.scalars(
            readable_documents(now).where(Document.id.in_(wanted)).with_only_columns(Document.id)
        )
        return set(readable) == wanted

    @staticmethod
    async def _save_sources(
        db: AsyncSession, reader: Reader, answer_id: UUID, draft: _Draft
    ) -> None:
        cited = draft.citations.markers
        owner = {"tenant_id": reader.tenant_id, "message_id": answer_id}
        await db.execute(
            insert(MessageEvidence),
            [
                {
                    **owner,
                    "rank": rank,
                    "document_id": item.passage.document_id,
                    "version_id": item.passage.version_id,
                    "score": item.score,
                    "was_cited": rank in cited,
                }
                for rank, item in enumerate(draft.retrieval.evidence, start=1)
            ],
        )
        if cited:
            sources = {
                marker: draft.retrieval.evidence[number - 1].passage
                for number, marker in cited.items()
            }
            await db.execute(
                insert(MessageCitation),
                [
                    {
                        **owner,
                        "marker": marker,
                        "document_id": passage.document_id,
                        "version_id": passage.version_id,
                        "version_no": passage.version_no,
                        "quote": passage.content,
                        **place(passage),
                    }
                    for marker, passage in sources.items()
                ],
            )

    async def _saved_config(self, db: AsyncSession) -> UUID:
        digest = hashlib.sha256(json.dumps(self._settings, sort_keys=True).encode()).digest()
        await db.execute(
            insert(SavedConfig)
            .values(content_hash=digest, settings=self._settings)
            .on_conflict_do_nothing()
        )
        found = await db.scalars(select(SavedConfig.id).where(SavedConfig.content_hash == digest))
        return found.one()


def _citation(marker: int, passage: Passage) -> dict[str, Any]:
    return {
        "marker": marker,
        "document_id": str(passage.document_id),
        "title": passage.title,
        "version_no": passage.version_no,
        "is_current": True,
        "quote": passage.content,
        **place(passage),
    }
