"""Asks the parser service to read a file. The worker never opens one itself."""

import httpx

from documind.core.settings import Settings
from documind.modules.ingestion.blocks import DocumentError, Extraction


class ParserUnavailableError(Exception):
    """The service is down or stopped halfway. Worth retrying."""


async def read_file(settings: Settings, data: bytes, media_type: str) -> Extraction:
    # The service has its own, shorter time limit. This one only ends a dead connection.
    timeout = httpx.Timeout(3600, connect=5)
    try:
        async with httpx.AsyncClient(base_url=settings.parser_url, timeout=timeout) as client:
            response = await client.post("/", params={"type": media_type}, content=data)
            response.raise_for_status()
            result = response.json()
    except (httpx.HTTPError, ValueError) as error:
        raise ParserUnavailableError(type(error).__name__) from error
    if "error" in result:
        raise DocumentError(**result["error"])
    return Extraction.from_json(result)
