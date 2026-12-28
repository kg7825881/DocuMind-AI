"""Request and response bodies."""

from datetime import datetime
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

from documind.db.models import AccessMode, Role, Visibility
from documind.modules.identity.passwords import MAX_LENGTH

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


class DocumentView(BaseModel):
    id: UUID
    collection_id: UUID
    title: str
    access_mode: AccessMode
    created_at: datetime


class DocumentUpdate(Input):
    title: Title | None = None
    collection_id: UUID | None = None
    access_mode: AccessMode | None = None


class Grants(Input):
    user_ids: Annotated[list[UUID], Field(max_length=1000)]


# --- Audit ---


class AuditEventView(BaseModel):
    id: UUID
    actor_id: UUID | None
    action: str
    target_type: str | None
    target_id: UUID | None
    details: dict[str, Any]
    ip: Annotated[str | None, BeforeValidator(lambda ip: None if ip is None else str(ip))]
    created_at: datetime
