"""Uploading, reading, replacing and deleting documents, and controlling access."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import Annotated
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Header, Query, Request
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import FormData

from documind.api.dependencies import Admin, AdminUpload, Member, Uploader
from documind.api.pagination import Page, Paging, fetch_page
from documind.api.schemas import (
    ChunkView,
    DocumentCreate,
    DocumentUpdate,
    DocumentView,
    Grants,
    VersionView,
)
from documind.api.uploads import fields_of, file_of, form_schema, received_form
from documind.core.errors import ForbiddenError, NotFoundError
from documind.db.database import Database
from documind.db.models import Chunk, Document, DocumentVersion, VersionStatus
from documind.modules import access, catalog, documents
from documind.modules.conversations import store
from documind.modules.documents import ReceivedFile
from documind.providers.storage import BlobStorage
from documind.worker.queue import WorkQueue

router = APIRouter(prefix="/documents", tags=["documents"])

IdempotencyKey = Annotated[
    str | None,
    Header(
        alias="Idempotency-Key",
        min_length=8,
        max_length=200,
        description="Repeating an upload with the same key does not create it twice",
    ),
]


def _view(caller: Member) -> "_Viewer":
    return _Viewer(caller.principal.is_admin)


class _Viewer:
    """Shapes a document for the caller. Only admins see processing details."""

    def __init__(self, is_admin: bool) -> None:
        self._is_admin = is_admin

    def __call__(
        self,
        document: Document,
        active: DocumentVersion | None,
        latest: DocumentVersion | None,
    ) -> DocumentView:
        def version(row: DocumentVersion | None) -> VersionView | None:
            return VersionView.model_validate(row, from_attributes=True) if row else None

        shown = active or latest
        return DocumentView(
            id=document.id,
            collection_id=document.collection_id,
            title=document.title,
            access_mode=document.access_mode,
            created_at=document.created_at,
            deleted_at=document.deleted_at,
            purge_after=document.purge_after,
            filename=shown.filename if shown else None,
            media_type=shown.media_type if shown else None,
            size_bytes=shown.size_bytes if shown else None,
            active_version=active.version_no if active else None,
            updated_at=active.activated_at if active else None,
            latest_version=version(latest) if self._is_admin else None,
        )


async def _read(caller: Member, document_id: UUID) -> DocumentView:
    # Save changes, then forget them, because some were made by statements that do not
    # update objects already loaded.
    await caller.db.flush()
    caller.db.expire_all()
    row = await documents.get_with_versions(caller.db, caller.reader, document_id)
    return _view(caller)(*row)


# --- Reading ----------------------------------------------------------------


@router.get("")
async def list_documents(
    caller: Member,
    paging: Paging,
    collection_id: UUID | None = None,
    type: Annotated[str | None, Query(max_length=100, description="Media type")] = None,
    q: Annotated[str | None, Query(max_length=100, description="Text in the title")] = None,
    status: Annotated[
        VersionStatus | None, Query(description="Of the latest version. Admins only")
    ] = None,
    deleted: Annotated[
        bool, Query(description="Deleted documents that can be restored. Admins only")
    ] = False,
    id: Annotated[
        list[UUID] | None, Query(max_length=100, description="Only these, if readable")
    ] = None,
) -> Page[DocumentView]:
    """Documents the caller can read, newest first."""
    if (status or deleted) and not caller.principal.is_admin:
        raise ForbiddenError
    statement = (
        access.deleted_documents(caller.actor.tenant_id)
        if deleted
        else access.readable_documents(caller.reader)
    )
    return await fetch_page(
        caller.db,
        documents.filtered(
            documents.with_versions(statement),
            collection_id=collection_id,
            media_type=type,
            search=q,
            status=status,
            ids=id,
        ),
        Document.id,
        paging,
        _view(caller),
        newest_first=True,
    )


@router.get("/{document_id}")
async def read_document(document_id: UUID, caller: Member) -> DocumentView:
    return await _read(caller, document_id)


@router.get("/{document_id}/content", response_class=StreamingResponse)
async def download(
    document_id: UUID,
    caller: Member,
    request: Request,
    version: Annotated[
        int | None, Query(ge=1, description="For admins, or if an answer of yours cites it")
    ] = None,
) -> StreamingResponse:
    """The original file. Served from here, so that losing access applies at once."""
    _, active, _ = await documents.get_with_versions(caller.db, caller.reader, document_id)
    if version is not None and (active is None or version != active.version_no):
        active = await documents.get_version(caller.db, document_id, version)
        if not caller.principal.is_admin and not await store.has_cited(
            caller.db, caller.reader, active
        ):
            raise NotFoundError
    if active is None:
        raise NotFoundError("This document has not been processed yet")
    storage: BlobStorage = request.app.state.storage
    filename = quote(active.filename, safe="")
    return StreamingResponse(
        await storage.open(documents.stored_file(active)),
        media_type=active.media_type,
        headers={
            # Always a download: an uploaded page must never run on our address.
            "Content-Disposition": f"attachment; filename*=UTF-8''{filename}",
            "Content-Length": str(active.size_bytes),
            "Content-Security-Policy": "sandbox; default-src 'none'",
        },
    )


@router.get("/{document_id}/versions")
async def list_versions(document_id: UUID, caller: Admin) -> list[VersionView]:
    """Every version, newest first."""
    await catalog.get_document(caller.db, caller.reader, document_id)
    versions = await documents.versions_of(caller.db, document_id)
    return [VersionView.model_validate(v, from_attributes=True) for v in versions]


@router.get("/{document_id}/versions/{version_no}/preview")
async def preview(
    document_id: UUID, version_no: int, caller: Admin, paging: Paging
) -> Page[ChunkView]:
    """The passages extracted from a version, to check how well it was read.

    Passages of replaced versions are removed soon after the replacement.
    """
    await catalog.get_document(caller.db, caller.reader, document_id)
    version = await documents.get_version(caller.db, document_id, version_no)
    return await fetch_page(caller.db, documents.chunks_of(version.id), Chunk.id, paging, ChunkView)


# --- Uploading --------------------------------------------------------------


@router.post(
    "",
    status_code=202,
    openapi_extra=form_schema(
        ("collection_id", {"type": "string", "format": "uuid"}),
        ("title", {"type": "string", "description": "Defaults to the file name"}),
        (
            "access_mode",
            {"type": "string", "enum": ["inherit", "restricted"], "default": "inherit"},
        ),
        required=["collection_id"],
    ),
)
async def upload_document(
    request: Request,
    upload: Uploader,
    background: BackgroundTasks,
    idempotency_key: IdempotencyKey = None,
) -> DocumentView:
    """Store a file and queue it for processing. It becomes searchable when active."""
    async with received_form(request) as form:
        fields = fields_of(form, DocumentCreate)
        async with _stored(request, upload, form) as file, upload.transaction() as caller:
            document_id = await documents.find_by_idempotency_key(caller.db, idempotency_key)
            if document_id is None:
                document_id = await documents.create(
                    caller.db,
                    caller.actor,
                    file,
                    collection_id=fields.collection_id,
                    title=fields.title,
                    access_mode=fields.access_mode,
                    idempotency_key=idempotency_key,
                )
            view = await _read(caller, document_id)
    _wake_worker(request, background)
    return view


@router.post("/{document_id}/versions", status_code=202, openapi_extra=form_schema(required=[]))
async def upload_version(
    document_id: UUID,
    request: Request,
    upload: Uploader,
    background: BackgroundTasks,
    idempotency_key: IdempotencyKey = None,
) -> DocumentView:
    """Replace the file. The current version keeps serving until the new one is ready."""
    async with upload.transaction() as caller:  # before receiving a file for nothing
        await catalog.get_document(caller.db, caller.reader, document_id)
    async with (
        received_form(request) as form,
        _stored(request, upload, form) as file,
        upload.transaction() as caller,
    ):
        repeated = await documents.find_by_idempotency_key(caller.db, idempotency_key)
        if repeated != document_id:
            await documents.replace(
                caller.db, caller.actor, caller.reader, document_id, file, idempotency_key
            )
        view = await _read(caller, document_id)
    _wake_worker(request, background)
    return view


@asynccontextmanager
async def _stored(
    request: Request, upload: AdminUpload, form: FormData
) -> AsyncIterator[ReceivedFile]:
    """Check and store the file, removing it again if it ends up unused.

    Stored before the database row exists, so a row never points to a missing file.
    """
    sent = file_of(form)
    received = await run_in_threadpool(
        documents.inspect_file, sent.file, sent.filename or "", upload.tenant_id
    )
    storage: BlobStorage = request.app.state.storage
    await storage.save(received.storage_key, sent.file)
    async with _removed_unless_used(request, upload.tenant_id, received.storage_key):
        yield received


@asynccontextmanager
async def _removed_unless_used(request: Request, tenant_id: UUID, key: str) -> AsyncIterator[None]:
    try:
        yield
    finally:
        # Asks the database, because a commit can succeed even if its answer was lost.
        # The daily sweep is the fallback if this does not get to run.
        database: Database = request.app.state.database
        storage: BlobStorage = request.app.state.storage
        async with database.tenant_session(tenant_id) as db:
            is_used = await documents.is_stored(db, key)
        if not is_used:
            await storage.delete(key)


@router.post("/{document_id}/versions/{version_no}/retry", status_code=202)
async def retry_version(
    document_id: UUID,
    version_no: int,
    caller: Admin,
    request: Request,
    background: BackgroundTasks,
) -> DocumentView:
    """Process a failed version again."""
    await documents.retry(caller.db, caller.actor, caller.reader, document_id, version_no)
    _wake_worker(request, background)
    return await _read(caller, document_id)


@router.post("/{document_id}/versions/{version_no}/restore", status_code=202)
async def restore_version(
    document_id: UUID,
    version_no: int,
    upload: Uploader,
    request: Request,
    background: BackgroundTasks,
) -> DocumentView:
    """Create a new version from the file of an old one."""
    async with upload.transaction() as caller:
        await catalog.get_document(caller.db, caller.reader, document_id)
        old = await documents.get_version(caller.db, document_id, version_no)
        source = documents.stored_file(old)
    storage: BlobStorage = request.app.state.storage
    key = documents.new_storage_key(upload.tenant_id)
    await storage.copy(source, key)
    async with (
        _removed_unless_used(request, upload.tenant_id, key),
        upload.transaction() as caller,
    ):
        await documents.restore_version(
            caller.db, caller.actor, caller.reader, document_id, version_no, key
        )
        view = await _read(caller, document_id)
    _wake_worker(request, background)
    return view


def _wake_worker(request: Request, background: BackgroundTasks) -> None:
    # After the response, and so after the commit. If it fails, the scheduler wakes
    # a worker within a minute.
    queue: WorkQueue = request.app.state.queue
    background.add_task(queue.wake_worker)


# --- Changing and deleting --------------------------------------------------


@router.patch("/{document_id}")
async def update_document(document_id: UUID, body: DocumentUpdate, caller: Admin) -> DocumentView:
    """Rename, move to another collection, or change how access is decided.

    Search keeps using the old title until the next version is processed.
    """
    document = await catalog.get_document(caller.db, caller.reader, document_id)
    await catalog.update_document(
        caller.db,
        caller.actor,
        document,
        title=body.title,
        collection_id=body.collection_id,
        access_mode=body.access_mode,
    )
    return await _read(caller, document_id)


@router.delete("/{document_id}", status_code=204)
async def delete_document(
    document_id: UUID, caller: Admin, request: Request, background: BackgroundTasks
) -> None:
    """Hide a document from everyone immediately. It can be restored for a while."""
    await documents.delete(
        caller.db,
        caller.actor,
        caller.reader,
        document_id,
        retention=timedelta(days=request.app.state.settings.deleted_retention_days),
    )
    _wake_worker(request, background)


@router.post("/{document_id}/restore", status_code=202)
async def restore_document(
    document_id: UUID, caller: Admin, request: Request, background: BackgroundTasks
) -> DocumentView:
    """Undo a deletion. People can read the document again once it is reprocessed."""
    await documents.restore(caller.db, caller.actor, document_id)
    _wake_worker(request, background)
    return await _read(caller, document_id)


@router.get("/{document_id}/grants")
async def read_document_grants(document_id: UUID, caller: Admin) -> Grants:
    await catalog.get_document(caller.db, caller.reader, document_id)
    return Grants(
        user_ids=sorted(await access.granted_user_ids(caller.db, "document", document_id))
    )


@router.put("/{document_id}/grants")
async def replace_document_grants(document_id: UUID, body: Grants, caller: Admin) -> Grants:
    """Replace the full list of people given this document directly."""
    await catalog.get_document(caller.db, caller.reader, document_id)
    await access.replace_grants(caller.db, caller.actor, "document", document_id, body.user_ids)
    return Grants(
        user_ids=sorted(await access.granted_user_ids(caller.db, "document", document_id))
    )
