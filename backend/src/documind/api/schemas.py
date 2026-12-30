"""Request and response bodies."""

from datetime import date, datetime
from typing import Annotated, Any
from uuid import UUID

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    EmailStr,
    Field,
    SecretStr,
    StringConstraints,
)

from documind.db.models import (
    AccessMode,
    Grounding,
    MessageRole,
    MessageStatus,
    Rating,
    Role,
    VersionStatus,
    Visibility,
)
from documind.modules.identity.passwords import MAX_LENGTH
from documind.providers.status import ServiceStatus

Email = Annotated[EmailStr, Field(max_length=254)]
# Strength is checked by the service, which can explain what is wrong.
Password = Annotated[SecretStr, Field(min_length=1, max_length=MAX_LENGTH)]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
DisplayName = Annotated[Text, Field(max_length=100)]
CollectionName = Annotated[Text, Field(max_length=100)]
Description = Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)]
Title = Annotated[Text, Field(max_length=300)]


class Input(BaseModel):
    # A misspelt field is an error, not a change that silently does nothing.
    model_config = ConfigDict(extra="forbid")


# --- Authentication ---


class LoginRequest(Input):
    email: Email
    password: Password


class AccessToken(BaseModel):
    access_token: str
    token_type: str = "bearer"  # noqa: S105 - the scheme name, not a secret
    expires_in: int


class AcceptLinkRequest(Input):
    token: Annotated[str, Field(max_length=200)]
    password: Password
    display_name: DisplayName | None = Field(
        default=None, description="Required to join, ignored when resetting a password"
    )


class ChangePasswordRequest(Input):
    current_password: Password
    new_password: Password


# --- Users ---


class UserView(BaseModel):
    id: UUID
    email: str
    display_name: str
    role: Role
    is_active: bool


class Organization(BaseModel):
    id: UUID
    name: str


class Me(BaseModel):
    id: UUID
    email: str
    display_name: str
    role: Role
    organization: Organization


class UserUpdate(Input):
    role: Role | None = None
    is_active: bool | None = None


class InviteRequest(Input):
    email: Email
    role: Role = "user"


class InviteView(BaseModel):
    id: UUID
    email: str
    role: Role
    created_at: datetime
    expires_at: datetime


class OneTimeLink(BaseModel):
    id: UUID
    email: str
    expires_at: datetime
    token: str = Field(description="Shown only once. Send it to the person privately")


# --- Collections and documents ---


class CollectionView(BaseModel):
    id: UUID
    name: str
    description: str
    visibility: Visibility
    created_at: datetime


class CollectionCreate(Input):
    name: CollectionName
    description: Description = ""
    # Closed unless opened on purpose.
    visibility: Visibility = "restricted"


class CollectionUpdate(Input):
    name: CollectionName | None = None
    description: Description | None = None
    visibility: Visibility | None = None


class VersionView(BaseModel):
    version_no: int
    status: VersionStatus
    stage: str | None
    filename: str
    media_type: str
    size_bytes: int
    page_count: int | None
    chunk_count: int | None
    error_code: str | None
    error_detail: str | None
    created_at: datetime
    activated_at: datetime | None


class DocumentView(BaseModel):
    id: UUID
    collection_id: UUID
    title: str
    access_mode: AccessMode
    created_at: datetime
    filename: str | None
    media_type: str | None
    size_bytes: int | None
    active_version: int | None
    updated_at: datetime | None
    latest_version: VersionView | None = Field(description="Shown to admins only")
    deleted_at: datetime | None
    purge_after: datetime | None


class ChunkView(BaseModel):
    id: UUID
    ordinal: int
    heading_path: list[str]
    line_start: int | None
    line_end: int | None
    page_start: int | None
    page_end: int | None
    row_start: int | None
    row_end: int | None
    token_count: int
    content: str


class DocumentCreate(Input):
    collection_id: UUID
    title: Title | None = None
    access_mode: AccessMode = "inherit"


class DocumentUpdate(Input):
    title: Title | None = None
    collection_id: UUID | None = None
    access_mode: AccessMode | None = None


class Grants(Input):
    user_ids: Annotated[list[UUID], Field(max_length=1000)]


# --- Conversations ---


class ConversationView(BaseModel):
    id: UUID
    title: str
    collection_ids: list[UUID]
    document_ids: list[UUID]
    created_at: datetime
    last_message_at: datetime


class ConversationCreate(Input):
    title: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] = Field(
        default="", description="Defaults to the first question"
    )
    collection_ids: Annotated[list[UUID], Field(max_length=100)] = Field(
        default=[],
        description="Search only these and the chosen documents. If both are empty,"
        " everything you can read",
    )
    document_ids: Annotated[list[UUID], Field(max_length=100)] = []


class ConversationUpdate(Input):
    """What is left out stays as it is."""

    title: Annotated[Text, Field(max_length=200)] | None = None
    collection_ids: Annotated[list[UUID], Field(max_length=100)] | None = None
    document_ids: Annotated[list[UUID], Field(max_length=100)] | None = None


class QuestionRequest(Input):
    content: Annotated[Text, Field(max_length=4000)]
    client_message_id: UUID = Field(
        description="Choose a new one per question. Repeating it returns the saved answer"
    )


class CitationView(BaseModel):
    marker: int = Field(description="The number in [S1], [S2], and so on")
    document_id: UUID
    title: str
    version_no: int
    is_current: bool = Field(description="False if the document has been replaced since")
    quote: str
    heading_path: list[str]
    line_start: int | None
    line_end: int | None
    page_start: int | None
    page_end: int | None
    row_start: int | None
    row_end: int | None


class MessageView(BaseModel):
    id: UUID
    role: MessageRole
    question_id: UUID | None = Field(description="The question that an answer belongs to")
    content: str
    status: MessageStatus
    grounding: Grounding | None
    error_code: str | None
    created_at: datetime
    rating: Rating | None
    is_redacted: bool = Field(
        default=False, description="Hidden, because you can no longer read a document it used"
    )
    citations: list[CitationView] = []


class Feedback(Input):
    rating: Rating
    comment: Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)] = Field(
        default="", description="Admins can read this"
    )


# --- Administration ---


class FailureView(BaseModel):
    document_id: UUID
    title: str
    version_no: int
    active_version: int | None = Field(description="Still served, if an update is what failed")
    error_detail: str | None
    failed_at: datetime


class OverviewView(BaseModel):
    documents_ready: int
    documents_processing: int
    documents_failed: int
    documents_deleted: int = Field(description="Can still be restored")
    collections: int
    people: int
    failures: list[FailureView] = Field(description="The ten newest")


class TotalsView(BaseModel):
    questions: int
    grounded: int
    uncited: int
    declined: int
    cancelled: int
    failed: int
    input_tokens: int
    output_tokens: int


class DayView(BaseModel):
    date: date
    totals: TotalsView


class LatencyView(BaseModel):
    median: float
    p95: float


class CommentView(BaseModel):
    rating: Rating
    comment: str
    grounding: Grounding | None
    created_at: datetime


class UsageView(BaseModel):
    days: list[DayView] = Field(description="Every day of the period, in UTC")
    totals: TotalsView
    people: int = Field(description="Who asked at least one question")
    degraded: int = Field(description="Questions answered while a search service was down")
    search: LatencyView | None = Field(description="Milliseconds from question to evidence")
    answer: LatencyView | None = Field(description="Milliseconds until the answer was complete")
    rated_up: int
    rated_down: int
    comments: list[CommentView] = Field(description="The 50 newest, without who or what")


class CitedDocumentView(BaseModel):
    document_id: UUID
    title: str
    answers: int


class DocumentUsageView(BaseModel):
    most_cited: list[CitedDocumentView]
    never_cited: list[CitedDocumentView] = Field(description="The ten oldest")
    never_cited_total: int


class ServiceView(BaseModel):
    name: str
    status: ServiceStatus


class QueueView(BaseModel):
    waiting: int
    running: int
    oldest_waiting_seconds: float | None = Field(description="Of jobs that are due")


class HealthView(BaseModel):
    services: list[ServiceView]
    queue: QueueView


class AuditEventView(BaseModel):
    id: UUID
    actor_id: UUID | None
    actor_name: str | None = Field(default=None, description="None for operator commands")
    action: str
    target_type: str | None
    target_id: UUID | None
    target_name: str | None = Field(default=None, description="As it is now, if it still exists")
    details: dict[str, Any]
    ip: Annotated[str | None, BeforeValidator(lambda ip: None if ip is None else str(ip))]
    created_at: datetime
