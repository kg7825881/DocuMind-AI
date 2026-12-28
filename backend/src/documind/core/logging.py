"""Structured JSON logging that cannot leak content by accident.

Only fields in ``ALLOWED_FIELDS`` are written. Anything else is dropped and its
*name* reported, so a developer notices without the value reaching the logs.
"""

import logging
import logging.config
import sys
import traceback
from collections.abc import Sequence
from typing import Any

import structlog
from structlog.typing import EventDict, Processor, WrappedLogger

ALLOWED_FIELDS = frozenset(
    {
        # Added by the logging pipeline
        "event",
        "level",
        "logger",
        "timestamp",
        "exception",
        "dropped_fields",
        # Correlation
        "request_id",
        "tenant_id",
        "user_id",
        "job_id",
        "job_type",
        "attempt",
        "count",
        "task_id",
        "task_name",
        # HTTP
        "method",
        "route",
        "status",
        "duration_ms",
        # Operations
        "code",
        "component",
        "environment",
        "error_type",
    }
)


def drop_unlisted_fields(_: WrappedLogger, __: str, event_dict: EventDict) -> EventDict:
    dropped = sorted(
        key for key in event_dict if key not in ALLOWED_FIELDS and not key.startswith("_")
    )
    for key in dropped:
        del event_dict[key]
    if dropped:
        event_dict["dropped_fields"] = dropped
    return event_dict


def describe_exception(exc: BaseException, *, include_message: bool) -> dict[str, Any]:
    """Summarize an exception. Messages can quote user data, so they are opt-in."""
    summary: dict[str, Any] = {
        "type": f"{type(exc).__module__}.{type(exc).__qualname__}",
        "frames": [
            f"{frame.filename}:{frame.lineno} {frame.name}"
            for frame in traceback.extract_tb(exc.__traceback__)
        ],
    }
    if include_message:
        summary["message"] = str(exc)
    cause = exc.__cause__ or (None if exc.__suppress_context__ else exc.__context__)
    if cause is not None:
        summary["cause"] = describe_exception(cause, include_message=include_message)
    return summary


def _exception_processor(*, include_message: bool) -> Processor:
    def process(_: WrappedLogger, __: str, event_dict: EventDict) -> EventDict:
        exc_info = event_dict.pop("exc_info", None)
        if exc_info is True:
            exc_info = sys.exc_info()
        exc = exc_info[1] if isinstance(exc_info, tuple) else exc_info
        if isinstance(exc, BaseException):
            event_dict["exception"] = describe_exception(exc, include_message=include_message)
        return event_dict

    return process


def configure_logging(level: str, *, include_exception_messages: bool) -> None:
    """Send both structlog and standard-library logs through one JSON pipeline."""
    shared: Sequence[Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        _exception_processor(include_message=include_exception_messages),
        drop_unlisted_fields,
    ]
    logging.config.dictConfig(
        {
            "version": 1,
            "disable_existing_loggers": False,
            "formatters": {
                "json": {
                    "()": structlog.stdlib.ProcessorFormatter,
                    "foreign_pre_chain": shared,
                    "processors": [
                        structlog.stdlib.ProcessorFormatter.remove_processors_meta,
                        structlog.processors.JSONRenderer(),
                    ],
                }
            },
            "handlers": {
                "stdout": {
                    "class": "logging.StreamHandler",
                    "stream": "ext://sys.stdout",
                    "formatter": "json",
                }
            },
            # Libraries write free text we cannot filter, such as httpx logging full
            # URLs, so only their warnings are kept.
            "root": {"handlers": ["stdout"], "level": "WARNING"},
            "loggers": {
                "documind": {"level": level},
                # Its messages quote exceptions. The worker logs task results itself.
                "celery.app.trace": {"handlers": [], "propagate": False, "level": "CRITICAL"},
                # Our middleware logs requests; uvicorn's version logs full URLs.
                "uvicorn.access": {"handlers": [], "propagate": False},
                "uvicorn": {"handlers": [], "propagate": True},
                "uvicorn.error": {"handlers": [], "propagate": True},
            },
        }
    )
    structlog.configure(
        processors=[*shared, structlog.stdlib.ProcessorFormatter.wrap_for_formatter],
        wrapper_class=structlog.stdlib.BoundLogger,
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=False,
    )
