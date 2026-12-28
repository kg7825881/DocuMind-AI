"""The parser: tables, Word and PDF files, and the service around them."""

import io
import json
import socket
import threading
import time
import zipfile
from collections.abc import Callable, Iterator

import docx
import httpx
import pypdfium2
import pytest
from docling_core.types.doc import (
    BoundingBox,
    DocItemLabel,
    DoclingDocument,
    ProvenanceItem,
    Size,
)

from documind.core.settings import Settings
from documind.modules.ingestion.blocks import Block, DocumentError, Extraction, Unit
from documind.modules.ingestion.chunking import MAX_TOKENS, chunk
from documind.modules.ingestion.reading import ParserUnavailableError, read_file
from documind.parser import office, server
from documind.parser.server import ParserServer
from documind.parser.text import parse_csv

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


@pytest.mark.parametrize("delimiter", [",", ";", "\t", "|"])
def test_csv_rows_name_their_columns(delimiter: str) -> None:
    rows = [["Name", "Role", ""], ["Ana", '"Head\nof sales"', "x"], ["Bo", "", ""], ["C", "D"]]
    text = "\n".join(delimiter.join(row) for row in rows)
    assert parse_csv(text) == [
        Block(
            "list", "Name: Ana; Role: Head of sales; x\nName: Bo\nName: C; Role: D", 2, 4, 0, "row"
        )
    ]


def test_csv_edge_cases() -> None:
    assert parse_csv("a,b\n") == [Block("list", "a; b", 1, 1, 0, "row")]
    assert "Column 3: 3" in parse_csv("a,b\n1,2,3\n")[0].text
    # An empty row still counts, or every later citation would be wrong.
    assert parse_csv("a,b\n1,2\n\n3,4\n")[0].text.split("\n") == ["a: 1; b: 2", "", "a: 3; b: 4"]
    with pytest.raises(DocumentError, match="too_long"):
        parse_csv("x" * 50_000 + ",b\n" + "1,2\n" * 1000)


def test_csv_chunks_cite_exact_rows() -> None:
    text = "id,note\n" + "\n".join(f"{n},note number {n}" for n in range(2, 700))
    drafts = chunk(parse_csv(text))
    assert len(drafts) > 3
    for draft in drafts:
        lines = draft.content.split("\n")
        assert lines[0].startswith(f"id: {draft.start};")
        assert lines[-1].startswith(f"id: {draft.end};")
        assert draft.unit == "row"
        assert draft.token_count <= MAX_TOKENS


def word_file(change: Callable[[zipfile.ZipFile], None] | None = None) -> bytes:
    document = docx.Document()
    document.add_heading("Travel policy", 1)
    document.add_paragraph("Everyone may travel.")
    document.add_heading("Trains", 2)
    document.add_paragraph("Book early.", style="List Bullet")
    document.add_paragraph("Second class.", style="List Bullet")
    table = document.add_table(rows=2, cols=2)
    for cell, text in zip(
        [*table.rows[0].cells, *table.rows[1].cells], ["City", "Limit", "Rome", "90"], strict=True
    ):
        cell.text = text
    file = io.BytesIO()
    document.save(file)
    if change:
        with zipfile.ZipFile(file, "a", zipfile.ZIP_DEFLATED) as archive:
            change(archive)
    return file.getvalue()


def test_word_files_keep_their_structure() -> None:
    drafts = chunk(office.read_docx(word_file()).blocks)
    assert [d.heading_path for d in drafts] == [("Travel policy",), ("Travel policy", "Trains")]
    assert drafts[0].content == "Everyone may travel."
    assert drafts[1].content.startswith("- Book early.\n- Second class.\n\n| City | Limit |")
    assert "| Rome | 90 |" in drafts[1].content
    # Word decides on pages when printing, so there is nothing reliable to cite.
    assert (drafts[0].start, drafts[0].unit) == (None, None)


def test_word_files_that_would_expand_enormously_are_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(office, "_MAX_EXPANDED_BYTES", 2_000_000)
    bomb = word_file(lambda archive: archive.writestr("word/media/x", b"0" * 3_000_000))
    assert len(bomb) < 100_000
    with pytest.raises(DocumentError, match="too_complex"):
        office.read_docx(bomb)


def test_word_files_cannot_read_other_files() -> None:
    file = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(word_file())) as source,
        zipfile.ZipFile(file, "w") as target,
    ):
        for name in source.namelist():
            content = source.read(name)
            if name == "word/document.xml":
                declaration, _, body = content.partition(b"?>")
                evil = b'<!DOCTYPE x [<!ENTITY secret SYSTEM "file:///etc/passwd">]>'
                body = body.replace(b"Everyone may travel.", b"Hello &secret; there")
                content = declaration + b"?>" + evil + body
            target.writestr(name, content)
    try:
        text = str(office.read_docx(file.getvalue()).blocks)
    except DocumentError:
        return  # refusing it is fine too
    assert "root:" not in text


@pytest.mark.parametrize("read", [office.read_docx, office.read_pdf])
def test_damaged_files_are_refused(read: Callable[[bytes], Extraction]) -> None:
    empty_archive = io.BytesIO()
    zipfile.ZipFile(empty_archive, "w").close()
    for data in (b"%PDF-1.7 nothing", b"PK\x03\x04 nothing", empty_archive.getvalue()):
        with pytest.raises(DocumentError, match="damaged_file"):
            read(data)


def test_pdf_page_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    pdf = pypdfium2.PdfDocument.new()
    for _ in range(3):
        pdf.new_page(100, 100)
    file = io.BytesIO()
    pdf.save(file)
    monkeypatch.setattr(office, "MAX_PAGES", 2)
    with pytest.raises(DocumentError, match="too_long"):
        office.read_pdf(file.getvalue())


def test_a_password_protected_pdf_says_what_to_do(monkeypatch: pytest.MonkeyPatch) -> None:
    def locked(data: bytes) -> None:
        raise pypdfium2.PdfiumError("Failed to load document (PDFium: Incorrect password error).")

    monkeypatch.setattr(office.pypdfium2, "PdfDocument", locked)
    with pytest.raises(DocumentError) as caught:
        office.read_pdf(b"%PDF-")
    assert caught.value.code == "encrypted"


def test_pages_are_kept_and_never_guessed() -> None:
    document = DoclingDocument(name="x")
    for page in (1, 2):
        document.add_page(page_no=page, size=Size(width=100, height=100))

    def on(page: int) -> ProvenanceItem:
        return ProvenanceItem(page_no=page, bbox=BoundingBox(l=0, t=0, r=1, b=1), charspan=(0, 1))

    document.add_heading("Title\x00", prov=on(1))
    document.add_text(DocItemLabel.TEXT, "one", prov=on(1))
    document.add_text(DocItemLabel.TEXT, "two", prov=on(2))
    document.add_text(DocItemLabel.TEXT, "long " * 2000, prov=on(2))
    drafts = chunk(office.blocks_of(document))
    assert [(d.start, d.end) for d in drafts] == [(1, 2), *[(2, 2)] * (len(drafts) - 1)]
    assert drafts[0].heading_path == ("Title",)
    assert len(drafts) > 3


@pytest.fixture
def running() -> Iterator[Callable[..., Settings]]:
    servers: list[ParserServer] = []

    def start(**options: float) -> Settings:
        parser = ParserServer("127.0.0.1", 0, **options)
        servers.append(parser)
        threading.Thread(target=parser.serve_forever, daemon=True).start()
        return Settings.model_construct(parser_url=f"http://127.0.0.1:{parser.server_port}")

    yield start
    for parser in servers:
        parser.shutdown()
        parser.server_close()


async def test_the_service_reads_files_and_reports_refusals(
    running: Callable[..., Settings],
) -> None:
    settings = running()
    assert (await read_file(settings, b"hello", "text/plain")).blocks == [
        Block("paragraph", "hello", 1, 1)
    ]
    assert len((await read_file(settings, word_file(), DOCX)).blocks) == 5
    with pytest.raises(DocumentError, match="unreadable_text"):
        await read_file(settings, bytes(range(128, 256)) * 50 + b"\x81\x8d\x8f" * 100, "text/csv")


async def test_a_reader_that_crashes_or_hangs_is_contained(
    running: Callable[..., Settings],
) -> None:
    settings = running()
    with pytest.raises(DocumentError, match="too_complex"):
        await read_file(settings, b"x", "unknown/type")
    assert (await read_file(settings, b"still here", "text/plain")).blocks
    with pytest.raises(DocumentError, match="too_complex"):
        await read_file(running(time_limit=0.01), b"x", "text/plain")


async def test_a_service_that_is_down_can_be_retried() -> None:
    settings = Settings.model_construct(parser_url="http://127.0.0.1:9")
    with pytest.raises(ParserUnavailableError):
        await read_file(settings, b"x", "text/plain")


def test_the_reader_gets_no_secrets(
    running: Callable[..., Settings], monkeypatch: pytest.MonkeyPatch
) -> None:
    given: dict[str, str] = {}
    start = server.subprocess.Popen

    def spy(*args: object, **options: object) -> object:
        given.update(options["env"])  # type: ignore[call-overload]
        return start(*args, **options)  # type: ignore[call-overload]

    monkeypatch.setenv("DOCUMIND_DATABASE_URL", "secret")
    monkeypatch.setattr(server.subprocess, "Popen", spy)
    httpx.post(running().parser_url, params={"type": "text/plain"}, content=b"x")
    assert set(given) == {"HOME", "HF_HUB_OFFLINE", "DOCUMIND_PARSER_MODELS"}


def test_work_stops_when_nobody_waits_for_it(
    running: Callable[..., Settings], monkeypatch: pytest.MonkeyPatch
) -> None:
    started: list[server.subprocess.Popen[bytes]] = []
    start = server.subprocess.Popen

    def slow(_: object, **options: object) -> server.subprocess.Popen[bytes]:
        process = start(["sleep", "60"], **options)  # type: ignore[call-overload]
        started.append(process)
        return process  # type: ignore[no-any-return]

    monkeypatch.setattr(server.subprocess, "Popen", slow)
    port = int(running().parser_url.rpartition(":")[2])
    with socket.create_connection(("127.0.0.1", port)) as caller:
        caller.sendall(b"POST /?type=text/plain HTTP/1.1\r\nContent-Length: 1\r\n\r\nx")
        while not started:
            time.sleep(0.01)
    assert started[0].wait(timeout=5) != 0


@pytest.mark.parametrize("unit", ["page", None])
def test_splitting_does_not_move_a_block_to_other_pages(unit: Unit | None) -> None:
    page = 7 if unit else None
    rows = "\n".join(f"| {n} | person {n} |" for n in range(400))
    table = Block("table", f"| id | name |\n|---|---|\n{rows}", page, page, unit=unit)
    drafts = chunk([table])
    assert len(drafts) > 3
    assert {(d.start, d.end, d.unit) for d in drafts} == {(page, page, unit)}


def headings(document: DoclingDocument) -> list[tuple[str, int]]:
    return [(b.text, b.level) for b in office.blocks_of(document) if b.kind == "heading"]


def test_section_numbers_give_pdf_headings_their_level() -> None:
    document = DoclingDocument(name="x")
    document.add_page(page_no=1, size=Size(width=100, height=100))
    place = ProvenanceItem(page_no=1, bbox=BoundingBox(l=0, t=0, r=1, b=1), charspan=(0, 1))
    expected = [
        ("2024 results", 1),
        ("1 Intro", 1),
        ("1.1 Scope", 2),
        ("1.1.1. Who", 3),
        ("An example", 4),  # inside 1.1.1, and not above what follows
        ("1.1.2 Where", 3),
        ("2 Refunds", 1),
    ]
    for text, _ in expected:
        document.add_heading(text, prov=place)
    assert headings(document) == expected


def test_word_headings_keep_the_level_word_gave_them() -> None:
    document = DoclingDocument(name="x")
    document.add_heading("1.1 Scope", level=1)
    document.add_heading("Who", level=2)
    assert headings(document) == [("1.1 Scope", 1), ("Who", 2)]


def test_what_was_read_survives_storage() -> None:
    extraction = Extraction(
        [Block("table", "x", 1, 2, 0, "page"), Block("code", "y", None, None)], 2
    )
    assert Extraction.from_json(json.loads(json.dumps(extraction.to_json()))) == extraction
