"""Reads PDF and Word files with Docling, which finds reading order, headings and tables.

Imported only in the parser image, because Docling needs PyTorch.
"""

import io
import os
import re
import zipfile
from pathlib import Path

import pypdfium2
from docling.datamodel.base_models import ConversionStatus, DocumentStream, InputFormat
from docling.datamodel.pipeline_options import PdfPipelineOptions
from docling.document_converter import DocumentConverter, PdfFormatOption
from docling_core.types.doc import (
    CodeItem,
    DoclingDocument,
    ListItem,
    NodeItem,
    SectionHeaderItem,
    TableItem,
    TextItem,
    TitleItem,
)

from documind.modules.ingestion.blocks import Block, BlockKind, DocumentError, Extraction

# Takes about 12 minutes to read, within the time limit of the service.
MAX_PAGES = 500
_MAX_ARCHIVE_FILES = 5_000
_MAX_EXPANDED_BYTES = 500 * 1024 * 1024

# "2.1.3 Refunds", but not "2024 results"
_SECTION_NUMBER = re.compile(r"\d{1,2}(?:\.\d{1,2})*(?=\.?\s)")

_DAMAGED = DocumentError("damaged_file", "The file is damaged, or is not what its name says")


def read_pdf(data: bytes) -> Extraction:
    pages = _count_pages(data)
    models = Path(os.environ["DOCUMIND_PARSER_MODELS"])
    options = PdfPipelineOptions(do_ocr=False, artifacts_path=models)
    converter = DocumentConverter(
        allowed_formats=[InputFormat.PDF],
        format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)},
    )
    blocks = _convert(converter, data, "file.pdf")
    if not blocks:
        raise DocumentError(
            "scanned", "No text was found. Scanned pages cannot be read, only real text"
        )
    return Extraction(blocks, pages)


def read_docx(data: bytes) -> Extraction:
    _check_archive(data)
    return Extraction(
        _convert(DocumentConverter(allowed_formats=[InputFormat.DOCX]), data, "file.docx")
    )


def _count_pages(data: bytes) -> int:
    try:
        with pypdfium2.PdfDocument(data) as pdf:
            pages = len(pdf)
    except pypdfium2.PdfiumError as error:
        if "password" in str(error).lower():
            raise DocumentError("encrypted", "Remove the password from this PDF first") from error
        raise _DAMAGED from error
    if pages > MAX_PAGES:
        raise DocumentError("too_long", f"The document has more than {MAX_PAGES} pages")
    return pages


def _check_archive(data: bytes) -> None:
    """A Word file is a ZIP archive. Refuse one that would expand enormously."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            files = archive.infolist()
    except zipfile.BadZipFile as error:
        raise _DAMAGED from error
    if (
        len(files) > _MAX_ARCHIVE_FILES
        or sum(file.file_size for file in files) > _MAX_EXPANDED_BYTES
    ):
        raise DocumentError("too_complex", "The file is too complex to process safely")
    if not any(file.filename == "word/document.xml" for file in files):
        raise _DAMAGED


def _convert(converter: DocumentConverter, data: bytes, name: str) -> list[Block]:
    result = converter.convert(
        DocumentStream(name=name, stream=io.BytesIO(data)), raises_on_error=False
    )
    # A partial result would silently miss pages, and answers would be wrong.
    if result.status != ConversionStatus.SUCCESS:
        raise _DAMAGED
    return blocks_of(result.document)


def blocks_of(document: DoclingDocument) -> list[Block]:
    blocks: list[Block] = []
    depth = 0  # of the latest numbered heading
    # Repeated page headers and footers are left out by default.
    for item, _ in document.iterate_items():
        kind, text, level = _describe(item, document)
        if not text.strip():
            continue
        pages = [place.page_no for place in getattr(item, "prov", [])]
        if pages and level == 1:
            # Docling gives every PDF heading level 1. Numbers show the real level, and a
            # heading without one belongs to the numbered section it appears in.
            number = _SECTION_NUMBER.match(text)
            level = number[0].count(".") + 1 if number else depth + 1
            depth = level if number else depth
        block = Block(
            kind,
            text,
            min(pages, default=None),
            max(pages, default=None),
            level,
            "page" if pages else None,
        )
        previous = blocks[-1] if blocks else None
        if previous and kind == "list" == previous.kind and previous.unit == block.unit:
            blocks[-1] = Block(
                "list", f"{previous.text}\n{text}", previous.start, block.end, 0, block.unit
            )
        else:
            blocks.append(block)
    return blocks


def _describe(item: NodeItem, document: DoclingDocument) -> tuple[BlockKind, str, int]:
    match item:
        case TitleItem():
            return "heading", _clean(item.text), 0
        case SectionHeaderItem():
            return "heading", _clean(item.text), item.level
        case ListItem():
            return "list", f"{item.marker or '-'} {_clean(item.text)}", 0
        case TableItem():
            return "table", _compact(_clean(item.export_to_markdown(document))), 0
        case CodeItem():
            return "code", _clean(item.text), 0
        case TextItem():
            return "paragraph", _clean(item.text), 0
        case _:  # pictures and groups, whose own text comes as separate items
            return "paragraph", "", 0


def _clean(text: str) -> str:
    # PostgreSQL rejects zero characters, and damaged fonts can produce them.
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", text)


def _compact(table: str) -> str:
    """Remove the padding that only lines up columns."""
    return re.sub(r"-{4,}", "---", re.sub(r" {2,}", " ", table))
