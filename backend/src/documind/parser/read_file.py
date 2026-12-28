"""Reads one file, then exits. A new process per file, so none can affect the next.

``python -m documind.parser.read_file MEDIA_TYPE`` takes the file on standard input
and writes JSON to standard output.
"""

import json
import os
import sys

from documind.modules.ingestion.blocks import DocumentError, Extraction
from documind.parser.text import decode, parse_csv, parse_markdown, parse_text


def read(data: bytes, media_type: str) -> Extraction:
    match media_type:
        case "text/plain":
            return Extraction(parse_text(decode(data)))
        case "text/markdown":
            return Extraction(parse_markdown(decode(data)))
        case "text/csv":
            return Extraction(parse_csv(decode(data)))
        case "application/pdf":
            from documind.parser.office import read_pdf

            return read_pdf(data)
        case "application/vnd.openxmlformats-officedocument.wordprocessingml.document":
            from documind.parser.office import read_docx

            return read_docx(data)
        case _:
            raise ValueError(media_type)


def main() -> None:
    # Libraries sometimes print. Keep the real output for the answer alone.
    answer = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)
    result: dict[str, object]
    try:
        result = read(sys.stdin.buffer.read(), sys.argv[1]).to_json()
    except DocumentError as error:
        result = {"error": {"code": error.code, "detail": error.detail}}
    with answer:
        json.dump(result, answer)


if __name__ == "__main__":
    main()
