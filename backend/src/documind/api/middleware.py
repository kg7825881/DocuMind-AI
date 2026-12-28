"""Request correlation, logging, metrics and the final safety net for errors.

Written as plain ASGI rather than ``BaseHTTPMiddleware`` because answers will be
streamed, and the latter interferes with streaming and client disconnects.
"""

import re
import time
from uuid import uuid4

import structlog
from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from documind.api.problems import problem_response
from documind.core.metrics import HTTP_DURATION, HTTP_REQUESTS

logger = structlog.get_logger(__name__)

_SAFE_REQUEST_ID = re.compile(r"[A-Za-z0-9-]{8,64}")
_QUIET_ROUTES = frozenset({"/health/live", "/health/ready", "/metrics"})


def _route_template(scope: Scope) -> str:
    # For routers inside routers, FastAPI's "route" lacks the outer prefix. The full
    # template is in its own context, which a test guards in case it moves.
    full = scope.get("fastapi", {}).get("effective_route_context")
    template: str = getattr(full or scope.get("route"), "path", "unmatched")
    return template


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        supplied = Headers(scope=scope).get("x-request-id", "")
        request_id = supplied if _SAFE_REQUEST_ID.fullmatch(supplied) else str(uuid4())
        scope.setdefault("state", {})["request_id"] = request_id
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(request_id=request_id)

        status = 500
        response_started = False

        async def send_with_headers(message: Message) -> None:
            nonlocal status, response_started
            if message["type"] == "http.response.start":
                status = message["status"]
                response_started = True
                headers = MutableHeaders(scope=message)
                headers["X-Request-ID"] = request_id
                headers["X-Content-Type-Options"] = "nosniff"
                # Answers depend on who is asking, so nothing in between may keep them.
                headers.setdefault("Cache-Control", "no-store")
            await send(message)

        started = time.perf_counter()
        try:
            await self._app(scope, receive, send_with_headers)
        except Exception as error:
            logger.error("unhandled_error", exc_info=error)
            if response_started:
                # Too late to change the status; let the server drop the connection.
                raise
            response = problem_response(
                status=500,
                code="internal_error",
                title="Something went wrong on our side",
                request_id=request_id,
            )
            await response(scope, receive, send_with_headers)
        finally:
            self._record(scope, status, time.perf_counter() - started)
            structlog.contextvars.clear_contextvars()

    @staticmethod
    def _record(scope: Scope, status: int, seconds: float) -> None:
        # The route template, never the raw path: paths contain IDs, which would
        # leak into logs and create unlimited metric labels.
        route = _route_template(scope)
        method = scope["method"]
        HTTP_REQUESTS.labels(method, route, status).inc()
        HTTP_DURATION.labels(method, route).observe(seconds)
        if route not in _QUIET_ROUTES or status >= 500:
            logger.info(
                "request_finished",
                method=method,
                route=route,
                status=status,
                duration_ms=round(seconds * 1000, 1),
            )
