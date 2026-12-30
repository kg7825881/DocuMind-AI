"""Python view of the tables. Migrations are the source of truth, and a test
fails if the two disagree.

There are deliberately no relationships: loading related rows implicitly would
hide queries, and every query here matters for access control.
"""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import DOUBLE_PRECISION, BigInteger, DateTime, FetchedValue, LargeBinary, Text, Uuid
from sqlalchemy.dialects.postgresql import ARRAY, CITEXT, INET, JSONB, TSVECTOR
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from documind.db.vector import HalfVector

Role = Literal["admin", "user"]
Visibility = Literal["organization", "restricted"]
AccessMode = Literal["inherit", "restricted"]
VersionStatus = Literal["queued", "processing", "active", "superseded", "failed"]
JobType = Literal["ingest", "purge", "erase"]
MessageRole = Literal["user", "assistant"]
MessageStatus = Literal["streaming", "complete", "cancelled", "failed"]
Grounding = Literal["grounded", "uncited", "declined"]
Rating = Literal["up", "down"]

# Fixed by the column type, so changing it needs a migration.
EMBEDDING_DIMENSIONS = 1024


class Base(DeclarativeBase):
    type_annotation_map = {
        str: Text,
        bytes: LargeBinary,
        datetime: DateTime(timezone=True),
        dict[str, Any]: JSONB,
        Role: Text,
        Visibility: Text,
        AccessMode: Text,
        VersionStatus: Text,
        JobType: Text,
        MessageRole: Text,
        MessageStatus: Text,
        Grounding: Text,
        Rating: Text,
    }


def _generated_id() -> Mapped[UUID]:
    return mapped_column(primary_key=True, server_default=FetchedValue())


def _generated_time() -> Mapped[datetime]:
    return mapped_column(server_default=FetchedValue())


class Tenant(Base):
    __tablename__ = "tenants"

    id: Mapped[UUID] = _generated_id()
    name: Mapped[str]
    slug: Mapped[str]
    knowledge_epoch: Mapped[int] = mapped_column(BigInteger, server_default=FetchedValue())
    settings: Mapped[dict[str, Any]] = mapped_column(server_default=FetchedValue())
    created_at: Mapped[datetime] = _generated_time()


class User(Base):
    __tablename__ = "users"

    id: Mapped[UUID] = _generated_id()
    email: Mapped[str] = mapped_column(CITEXT)
    display_name: Mapped[str]
    password_hash: Mapped[str]
    created_at: Mapped[datetime] = _generated_time()


class Membership(Base):
    __tablename__ = "memberships"

    tenant_id: Mapped[UUID] = mapped_column(primary_key=True)
    user_id: Mapped[UUID] = mapped_column(primary_key=True)
    role: Mapped[Role]
    is_active: Mapped[bool] = mapped_column(server_default=FetchedValue())
    created_at: Mapped[datetime] = _generated_time()


class Session(Base):
    """One login. Not to be confused with a database session."""

    __tablename__ = "sessions"

    id: Mapped[UUID] = _generated_id()
    tenant_id: Mapped[UUID]
    user_id: Mapped[UUID]
    user_agent: Mapped[str | None]
    created_at: Mapped[datetime] = _generated_time()
    expires_at: Mapped[datetime]
    revoked_at: Mapped[datetime | None]


class RefreshToken(Base):
    __tablename__ = "refresh_tokens"

    token_hash: Mapped[bytes] = mapped_column(primary_key=True)
    tenant_id: Mapped[UUID]
    session_id: Mapped[UUID]
    created_at: Mapped[datetime] = _generated_time()
    used_at: Mapped[datetime | None]


class Invite(Base):
    """A one-time link, either to join or to reset a password."""

    __tablename__ = "invites"

    id: Mapped[UUID] = _generated_id()
    tenant_id: Mapped[UUID]
    purpose: Mapped[str]
    email: Mapped[str] = mapped_column(CITEXT)
    role: Mapped[Role | None]
    user_id: Mapped[UUID | None]
    token_hash: Mapped[bytes]
    created_by: Mapped[UUID | None]
    created_at: Mapped[datetime] = _generated_time()
    expires_at: Mapped[datetime]
    used_at: Mapped[datetime | None]


class AuditEvent(Base):
    __tablename__ = "audit_events"

    id: Mapped[UUID] = _generated_id()
    tenant_id: Mapped[UUID]
    actor_id: Mapped[UUID | None]
    action: Mapped[str]
    target_type: Mapped[str | None]
    target_id: Mapped[UUID | None]
    details: Mapped[dict[str, Any]] = mapped_column(server_default=FetchedValue())
    ip: Mapped[str | None] = mapped_column(INET)
    created_at: Mapped[datetime] = _generated_time()


class Collection(Base):
    __tablename__ = "collections"

    id: Mapped[UUID] = _generated_id()
    tenant_id: Mapped[UUID]
    name: Mapped[str] = mapped_column(CITEXT)
    description: Mapped[str] = mapped_column(server_default=FetchedValue())
    visibility: Mapped[Visibility] = mapped_column(server_default=FetchedValue())
    created_at: Mapped[datetime] = _generated_time()


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[UUID] = _generated_id()
    tenant_id: Mapped[UUID]
    collection_id: Mapped[UUID]
    title: Mapped[str]
    access_mode: Mapped[AccessMode] = mapped_column(server_default=FetchedValue())
    created_at: Mapped[datetime] = _generated_time()
    deleted_at: Mapped[datetime | None]
    purge_after: Mapped[datetime | None]
    # The only version anyone can find or open. Switching it is one atomic change.
    active_version_id: Mapped[UUID | None]


class CollectionGrant(Base):
    __tablename__ = "collection_grants"

    tenant_id: Mapped[UUID]
    collection_id: Mapped[UUID] = mapped_column(primary_key=True)
    user_id: Mapped[UUID] = mapped_column(primary_key=True)
    granted_by: Mapped[UUID]
    created_at: Mapped[datetime] = _generated_time()


class DocumentGrant(Base):
    __tablename__ = "document_grants"

    tenant_id: Mapped[UUID]
    document_id: Mapped[UUID] = mapped_column(primary_key=True)
    user_id: Mapped[UUID] = mapped_column(primary_key=True)
    granted_by: Mapped[UUID]
    created_at: Mapped[datetime] = _generated_time()


class DocumentVersion(Base):
    __tablename__ = "document_versions"

    id: Mapped[UUID] = _generated_id()
    tenant_id: Mapped[UUID]
    document_id: Mapped[UUID]
    version_no: Mapped[int]
    status: Mapped[VersionStatus] = mapped_column(server_default=FetchedValue())
    stage: Mapped[str | None]
    filename: Mapped[str]
    media_type: Mapped[str]
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[bytes]
    # Empty once an old version's file has been removed.
    storage_key: Mapped[str | None]
    # What was read from a PDF or Word file, so that it need not be read again.
    extracted_key: Mapped[str | None]
    page_count: Mapped[int | None]
    chunk_count: Mapped[int | None]
    error_code: Mapped[str | None]
    error_detail: Mapped[str | None]
    idempotency_key: Mapped[str | None]
    uploaded_by: Mapped[UUID]
    created_at: Mapped[datetime] = _generated_time()
    activated_at: Mapped[datetime | None]


class Job(Base):
    __tablename__ = "jobs"

    id: Mapped[UUID] = _generated_id()
    tenant_id: Mapped[UUID]
    type: Mapped[JobType]
    target_id: Mapped[UUID]
    status: Mapped[str] = mapped_column(server_default=FetchedValue())
    # Goes up each time a worker takes the job, so an earlier worker can be recognized.
    attempt: Mapped[int] = mapped_column(server_default=FetchedValue())
    run_after: Mapped[datetime] = _generated_time()
    lease_expires_at: Mapped[datetime | None]
    last_error: Mapped[str | None]
    created_at: Mapped[datetime] = _generated_time()
    finished_at: Mapped[datetime | None]


class Chunk(Base):
    __tablename__ = "chunks"

    id: Mapped[UUID] = _generated_id()
    tenant_id: Mapped[UUID]
    document_id: Mapped[UUID]
    version_id: Mapped[UUID]
    ordinal: Mapped[int]
    content: Mapped[str]
    # Title and headings: searched with the content, but not shown as part of it.
    context_header: Mapped[str]
    heading_path: Mapped[list[str]] = mapped_column(ARRAY(Text))
    line_start: Mapped[int | None]
    line_end: Mapped[int | None]
    page_start: Mapped[int | None]
    page_end: Mapped[int | None]
    row_start: Mapped[int | None]
    row_end: Mapped[int | None]
    token_count: Mapped[int]
    tsv: Mapped[str] = mapped_column(TSVECTOR, server_default=FetchedValue(), deferred=True)


class EmbeddingProfile(Base):
    __tablename__ = "embedding_profiles"

    id: Mapped[UUID] = _generated_id()
    model: Mapped[str]
    dimensions: Mapped[int]
    created_at: Mapped[datetime] = _generated_time()


class ChunkEmbedding(Base):
    __tablename__ = "chunk_embeddings"

    tenant_id: Mapped[UUID]
    chunk_id: Mapped[UUID] = mapped_column(primary_key=True)
    profile_id: Mapped[UUID] = mapped_column(primary_key=True)
    version_id: Mapped[UUID]
    embedding: Mapped[list[float]] = mapped_column(HalfVector(EMBEDDING_DIMENSIONS))


class Conversation(Base):
    """Visible only to the person it belongs to. The database enforces it too."""

    __tablename__ = "conversations"

    id: Mapped[UUID] = _generated_id()
    tenant_id: Mapped[UUID]
    user_id: Mapped[UUID]
    title: Mapped[str] = mapped_column(server_default=FetchedValue())
    # The search is limited to these. Both empty means everything the person can read.
    collection_ids: Mapped[list[UUID]] = mapped_column(ARRAY(Uuid), server_default=FetchedValue())
    document_ids: Mapped[list[UUID]] = mapped_column(ARRAY(Uuid), server_default=FetchedValue())
    created_at: Mapped[datetime] = _generated_time()
    last_message_at: Mapped[datetime] = _generated_time()


class Message(Base):
    __tablename__ = "messages"

    id: Mapped[UUID] = _generated_id()
    tenant_id: Mapped[UUID]
    conversation_id: Mapped[UUID]
    role: Mapped[MessageRole]
    # The question that an answer belongs to.
    question_id: Mapped[UUID | None]
    content: Mapped[str]
    status: Mapped[MessageStatus]
    grounding: Mapped[Grounding | None]
    error_code: Mapped[str | None]
    client_message_id: Mapped[UUID | None]
    created_at: Mapped[datetime] = _generated_time()
    # When the text was removed because a document it cited was erased.
    erased_at: Mapped[datetime | None]


class MessageEvidence(Base):
    """Every passage the model was shown, cited or not. Outlives its document."""

    __tablename__ = "message_evidence"

    tenant_id: Mapped[UUID]
    message_id: Mapped[UUID] = mapped_column(primary_key=True)
    rank: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[UUID]
    version_id: Mapped[UUID]
    score: Mapped[float | None] = mapped_column(DOUBLE_PRECISION)
    was_cited: Mapped[bool]


class MessageCitation(Base):
    __tablename__ = "message_citations"

    tenant_id: Mapped[UUID]
    message_id: Mapped[UUID] = mapped_column(primary_key=True)
    marker: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[UUID]
    version_id: Mapped[UUID]
    version_no: Mapped[int]
    quote: Mapped[str]
    heading_path: Mapped[list[str]] = mapped_column(ARRAY(Text))
    line_start: Mapped[int | None]
    line_end: Mapped[int | None]
    page_start: Mapped[int | None]
    page_end: Mapped[int | None]
    row_start: Mapped[int | None]
    row_end: Mapped[int | None]


class MessageFeedback(Base):
    __tablename__ = "message_feedback"

    message_id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[UUID]
    rating: Mapped[Rating]
    comment: Mapped[str] = mapped_column(server_default=FetchedValue())
    created_at: Mapped[datetime] = _generated_time()


class RagConfig(Base):
    """The exact settings behind an answer. Never changed, so results stay comparable."""

    __tablename__ = "rag_configs"

    id: Mapped[UUID] = _generated_id()
    content_hash: Mapped[bytes]
    settings: Mapped[dict[str, Any]]
    created_at: Mapped[datetime] = _generated_time()


class AnswerRun(Base):
    """How an answer was made: numbers only, never content."""

    __tablename__ = "answer_runs"

    id: Mapped[UUID] = _generated_id()
    tenant_id: Mapped[UUID]
    user_id: Mapped[UUID]
    message_id: Mapped[UUID | None]
    config_id: Mapped[UUID]
    created_at: Mapped[datetime] = _generated_time()
    outcome: Mapped[str]
    error_code: Mapped[str | None]
    model: Mapped[str | None]
    input_tokens: Mapped[int]
    output_tokens: Mapped[int]
    stage_ms: Mapped[dict[str, Any]]
    degraded: Mapped[list[str]] = mapped_column(ARRAY(Text))
    invalid_citations: Mapped[int]
