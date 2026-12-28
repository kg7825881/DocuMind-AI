"""Arranges organizations, people and documents directly in the database."""

from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

from argon2 import PasswordHasher
from sqlalchemy import text

from documind.core.settings import ApiSettings
from documind.db.database import Database
from documind.modules.identity.tokens import AccessClaims, create_access_token

PASSWORD = "violet tractor humming sideways"
_PASSWORD_HASH = PasswordHasher(time_cost=1, memory_cost=64).hash(PASSWORD)


@dataclass(frozen=True)
class Person:
    id: UUID
    tenant_id: UUID
    email: str
    session_id: UUID
    headers: dict[str, str]


class World:
    def __init__(self, owner: Database, settings: ApiSettings) -> None:
        self._owner = owner
        self._settings = settings

    async def sql(self, statement: str, **values: Any) -> Any:
        """Run as the owner. Returns the first column of the first row, if any."""
        async with self._owner.session_without_tenant() as db:
            result = await db.execute(text(statement), values)
            row = result.first() if result.returns_rows else None
            return row[0] if row else None

    async def tenant(self) -> UUID:
        return await self.sql(
            "INSERT INTO tenants (name, slug) VALUES ('Acme', :slug) RETURNING id",
            slug=uuid4().hex,
        )

    async def person(self, tenant_id: UUID, role: str = "user") -> Person:
        email = f"{uuid4().hex}@example.com"
        user_id = await self.sql(
            "INSERT INTO users (email, display_name, password_hash)"
            " VALUES (:email, 'Sam Doe', :hash) RETURNING id",
            email=email,
            hash=_PASSWORD_HASH,
        )
        await self.sql(
            "INSERT INTO memberships (tenant_id, user_id, role) VALUES (:tenant, :user, :role)",
            tenant=tenant_id,
            user=user_id,
            role=role,
        )
        session_id = await self.sql(
            "INSERT INTO sessions (tenant_id, user_id, expires_at)"
            " VALUES (:tenant, :user, now() + interval '1 day') RETURNING id",
            tenant=tenant_id,
            user=user_id,
        )
        token = create_access_token(AccessClaims(user_id, tenant_id, session_id), self._settings)
        return Person(user_id, tenant_id, email, session_id, {"Authorization": f"Bearer {token}"})

    async def collection(self, tenant_id: UUID, visibility: str = "restricted") -> UUID:
        return await self.sql(
            "INSERT INTO collections (tenant_id, name, visibility)"
            " VALUES (:tenant, :name, :visibility) RETURNING id",
            tenant=tenant_id,
            name=uuid4().hex,
            visibility=visibility,
        )

    async def document(
        self,
        tenant_id: UUID,
        collection_id: UUID,
        access_mode: str = "inherit",
        *,
        deleted: bool = False,
        processed: bool = True,
        uploader: Person | None = None,
    ) -> UUID:
        document_id: UUID = await self.sql(
            "INSERT INTO documents (tenant_id, collection_id, title, access_mode, deleted_at)"
            " VALUES (:tenant, :collection, 'Handbook', :mode,"
            "         CASE WHEN :deleted THEN now() END) RETURNING id",
            tenant=tenant_id,
            collection=collection_id,
            mode=access_mode,
            deleted=deleted,
        )
        if processed:
            await self.version(tenant_id, document_id, 1, "active", uploader)
        return document_id

    async def version(
        self,
        tenant_id: UUID,
        document_id: UUID,
        number: int,
        status: str,
        uploader: Person | None = None,
    ) -> UUID:
        """Its storage key is ``{tenant}/{version}``. No file is stored."""
        uploader = uploader or await self.person(tenant_id)
        version_id: UUID = await self.sql(
            "INSERT INTO document_versions (tenant_id, document_id, version_no, status, filename,"
            " media_type, size_bytes, sha256, uploaded_by, activated_at)"
            " VALUES (:tenant, :document, :number, :status, 'handbook.md', 'text/markdown', 5,"
            " sha256(uuid_send(uuidv7())), :uploader,"
            " CASE WHEN :status <> 'failed' THEN now() END) RETURNING id",
            tenant=tenant_id,
            document=document_id,
            number=number,
            status=status,
            uploader=uploader.id,
        )
        await self.sql(
            "UPDATE document_versions SET storage_key = tenant_id || '/' || id WHERE id = :id",
            id=version_id,
        )
        if status == "active":
            await self.sql(
                "UPDATE documents SET active_version_id = :version WHERE id = :document",
                version=version_id,
                document=document_id,
            )
        return version_id

    async def grant(self, kind: str, target_id: UUID, person: Person) -> None:
        await self.sql(
            f"INSERT INTO {kind}_grants (tenant_id, {kind}_id, user_id, granted_by)"  # noqa: S608
            " VALUES (:tenant, :target, :user, :user)",
            tenant=person.tenant_id,
            target=target_id,
            user=person.id,
        )

    async def epoch(self, tenant_id: UUID) -> int:
        return await self.sql("SELECT knowledge_epoch FROM tenants WHERE id = :id", id=tenant_id)

    async def actions(self, tenant_id: UUID) -> list[str]:
        """Audited actions, oldest first."""
        return (
            await self.sql(
                "SELECT array_agg(action ORDER BY id) FROM audit_events WHERE tenant_id = :id",
                id=tenant_id,
            )
            or []
        )
