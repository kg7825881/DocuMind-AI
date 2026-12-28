"""Lets the API tell a worker that there is something to do."""

import structlog
from kombu.exceptions import OperationalError

from documind.core.settings import Settings
from documind.worker.app import create_celery

logger = structlog.get_logger(__name__)


class WorkQueue:
    def __init__(self, settings: Settings) -> None:
        self._celery = create_celery(settings)
        # Give up at once. The scheduler wakes a worker anyway, within a minute.
        self._celery.conf.broker_transport_options = {
            **self._celery.conf.broker_transport_options,
            "max_retries": 1,
            "interval_start": 0,
        }

    def wake_worker(self) -> None:
        """Send no details: the worker finds the work in the database. Blocking."""
        try:
            self._celery.send_task("jobs.run_next", retry=False)
        except (OperationalError, OSError) as error:
            logger.warning("queue_unavailable", error_type=type(error).__name__)

    def close(self) -> None:
        self._celery.close()
