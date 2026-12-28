"""Runs a parser in its own process, with limits and without credentials."""

import asyncio
import json
import sys

from documind.modules.ingestion.blocks import Block, DocumentError
from documind.modules.ingestion.parsers import TIME_LIMIT_SECONDS

_TOO_COMPLEX = DocumentError("too_complex", "The file is too complex to process safely")


async def parse(data: bytes, media_type: str) -> list[Block]:
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "documind.modules.ingestion.parsers",
        media_type,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        # Empty on purpose: the worker's environment holds passwords.
        env={},
    )
    try:
        async with asyncio.timeout(TIME_LIMIT_SECONDS):
            output, _ = await process.communicate(data)
    except TimeoutError as error:
        raise _TOO_COMPLEX from error
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    if process.returncode != 0:
        raise _TOO_COMPLEX
    result = json.loads(output)
    if "error" in result:
        raise DocumentError(**result["error"])
    return [Block.from_json(block) for block in result["blocks"]]
