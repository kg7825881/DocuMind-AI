"""Takes one due job, does it, and records how it went."""

import structlog

from documind.core.settings import Settings
from documind.db.database import Database
from documind.modules import jobs
from documind.modules.ingestion import cleanup, pipeline
from documind.modules.ingestion.blocks import DocumentError
from documind.modules.ingestion.reading import ParserUnavailableError
from documind.modules.jobs import Claim, LeaseLostError
from documind.providers.embedding import Embedder, EmbeddingError
from documind.providers.storage import BlobStorage

logger = structlog.get_logger(__name__)


async def run_next(settings: Settings) -> bool:
    """Returns whether there was a job, in which case there may be another."""
    database = Database(settings)
    try:
        claim = await jobs.claim_next(database)
        if claim is None:
            return False
        structlog.contextvars.bind_contextvars(
            job_id=str(claim.job_id), job_type=claim.type, tenant_id=str(claim.tenant_id)
        )
        logger.info("job_started", attempt=claim.attempt)
        try:
            await _run(settings, database, claim)
        except LeaseLostError:
            logger.warning("job_lease_lost", attempt=claim.attempt)
        except Exception as error:  # recorded on the job, which decides what is next
            try:
                await _handle_failure(database, claim, error)
            except LeaseLostError:
                logger.warning("job_lease_lost", attempt=claim.attempt)
        else:
            logger.info("job_done", attempt=claim.attempt)
        return True
    finally:
        await database.close()


async def _run(settings: Settings, database: Database, claim: Claim) -> None:
    storage = BlobStorage(settings)
    match claim.type:
        case "ingest":
            # Reached only if earlier attempts died without reporting an error.
            if claim.attempt > jobs.MAX_ATTEMPTS:
                raise DocumentError("processing_failed", "Processing stopped repeatedly")
            async with Embedder(settings) as embedder:
                services = pipeline.Services(database, storage, embedder, settings)
                await pipeline.ingest(services, claim)
        case "purge":
            await cleanup.purge(database, storage, claim, kept_versions=settings.kept_versions)
        case "erase":
            await cleanup.erase(database, storage, claim)


async def _handle_failure(database: Database, claim: Claim, error: Exception) -> None:
    if isinstance(error, DocumentError):
        logger.info("document_rejected", code=error.code)
        await pipeline.give_up(database, claim, error.code, error.detail)
        return
    logger.error("job_failed", attempt=claim.attempt, exc_info=error)
    # Cleanup never gives up, because data that should be gone must go.
    if claim.type == "ingest" and claim.attempt >= jobs.MAX_ATTEMPTS:
        if isinstance(error, EmbeddingError):
            code, detail = "embedding_unavailable", "The embedding service did not respond"
        elif isinstance(error, ParserUnavailableError):
            code, detail = "parser_unavailable", "The service that reads files did not respond"
        else:
            code, detail = "processing_failed", "Something went wrong on our side"
        await pipeline.give_up(database, claim, code, detail)
        return
    async with database.tenant_session(claim.tenant_id) as db:
        await jobs.retry_later(db, claim, type(error).__name__)
