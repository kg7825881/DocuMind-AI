"""Operator commands. Run ``documind --help`` for the list."""

import argparse
import asyncio
import sys
from collections.abc import Callable, Coroutine
from typing import Any
from uuid import uuid4

from redis.asyncio import Redis
from sqlalchemy import text

from documind.core.errors import AppError
from documind.core.settings import (
    ApiSettings,
    MigrationSettings,
    Settings,
    get_api_settings,
    get_settings,
)
from documind.db.database import Database
from documind.modules import organizations
from documind.providers.embedding import Embedder
from documind.providers.llm import Prompt, complete, create_model
from documind.providers.reranking import Reranker
from documind.providers.storage import BlobStorage
from documind.worker.app import create_celery
from documind.worker.tasks import PING_KEY_PREFIX

# Enough for a local model to load and read a long prompt.
CHECK_TIMEOUT_SECONDS = 180


async def check_database(settings: Settings) -> str:
    """Connect, and refuse a role that would bypass row-level security."""
    database = Database(settings)
    try:
        async with database.session_without_tenant() as session:
            role = (
                await session.execute(
                    text(
                        "SELECT rolname, rolsuper OR rolbypassrls AS bypasses_rls,"
                        " EXISTS (SELECT 1 FROM pg_tables WHERE schemaname = 'public'"
                        " AND pg_has_role(current_user, tableowner, 'MEMBER')) AS owns_tables"
                        " FROM pg_roles WHERE rolname = current_user"
                    )
                )
            ).one()
            vector = await session.scalar(
                text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
            )
    finally:
        await database.close()
    if role.bypasses_rls or role.owns_tables:
        raise RuntimeError(f"role {role.rolname} bypasses row-level security")
    if vector is None:
        raise RuntimeError("the vector extension is not installed")
    return f"role {role.rolname}, pgvector {vector}"


async def check_cache(settings: Settings) -> str:
    async with Redis.from_url(settings.cache_url.get_secret_value()) as cache:
        await cache.ping()
    return "reachable"


async def check_storage(settings: Settings) -> str:
    await BlobStorage(settings).check()
    return f"bucket {settings.s3_bucket}"


async def check_worker(settings: Settings) -> str:
    """Send a task through the queue and wait for a worker to run it."""
    token = uuid4().hex
    with create_celery(settings) as celery:
        await asyncio.to_thread(celery.send_task, "system.ping", args=[token], expires=60)
    async with Redis.from_url(settings.cache_url.get_secret_value()) as cache:
        while not await cache.exists(f"{PING_KEY_PREFIX}{token}"):  # noqa: ASYNC110 - set by another process
            await asyncio.sleep(0.2)
    return "ran a task"


async def check_embedding(settings: Settings) -> str:
    async with Embedder(settings) as embedder:
        await embedder.embed(["ready?"])
    return f"model {settings.embedding_model}"


async def check_answering(settings: ApiSettings) -> str:
    names = {settings.llm_model, settings.rewrite_model or settings.llm_model}
    for name in sorted(names):
        model = create_model(settings, name)
        try:
            # As long as the longest prompt. Some services silently drop what does not fit.
            text = "The password is marble. " + "This sentence is filler. " * 1100
            answer, _ = await complete(
                model, Prompt("Answer in one word.", f"{text}\nWhat is the password?", 500)
            )
        finally:
            await model.close()
        if "marble" not in answer.lower():
            raise RuntimeError(f"{name} did not read a long prompt. Is its context too small?")
    return f"model {', '.join(sorted(names))}"


async def check_reranking(settings: ApiSettings) -> str:
    reranker = Reranker(settings)
    try:
        if reranker.model is None:
            return "not configured, so search is less precise"
        good, bad = await reranker.score(
            "How long do refunds take?", ["Refunds take 30 days.", "Parking is free."]
        )
    finally:
        await reranker.close()
    if good <= bad:
        raise RuntimeError("the scores make no sense")
    return f"model {reranker.model}"


CHECKS: dict[str, Callable[[ApiSettings], Coroutine[Any, Any, str]]] = {
    "database": check_database,
    "cache": check_cache,
    "storage": check_storage,
    "worker": check_worker,
    "embedding": check_embedding,
    "answering": check_answering,
}
# Everything keeps working without these, less well.
OPTIONAL_CHECKS: dict[str, Callable[[ApiSettings], Coroutine[Any, Any, str]]] = {
    "reranking": check_reranking,
}


async def run_checks(settings: ApiSettings) -> bool:
    checks = CHECKS | OPTIONAL_CHECKS

    async def run(name: str) -> bool:
        try:
            async with asyncio.timeout(CHECK_TIMEOUT_SECONDS):
                detail = await checks[name](settings)
        except Exception as error:  # reported to the operator below
            is_optional = name in OPTIONAL_CHECKS
            label = "warn " if is_optional else "FAIL "
            print(f"{label} {name}: {type(error).__name__}: {error}")
            return is_optional
        print(f"ok    {name}: {detail}")
        return True

    return all(await asyncio.gather(*(run(name) for name in checks)))


async def init_storage(settings: Settings) -> bool:
    created = await BlobStorage(settings).ensure_bucket()
    print(f"bucket {settings.s3_bucket} {'created' if created else 'already exists'}")
    return True


async def create_organization(name: str, admin_email: str) -> bool:
    settings = MigrationSettings()
    async with organizations.owner_session(settings) as db:
        token = await organizations.create_organization(db, name, admin_email)
    print(f"Created {name}. One-time invite link for {admin_email}, valid for 7 days:")
    # After "#", which browsers never send to a server, so it cannot end up in a log.
    print(f"{settings.web_url}/join#{token.value}")
    return True


async def reset_password(email: str) -> bool:
    settings = MigrationSettings()
    async with organizations.owner_session(settings) as db:
        token = await organizations.create_reset_link(db, email)
    print(f"One-time password reset link for {email}, valid for 24 hours:")
    print(f"{settings.web_url}/reset#{token.value}")
    return True


def _command(arguments: argparse.Namespace) -> Coroutine[Any, Any, bool]:
    match arguments.command:
        case "check":
            return run_checks(get_api_settings())
        case "init-storage":
            return init_storage(get_settings())
        case "create-organization":
            return create_organization(arguments.name, arguments.admin_email)
        case _:
            return reset_password(arguments.email)


def main() -> None:
    parser = argparse.ArgumentParser(prog="documind")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check", help="Check that every dependency works")
    commands.add_parser("init-storage", help="Create the storage bucket if needed")
    # These two need the database owner's address, which the API does not have.
    create = commands.add_parser(
        "create-organization", help="Create an organization and invite its first admin"
    )
    create.add_argument("name")
    create.add_argument("admin_email")
    reset = commands.add_parser("reset-password", help="Create a reset link for any account")
    reset.add_argument("email")
    try:
        succeeded = asyncio.run(_command(parser.parse_args()))
    except AppError as error:
        sys.exit(error.title)
    sys.exit(0 if succeeded else 1)
