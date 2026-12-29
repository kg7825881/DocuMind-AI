import threading
import time
from collections.abc import AsyncIterator, Iterator

import httpx
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from testcontainers.core.container import DockerContainer

from documind.api.app import create_app
from documind.core.settings import ApiSettings
from documind.db.database import Database
from documind.parser.server import ParserServer
from documind.providers.storage import BlobStorage
from tests.integration.library import Library, Worker
from tests.integration.postgres import DatabaseUrls, connect, start_postgres
from tests.integration.world import World
from tests.model_server import ModelServer


@pytest.fixture(scope="session")
def database_urls() -> Iterator[DatabaseUrls]:
    with start_postgres() as urls:
        yield urls


@pytest.fixture
async def owner(settings: ApiSettings, database_urls: DatabaseUrls) -> AsyncIterator[Database]:
    """Bypasses row-level security, to arrange data and inspect results."""
    database = connect(settings, database_urls.owner)
    yield database
    await database.close()


@pytest.fixture(scope="session")
def storage_url() -> Iterator[str]:
    """A real S3-compatible service, the same one as in the local stack."""
    container = DockerContainer("chrislusf/seaweedfs:4.59").with_exposed_ports(8333)
    container.with_command("server -dir=/data -s3 -ip.bind=0.0.0.0 -volume.max=0")
    container.with_env("AWS_ACCESS_KEY_ID", "key").with_env("AWS_SECRET_ACCESS_KEY", "secret")
    with container:
        url = f"http://{container.get_container_host_ip()}:{container.get_exposed_port(8333)}"
        deadline = time.monotonic() + 60
        while True:
            try:
                httpx.get(f"{url}/healthz").raise_for_status()
                break
            except httpx.HTTPError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.3)
        yield url


@pytest.fixture
async def storage_settings(settings: ApiSettings, storage_url: str) -> ApiSettings:
    settings = settings.model_copy(update={"s3_endpoint_url": storage_url})
    await BlobStorage(settings).ensure_bucket()
    return settings


@pytest.fixture(scope="session")
def model_server() -> Iterator[ModelServer]:
    server = ModelServer()
    server.start()
    yield server
    server.shutdown()


@pytest.fixture
def models(model_server: ModelServer) -> ModelServer:
    """The stand-in models, behaving normally until a test changes that."""
    model_server.reset()
    return model_server


@pytest.fixture
def api_settings(
    storage_settings: ApiSettings, database_urls: DatabaseUrls, models: ModelServer
) -> ApiSettings:
    """Connected with the same limited role as in production."""
    return storage_settings.model_copy(
        update={
            "database_url": SecretStr(database_urls.api),
            "embedding_base_url": models.url,
            "llm_base_url": models.url,
            "reranker_base_url": models.url,
        }
    )


@pytest.fixture
async def app(api_settings: ApiSettings) -> AsyncIterator[FastAPI]:
    app = create_app(api_settings)
    yield app
    await app.state.answers.close()
    await app.state.database.close()


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    # https, or the client would refuse to return a Secure cookie.
    async with AsyncClient(transport=ASGITransport(app), base_url="https://test/api/v1") as client:
        yield client


@pytest.fixture
def world(owner: Database, settings: ApiSettings) -> World:
    return World(owner, settings)


@pytest.fixture(scope="session")
def parser_url() -> Iterator[str]:
    server = ParserServer("127.0.0.1", 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


@pytest.fixture
async def worker(
    world: World,
    storage_settings: ApiSettings,
    database_urls: DatabaseUrls,
    models: ModelServer,
    parser_url: str,
) -> Worker:
    await world.sql("DELETE FROM jobs")  # left by other tests
    settings = storage_settings.model_copy(
        update={
            "database_url": SecretStr(database_urls.worker),
            "embedding_base_url": models.url,
            "embedding_batch_size": 2,
            "parser_url": parser_url,
        }
    )
    return Worker(settings, world)


@pytest.fixture
async def library(client: AsyncClient, world: World) -> Library:
    tenant = await world.tenant()
    library = Library(
        client, world, await world.person(tenant, "admin"), await world.person(tenant)
    )
    library.collection = await world.collection(tenant, "organization")
    return library
