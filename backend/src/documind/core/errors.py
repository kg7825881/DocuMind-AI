"""Errors that are safe to show to API clients."""


class AppError(Exception):
    """An expected failure. ``code`` is a stable identifier clients can rely on."""

    status: int = 400
    code: str = "bad_request"
    title: str = "The request could not be completed"

    headers: dict[str, str] | None = None

    def __init__(self, title: str | None = None, *, code: str | None = None) -> None:
        self.title = title or self.title
        self.code = code or self.code
        super().__init__(self.title)


class UnauthorizedError(AppError):
    status = 401
    code = "unauthorized"
    title = "Sign in to continue"
    headers = {"WWW-Authenticate": "Bearer"}


class ForbiddenError(AppError):
    """The role is wrong for the endpoint. Hidden resources use ``NotFoundError``."""

    status = 403
    code = "forbidden"
    title = "You do not have permission to do this"


class NotFoundError(AppError):
    status = 404
    code = "not_found"
    title = "Not found"


class ConflictError(AppError):
    status = 409
    code = "conflict"


class InvalidInputError(AppError):
    status = 422
    code = "validation_failed"


class TooManyAttemptsError(AppError):
    status = 429
    code = "too_many_attempts"
    title = "Too many attempts. Try again later"

    def __init__(self, retry_after_seconds: int) -> None:
        super().__init__()
        self.headers = {"Retry-After": str(retry_after_seconds)}


class ServiceUnavailableError(AppError):
    status = 503
    code = "service_unavailable"
    title = "A required service is unavailable"
