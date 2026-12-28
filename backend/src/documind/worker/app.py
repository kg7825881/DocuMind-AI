"""Celery application for background jobs.

Redis only delivers messages. The ``jobs`` table holds the true state of each job, so
messages carry nothing and losing one costs at most a minute.
"""

import time
from typing import Any

import structlog
from celery import Celery, Task
from celery.schedules import crontab
from celery.signals import setup_logging, task_failure, task_postrun, task_prerun, worker_ready

from documind.core.logging import configure_logging
from documind.core.settings import Settings, get_settings

logger = structlog.get_logger(__name__)

TASK_TIME_LIMIT_SECONDS = 30 * 60


def create_celery(settings: Settings) -> Celery:
    app = Celery("documind", broker=settings.broker_url.get_secret_value())
    app.conf.update(
        include=["documind.worker.tasks"],
        task_default_queue="default",
        task_ignore_result=True,
        task_serializer="json",
        accept_content=["json"],
        timezone="UTC",
        # A task is acknowledged after it finishes, so a crash redelivers it.
        task_acks_late=True,
        task_reject_on_worker_lost=True,
        worker_prefetch_multiplier=1,
        task_time_limit=TASK_TIME_LIMIT_SECONDS,
        task_soft_time_limit=TASK_TIME_LIMIT_SECONDS - 60,
        # Must exceed the time limit, or Redis redelivers tasks still running.
        broker_transport_options={
            "visibility_timeout": TASK_TIME_LIMIT_SECONDS * 2,
            "socket_connect_timeout": 2,
        },
        broker_connection_retry_on_startup=True,
        # Messages expire before the next one, so none pile up while workers are down.
        beat_schedule={
            "find-due-jobs": {
                "task": "jobs.run_next",
                "schedule": 60.0,
                "options": {"expires": 55},
            },
            "housekeeping": {
                "task": "maintenance.clean_up",
                "schedule": crontab(hour="3", minute="30"),
                "options": {"expires": 12 * 60 * 60},
            },
        },
    )
    return app


@setup_logging.connect
def _configure_worker_logging(**_: Any) -> None:
    settings = get_settings()
    configure_logging(settings.log_level, include_exception_messages=not settings.is_deployed)


@worker_ready.connect
def _log_ready(**_: Any) -> None:
    logger.info("worker_ready")


@task_prerun.connect
def _start_task_context(task_id: str, task: Task, **_: Any) -> None:
    structlog.contextvars.clear_contextvars()
    structlog.contextvars.bind_contextvars(task_id=task_id, task_name=task.name)
    task.request.started_at = time.perf_counter()


@task_failure.connect
def _log_failure(exception: BaseException, **_: Any) -> None:
    logger.error("task_failed", exc_info=exception)


@task_postrun.connect
def _log_finished(task: Task, state: str | None = None, **_: Any) -> None:
    seconds = time.perf_counter() - task.request.started_at
    logger.info("task_finished", status=state, duration_ms=round(seconds * 1000, 1))
    structlog.contextvars.clear_contextvars()


def __getattr__(name: str) -> Celery:
    """Build ``celery_app`` on first use, so importing this module needs no settings."""
    if name == "celery_app":
        app = create_celery(get_settings())
        globals()["celery_app"] = app
        return app
    raise AttributeError(name)
