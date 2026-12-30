import json
import os
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import BaseModel

from documind.api.app import create_app
from documind.core.errors import AppError
from documind.core.settings import ApiSettings, Environment

SECRET = "hunter2-do-not-leak"


class Login(BaseModel):
    password: int


@pytest.fixture
def app(settings: ApiSettings) -> FastAPI:
    app = create_app(settings)

    @app.get("/boom/{item_id}")
    async def boom(item_id: str) -> None:
        raise ValueError(SECRET)

    @app.get("/expected")
    async def expected() -> None:
        raise AppError("Nope")

    @app.post("/login")
    async def login(body: Login) -> None: ...

    return app


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app), base_url="http://test") as client:
        yield client


async def test_live_does_not_need_the_database(client: AsyncClient) -> None:
    response = await client.get("/health/live")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_not_ready_without_database_and_no_details_leak(client: AsyncClient) -> None:
    response = await client.get("/health/ready")
    assert response.status_code == 503
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["code"] == "service_unavailable"
    assert "127.0.0.1" not in response.text


async def test_unexpected_error_hides_details_from_client(client: AsyncClient) -> None:
    response = await client.get("/boom/1")
    assert response.status_code == 500
    assert response.json()["code"] == "internal_error"
    assert response.json()["request_id"] == response.headers["x-request-id"]
    assert SECRET not in response.text


async def test_expected_error_uses_problem_format(client: AsyncClient) -> None:
    body = (await client.get("/expected")).json()
    assert body["title"] == "Nope"
    assert body["code"] == "bad_request"


async def test_unknown_path_uses_problem_format(client: AsyncClient) -> None:
    response = await client.get("/nothing-here")
    assert response.status_code == 404
    assert response.json()["code"] == "not_found"


async def test_validation_error_does_not_echo_the_value(client: AsyncClient) -> None:
    response = await client.post("/login", json={"password": SECRET})
    assert response.status_code == 422
    assert response.json()["errors"][0]["field"] == "body.password"
    assert SECRET not in response.text


@pytest.mark.parametrize(
    ("supplied", "kept"), [("abc-12345678", True), ("short", False), ('x"} injected {"', False)]
)
async def test_only_safe_request_ids_are_accepted(
    client: AsyncClient, supplied: str, kept: bool
) -> None:
    response = await client.get("/health/live", headers={"X-Request-ID": supplied})
    assert (response.headers["x-request-id"] == supplied) is kept


async def test_logs_use_route_template_and_omit_url_and_secret(
    settings: ApiSettings, capsys: pytest.CaptureFixture[str]
) -> None:
    deployed = settings.model_copy(update={"environment": Environment.PRODUCTION})
    app = create_app(deployed)

    @app.get("/boom/{item_id}")
    async def boom(item_id: str) -> None:
        raise ValueError(SECRET)

    async with AsyncClient(transport=ASGITransport(app), base_url="http://test") as client:
        await client.get("/boom/private-id?q=private-question")

    captured = capsys.readouterr()
    output = captured.out + captured.err
    records: list[dict[str, Any]] = [json.loads(line) for line in output.splitlines()]
    finished = next(r for r in records if r["event"] == "request_finished")
    failure = next(r for r in records if r["event"] == "unhandled_error")
    assert finished["route"] == "/boom/{item_id}"
    assert finished["status"] == 500
    assert failure["exception"]["type"] == "builtins.ValueError"
    assert failure["request_id"] == finished["request_id"]
    for private in (SECRET, "private-id", "private-question"):
        assert private not in output


async def test_docs_are_hidden_when_deployed(settings: ApiSettings) -> None:
    deployed = settings.model_copy(update={"environment": Environment.PRODUCTION})
    transport = ASGITransport(create_app(deployed))
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        assert (await client.get("/api/docs")).status_code == 404
        assert (await client.get("/api/openapi.json")).status_code == 404


async def test_metrics_do_not_create_a_label_per_unknown_path(client: AsyncClient) -> None:
    await client.get("/scan/wp-admin.php")
    body = (await client.get("/metrics")).text
    assert 'route="unmatched"' in body
    assert "wp-admin" not in body


def test_the_frontend_is_generated_from_the_current_api(settings: ApiSettings) -> None:
    """After changing an endpoint, run ``make api-types``."""
    schema = json.dumps(create_app(settings).openapi(), indent=2, ensure_ascii=False) + "\n"
    file = Path(__file__).parents[3] / "frontend" / "openapi.json"
    if os.environ.get("UPDATE_API_SCHEMA"):
        file.write_text(schema)
    assert file.read_text() == schema, "run make api-types"
