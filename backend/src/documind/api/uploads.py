"""Reads an uploaded form without trusting its declared size or type."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ValidationError
from starlette.datastructures import FormData, UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser

from documind.core.errors import AppError, InvalidInputError
from documind.core.settings import ApiSettings

# Room for the other fields and the separators between them.
_FORM_OVERHEAD_BYTES = 64 * 1024


class FileTooLargeError(AppError):
    status = 413
    code = "file_too_large"


@asynccontextmanager
async def received_form(request: Request) -> AsyncIterator[FormData]:
    """Parse the form, stopping as soon as it exceeds the limit."""
    settings: ApiSettings = request.app.state.settings
    limit = settings.max_upload_bytes
    too_large = FileTooLargeError(f"Files can be at most {limit // (1024 * 1024)} MB")

    async def limited() -> AsyncIterator[bytes]:
        received = 0
        async for piece in request.stream():
            received += len(piece)
            if received > limit + _FORM_OVERHEAD_BYTES:
                raise too_large
            yield piece

    if not request.headers.get("content-type", "").startswith("multipart/form-data"):
        raise InvalidInputError("Send the file as multipart/form-data")
    parser = MultiPartParser(
        request.headers,
        limited(),  # type: ignore[arg-type]  # any async iterator works
        max_files=1,
        max_fields=10,
    )
    try:
        form = await parser.parse()
    except (MultiPartException, KeyError) as error:
        raise InvalidInputError("The form could not be read") from error
    try:
        file = form.get("file")
        if isinstance(file, UploadFile) and (file.size or 0) > limit:
            raise too_large
        yield form
    finally:
        await form.close()


def file_of(form: FormData) -> UploadFile:
    file = form.get("file")
    if not isinstance(file, UploadFile) or not file.filename:
        raise InvalidInputError("Choose a file to upload", code="file_missing")
    return file


def fields_of[Fields: BaseModel](form: FormData, model: type[Fields]) -> Fields:
    """Check the remaining fields in the same way as a JSON body."""
    try:
        return model.model_validate({k: v for k, v in form.items() if k != "file"})
    except ValidationError as error:
        details = [{**item, "loc": ("body", *item["loc"])} for item in error.errors()]
        raise RequestValidationError(details) from error


def form_schema(*fields: tuple[str, dict[str, Any]], required: list[str]) -> dict[str, Any]:
    """Describes the form for the API page, since FastAPI does not read it itself."""
    properties = {"file": {"type": "string", "format": "binary"}, **dict(fields)}
    schema = {"type": "object", "properties": properties, "required": ["file", *required]}
    return {
        "requestBody": {"required": True, "content": {"multipart/form-data": {"schema": schema}}}
    }
