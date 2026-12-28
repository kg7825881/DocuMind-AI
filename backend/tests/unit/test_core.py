import logging
from unittest.mock import patch

import pytest
from pydantic import ValidationError

from documind.core.logging import configure_logging, drop_unlisted_fields
from documind.core.settings import ApiSettings, Settings
from documind.worker.app import create_celery


def test_unlisted_log_fields_are_dropped_and_named() -> None:
    result = drop_unlisted_fields(None, "info", {"event": "x", "question": "private"})
    assert result == {"event": "x", "dropped_fields": ["question"]}


def test_missing_settings_stop_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DOCUMIND_DATABASE_URL", raising=False)
    with pytest.raises(ValidationError, match="database_url"):
        Settings()


def test_secrets_are_masked_when_printed(settings: Settings) -> None:
    assert "nobody:secret" not in repr(settings)


def test_running_tasks_are_never_redelivered(settings: Settings) -> None:
    conf = create_celery(settings).conf
    assert conf.broker_transport_options["visibility_timeout"] > conf.task_time_limit
    assert conf.task_acks_late


def test_library_logs_keep_warnings_without_urls_or_exception_text(
    capsys: pytest.CaptureFixture[str],
) -> None:
    configure_logging("INFO", include_exception_messages=False)
    logging.getLogger("httpx").info("GET https://host/?q=private")
    try:
        raise ValueError("private")
    except ValueError:
        logging.getLogger("some.library").exception("library failed")

    output = "".join(capsys.readouterr())
    assert "library failed" in output
    assert "builtins.ValueError" in output
    assert "private" not in output


def test_failed_task_is_logged_without_its_message(
    settings: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    celery = create_celery(settings)

    @celery.task(name="test.fail")
    def fail() -> None:
        raise ValueError("private")

    configure_logging("INFO", include_exception_messages=False)
    with patch("documind.worker.app.get_settings", return_value=settings):
        fail.apply()

    output = "".join(capsys.readouterr())
    assert "task_failed" in output
    assert "test.fail" in output
    assert "private" not in output


def test_deployed_api_requires_https_origins(settings: ApiSettings) -> None:
    values = settings.model_dump() | {"environment": "production"}
    ApiSettings(**values)
    with pytest.raises(ValidationError, match="https"):
        ApiSettings(**values | {"allowed_origins": ["http://documind.example"]})


def test_short_signing_keys_are_refused(settings: ApiSettings) -> None:
    with pytest.raises(ValidationError, match="access_token_secret"):
        ApiSettings(**settings.model_dump() | {"access_token_secret": "short"})
