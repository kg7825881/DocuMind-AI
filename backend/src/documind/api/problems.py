"""Error responses in the RFC 9457 ``application/problem+json`` format."""

from http import HTTPStatus
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from documind.core.errors import AppError


def problem_response(
    *,
    status: int,
    code: str,
    title: str,
    request_id: str,
    headers: dict[str, str] | None = None,
    **extra: Any,
) -> JSONResponse:
    return JSONResponse(
        {
            "type": "about:blank",
            "title": title,
            "status": status,
            "code": code,
            "request_id": request_id,
            **extra,
        },
        status_code=status,
        media_type="application/problem+json",
        headers=headers,
    )


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, error: AppError) -> JSONResponse:
        return problem_response(
            status=error.status,
            code=error.code,
            title=error.title,
            request_id=request.state.request_id,
            headers=error.headers,
        )

    @app.exception_handler(HTTPException)
    async def handle_http_error(request: Request, error: HTTPException) -> JSONResponse:
        status = HTTPStatus(error.status_code)
        return problem_response(
            status=status.value,
            code=status.name.lower(),
            title=status.phrase,
            request_id=request.state.request_id,
            headers=dict(error.headers) if error.headers else None,
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request, error: RequestValidationError
    ) -> JSONResponse:
        # Pydantic's details include the submitted value, which may be a password.
        fields = [
            {"field": ".".join(str(part) for part in item["loc"]), "message": item["msg"]}
            for item in error.errors()
        ]
        return problem_response(
            status=422,
            code="validation_failed",
            title="Some fields are invalid",
            request_id=request.state.request_id,
            errors=fields,
        )
