"""The life of a document: uploading, replacing, deleting and restoring."""

import hashlib
import re
from collections.abc import Collection as AbstractCollection
from dataclasses import dataclass
from datetime import timedelta
from pathlib import PurePosixPath
from typing import IO
from uuid import UUID, uuid4

from sqlalchemy import Select, func, select, true, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from documind.core.errors import AppError, ConflictError, InvalidInputError, NotFoundError
from documind.db.models import AccessMode, Chunk, Document, DocumentVersion
from documind.modules import audit, jobs
from documind.modules.access import (
    Reader,
    bump_knowledge_epoch,
    deleted_documents,
    readable_documents,
)
from documind.modules.audit import Actor

_PDF = "application/pdf"
_DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
MEDIA_TYPES = {
    ".csv": "text/csv",
    ".docx": _DOCX,
    ".markdown": "text/markdown",
    ".md": "text/markdown",
    ".pdf": _PDF,
    ".txt": "text/plain",
}
# How these files begin. Anything else must be text. PDF allows some bytes before it.
_SIGNATURES = {_PDF: b"%PDF-", _DOCX: b"PK\x03\x04"}
_PDF_HEADER_WITHIN = 1024
# Worth keeping what was read, instead of reading the file again.
SLOW_TO_READ = frozenset(_SIGNATURES)

ActiveVersion = aliased(DocumentVersion, name="active_version")
LatestVersion = aliased(DocumentVersion, name="latest_version")


class UnsupportedFileError(AppError):
    status = 415
    code = "unsupported_file"
    title = "This file type is not supported"


# --- Receiving a file -------------------------------------------------------


@dataclass(frozen=True)
class ReceivedFile:
    """A checked file. ``storage_key`` is random: the user's name is only for display."""

    filename: str
    media_type: str
    size_bytes: int
    sha256: bytes
    storage_key: str


def inspect_file(file: IO[bytes], filename: str, tenant_id: UUID) -> ReceivedFile:
    """Decide the type from the extension and content, never from what the browser says."""
    # Some browsers send a whole path. Control characters could disguise a name.
    name = re.sub(r"[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]", "", filename)
    name = name.replace("\\", "/").rpartition("/")[2].strip()
    suffix = PurePosixPath(name).suffix.lower()
    if suffix not in MEDIA_TYPES or len(name) > 255:
        raise UnsupportedFileError(f"Upload one of these types: {', '.join(sorted(MEDIA_TYPES))}")

    file.seek(0)
    digest = hashlib.sha256()
    size = 0
    media_type = MEDIA_TYPES[suffix]
    start = file.read(_PDF_HEADER_WITHIN)
    file.seek(0)
    signature = _SIGNATURES.get(media_type)
    if signature is not None and start:
        matches = signature in start if media_type == _PDF else start.startswith(signature)
        if not matches:
            raise UnsupportedFileError(f"This is not a {suffix} file, despite its name")
    may_contain_zeros = signature is not None or start[:2] in (b"\xff\xfe", b"\xfe\xff")
    while piece := file.read(1024 * 1024):
        # Text never contains zero bytes, unless it is UTF-16. Programs and images do.
        if b"\x00" in piece and not may_contain_zeros:
            raise UnsupportedFileError("This is not a text file, despite its name")
        digest.update(piece)
        size += len(piece)
    file.seek(0)
    if size == 0:
        raise InvalidInputError("This file is empty", code="empty_file")
    return ReceivedFile(name, media_type, size, digest.digest(), new_storage_key(tenant_id))


def new_storage_key(tenant_id: UUID) -> str:
    return f"{tenant_id}/{uuid4().hex}"


# --- Reading ----------------------------------------------------------------


def with_versions(
    documents: Select[Document],
) -> Select[Document, DocumentVersion | None, DocumentVersion | None]:
    """Add the active version and the most recent one, which may still be processing."""
    latest = (
        select(DocumentVersion.id)
        .where(DocumentVersion.document_id == Document.id)
        .order_by(DocumentVersion.version_no.desc())
        .limit(1)
        .correlate(Document)
        .scalar_subquery()
    )
    return (
        documents.add_columns(ActiveVersion, LatestVersion)
        .join(ActiveVersion, ActiveVersion.id == Document.active_version_id, isouter=True)
        .join(LatestVersion, LatestVersion.id == latest, isouter=True)
    )


async def get_with_versions(
    db: AsyncSession, reader: Reader, document_id: UUID
) -> tuple[Document, DocumentVersion | None, DocumentVersion | None]:
    row = (
        await db.execute(
            with_versions(readable_documents(reader)).where(Document.id == document_id)
        )
    ).one_or_none()
    if row is None:
        raise NotFoundError
    return row[0], row[1], row[2]


async def get_version(db: AsyncSession, document_id: UUID, version_no: int) -> DocumentVersion:
    """The caller has already checked that the document is readable."""
    version = await db.scalar(
        select(DocumentVersion).where(
            DocumentVersion.document_id == document_id, DocumentVersion.version_no == version_no
        )
    )
    if version is None:
        raise NotFoundError
    return version


async def versions_of(db: AsyncSession, document_id: UUID) -> list[DocumentVersion]:
    return list(
        await db.scalars(
            select(DocumentVersion)
            .where(DocumentVersion.document_id == document_id)
            .order_by(DocumentVersion.version_no.desc())
        )
    )


async def is_stored(db: AsyncSession, storage_key: str) -> bool:
    """Whether any version uses this file."""
    found = await db.scalar(
        select(DocumentVersion.id).where(DocumentVersion.storage_key == storage_key)
    )
    return found is not None


def chunks_of(version_id: UUID) -> Select[Chunk]:
    return select(Chunk).where(Chunk.version_id == version_id)


async def _lock(db: AsyncSession, documents: Select[Document], document_id: UUID) -> Document:
    """Lock the document, so that changes to it happen one at a time."""
    document = await db.scalar(
        documents.where(Document.id == document_id)
        .with_for_update(of=Document)
        .execution_options(populate_existing=True)
    )
    if document is None:
        raise NotFoundError
    return document


# --- Uploading --------------------------------------------------------------


async def find_by_idempotency_key(db: AsyncSession, key: str | None) -> UUID | None:
    """The document created by an earlier upload with this key, if there was one."""
    if key is None:
        return None
    return await db.scalar(
        select(DocumentVersion.document_id).where(DocumentVersion.idempotency_key == key)
    )


async def create(
    db: AsyncSession,
    actor: Actor,
    file: ReceivedFile,
    *,
    collection_id: UUID,
    title: str | None,
    access_mode: AccessMode,
    idempotency_key: str | None,
) -> UUID:
    document = Document(
        tenant_id=actor.tenant_id,
        collection_id=collection_id,
        title=(title or PurePosixPath(file.filename).stem)[:300],
        access_mode=access_mode,
    )
    db.add(document)
    try:
        await db.flush()
    except IntegrityError as error:
        raise InvalidInputError(
            "That collection does not exist", code="unknown_collection"
        ) from error
    version = await _add_version(db, actor, document.id, 1, file, idempotency_key)
    audit.record(
        db, actor, "document.uploaded", ("document", document.id), version=version.version_no
    )
    return document.id


async def replace(
    db: AsyncSession,
    actor: Actor,
    reader: Reader,
    document_id: UUID,
    file: ReceivedFile,
    idempotency_key: str | None,
) -> None:
    """Add a version. The current one keeps serving until this one is ready."""
    document = await _lock(db, readable_documents(reader), document_id)
    latest = await _latest_version(db, document.id)
    if latest.sha256 == file.sha256 and latest.status != "failed":
        raise ConflictError(
            "This file is identical to the latest version", code="identical_content"
        )
    version = await _add_version(
        db, actor, document.id, latest.version_no + 1, file, idempotency_key
    )
    audit.record(
        db, actor, "document.replaced", ("document", document.id), version=version.version_no
    )


async def _latest_version(db: AsyncSession, document_id: UUID) -> DocumentVersion:
    return (
        await db.scalars(
            select(DocumentVersion)
            .where(DocumentVersion.document_id == document_id)
            .order_by(DocumentVersion.version_no.desc())
            .limit(1)
        )
    ).one()


async def _add_version(
    db: AsyncSession,
    actor: Actor,
    document_id: UUID,
    version_no: int,
    file: ReceivedFile,
    idempotency_key: str | None = None,
) -> DocumentVersion:
    version = DocumentVersion(
        tenant_id=actor.tenant_id,
        document_id=document_id,
        version_no=version_no,
        filename=file.filename,
        media_type=file.media_type,
        size_bytes=file.size_bytes,
        sha256=file.sha256,
        storage_key=file.storage_key,
        idempotency_key=idempotency_key,
        uploaded_by=actor.user_id,
    )
    db.add(version)
    try:
        await db.flush()
    except IntegrityError as error:
        raise ConflictError(
            "The same upload is already in progress", code="duplicate_request"
        ) from error
    await jobs.add(db, actor.tenant_id, "ingest", version.id)
    return version


async def retry(
    db: AsyncSession, actor: Actor, reader: Reader, document_id: UUID, version_no: int
) -> None:
    document = await _lock(db, readable_documents(reader), document_id)
    version = await get_version(db, document.id, version_no)
    if version.status != "failed":
        raise ConflictError("Only a failed version can be retried", code="not_failed")
    if version.storage_key is None:
        raise _file_removed()
    await _requeue(db, actor, [version.id])
    audit.record(
        db, actor, "document.version_retried", ("document", document.id), version=version_no
    )


async def _requeue(db: AsyncSession, actor: Actor, version_ids: list[UUID]) -> None:
    for version_id in version_ids:
        await jobs.add(db, actor.tenant_id, "ingest", version_id)
    await db.execute(
        update(DocumentVersion)
        .where(DocumentVersion.id.in_(version_ids))
        .values(status="queued", stage=None, error_code=None, error_detail=None)
    )


async def restore_version(
    db: AsyncSession,
    actor: Actor,
    reader: Reader,
    document_id: UUID,
    version_no: int,
    copied_key: str,
) -> None:
    """Make a new version from an old file, so that history only ever grows."""
    document = await _lock(db, readable_documents(reader), document_id)
    old = await get_version(db, document.id, version_no)
    if old.id == document.active_version_id:
        raise ConflictError("This version is already active", code="already_active")
    latest = await _latest_version(db, document.id)
    file = ReceivedFile(old.filename, old.media_type, old.size_bytes, old.sha256, copied_key)
    version = await _add_version(db, actor, document.id, latest.version_no + 1, file)
    audit.record(
        db,
        actor,
        "document.version_restored",
        ("document", document.id),
        version=version.version_no,
        restored_from=version_no,
    )


def stored_file(version: DocumentVersion) -> str:
    if version.storage_key is None:
        raise _file_removed()
    return version.storage_key


def _file_removed() -> ConflictError:
    return ConflictError("The file of this version is no longer kept", code="file_removed")


# --- Deleting ---------------------------------------------------------------


async def delete(
    db: AsyncSession, actor: Actor, reader: Reader, document_id: UUID, *, retention: timedelta
) -> None:
    """Hide the document from everyone at once. Its data is removed in the background."""
    await bump_knowledge_epoch(db, actor.tenant_id)
    document = await _lock(db, readable_documents(reader), document_id)
    unfinished = (
        await db.scalars(
            select(DocumentVersion.id).where(
                DocumentVersion.document_id == document.id,
                DocumentVersion.status.in_(("queued", "processing")),
            )
        )
    ).all()
    # A worker in the middle of one of these finds its lease gone and stops.
    await jobs.cancel(db, "ingest", unfinished)
    await db.execute(
        update(DocumentVersion)
        .where(
            DocumentVersion.document_id == document.id,
            DocumentVersion.status.in_(("queued", "processing", "active")),
        )
        .values(status="superseded", stage=None)
    )
    document.active_version_id = None
    document.deleted_at = func.now()
    document.purge_after = func.now() + retention
    await db.flush()
    await jobs.add(db, actor.tenant_id, "purge", document.id)
    await jobs.add(db, actor.tenant_id, "erase", document.id, delay=retention)
    audit.record(db, actor, "document.deleted", ("document", document.id))


async def restore(db: AsyncSession, actor: Actor, document_id: UUID) -> None:
    """Undo a deletion. The document returns once it has been processed again."""
    await bump_knowledge_epoch(db, actor.tenant_id)
    document = await _lock(db, deleted_documents(actor.tenant_id), document_id)
    document.deleted_at = document.purge_after = None
    await db.flush()
    await jobs.cancel(db, "erase", [document.id])
    # The version that was active, and any newer one that was still being processed.
    last_active = (
        select(func.coalesce(func.max(DocumentVersion.version_no), 0))
        .where(
            DocumentVersion.document_id == document.id, DocumentVersion.activated_at.is_not(None)
        )
        .scalar_subquery()
    )
    wanted = await db.scalars(
        select(DocumentVersion.id)
        .where(
            DocumentVersion.document_id == document.id,
            DocumentVersion.version_no >= last_active,
            DocumentVersion.status == "superseded",
            DocumentVersion.storage_key.is_not(None),
        )
        .order_by(DocumentVersion.version_no)
    )
    await _requeue(db, actor, list(wanted))
    audit.record(db, actor, "document.restored", ("document", document.id))


def filtered(
    documents: Select[Document, DocumentVersion | None, DocumentVersion | None],
    *,
    collection_id: UUID | None,
    media_type: str | None,
    search: str | None,
    status: str | None,
    ids: AbstractCollection[UUID] | None = None,
) -> Select[Document, DocumentVersion | None, DocumentVersion | None]:
    shown_type = func.coalesce(ActiveVersion.media_type, LatestVersion.media_type)
    return documents.where(
        Document.collection_id == collection_id if collection_id else true(),
        shown_type == media_type if media_type else true(),
        Document.title.icontains(search, autoescape=True) if search else true(),
        LatestVersion.status == status if status else true(),
        Document.id.in_(ids) if ids else true(),
    )
