"""Python view of the tables. Migrations are the source of truth, and a test
fails if the two disagree.

There are deliberately no relationships: loading related rows implicitly would
hide queries, and every query here matters for access control.
"""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import BigInteger, DateTime, FetchedValue, LargeBinary, Text
from sqlalchemy.dialects.postgresql import CITEXT, INET, JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

Role = Literal["admin", "user"]
Visibility = Literal["organization", "restricted"]
AccessMode = Literal["inherit", "restricted"]


class Base(DeclarativeBase):
    type_annotation_map = {
        str: Text,
        bytes: LargeBinary,
        datetime: DateTime(timezone=True),
        dict[str, Any]: JSONB,
        Role: Text,
        Visibility: Text,
        AccessMode: Text,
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
