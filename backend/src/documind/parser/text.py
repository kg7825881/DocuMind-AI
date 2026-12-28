"""Readers for text formats."""

import csv
import io
import itertools
import re
import unicodedata

from charset_normalizer import from_bytes
from markdown_it import MarkdownIt

from documind.modules.ingestion.blocks import Block, BlockKind, DocumentError

# About 700 pages. More could exceed the time a worker may spend on one job.
MAX_CHARACTERS = 2_000_000

_BYTE_ORDER_MARKS = {
    b"\xef\xbb\xbf": "utf-8-sig",
    b"\xff\xfe": "utf-16",
    b"\xfe\xff": "utf-16",
}
# Control characters other than tab and newline. PostgreSQL rejects the first one.
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def decode(data: bytes) -> str:
    text: str | None = None
    try:
        for mark, encoding in _BYTE_ORDER_MARKS.items():
            if data.startswith(mark):
                text = data.decode(encoding)
                break
        else:
            text = data.decode("utf-8")
    except UnicodeDecodeError:
        # Older files: guess from a sample, then require the whole file to fit.
        guess = _guess_encoding(data[:100_000])
        if guess is not None:
            text = data.decode(guess, errors="replace")
    if text is None or text.count("\N{REPLACEMENT CHARACTER}") > len(text) / 100:
        raise DocumentError("unreadable_text", "The text encoding could not be recognized")
    if len(text) > MAX_CHARACTERS:
        raise DocumentError("too_long", f"The document has more than {MAX_CHARACTERS:,} characters")
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\f", "\n")
    return _CONTROL.sub("", unicodedata.normalize("NFC", text))


def _guess_encoding(sample: bytes) -> str | None:
    guesses = from_bytes(sample)
    best = guesses.best()
    if best is None:
        return None
    # Several similar encodings often fit equally well. The Western European one is by
    # far the most common, and the others would turn "à" into "ŕ".
    for guess in guesses:
        is_as_good = (guess.chaos, -guess.coherence) <= (best.chaos, -best.coherence)
        if guess.encoding == "cp1252" and is_as_good:
            return "cp1252"
    return best.encoding


def parse_text(text: str) -> list[Block]:
    """Paragraphs separated by blank lines. Lines are numbered from 1."""
    blocks: list[Block] = []
    lines: list[str] = []
    for number, line in enumerate([*text.split("\n"), ""], start=1):
        if line.strip():
            lines.append(line.rstrip())
        elif lines:
            blocks.append(Block("paragraph", "\n".join(lines), number - len(lines), number - 1))
            lines = []
    return blocks


_KINDS: dict[str, BlockKind] = {
    "heading_open": "heading",
    "table_open": "table",
    "bullet_list_open": "list",
    "ordered_list_open": "list",
    "fence": "code",
    "code_block": "code",
}


def parse_markdown(text: str) -> list[Block]:
    """Top-level blocks, keeping the original source of each one."""
    lines = text.split("\n")
    blocks: list[Block] = []
    first = 0
    # Metadata between "---" lines would otherwise be mistaken for a heading.
    if lines[0].rstrip() == "---":
        end = next((n for n, line in enumerate(lines[1:200], 1) if line.rstrip() == "---"), 0)
        metadata = "\n".join(lines[1:end]).strip()
        if metadata:
            blocks.append(Block("paragraph", metadata, 2, end))
        first = end + 1 if end else 0

    tokens = MarkdownIt("commonmark").enable("table").parse("\n".join(lines[first:]))
    for index, token in enumerate(tokens):
        if token.level != 0 or token.map is None or token.type == "hr":
            continue
        start, stop = token.map[0] + first, token.map[1] + first
        kind = _KINDS.get(token.type, "paragraph")
        if kind == "heading":
            source = tokens[index + 1].content
        else:
            source = "\n".join(line.rstrip() for line in lines[start:stop]).strip("\n")
            stop = start + source.count("\n") + 1
        if source.strip():
            level = int(token.tag[1]) if kind == "heading" else 0
            blocks.append(Block(kind, source, start + 1, stop, level))
    return blocks


def parse_csv(text: str) -> list[Block]:
    """One line per row, naming the column of every value.

    A row then makes sense on its own, wherever the table is split. Row 1 holds the
    column names, as it would in a spreadsheet.
    """
    # Quoted cells may be long, but not longer than the whole file.
    csv.field_size_limit(MAX_CHARACTERS)
    rows = csv.reader(io.StringIO(text), delimiter=_delimiter(text))
    columns = [_one_line(name) for name in next(rows, [])]
    lines: list[str] = []
    for row in rows:
        names = columns + [f"Column {n}" for n in range(len(columns) + 1, len(row) + 1)]
        cells = ((name, _one_line(cell)) for name, cell in zip(names, row, strict=False))
        lines.append("; ".join(f"{name}: {cell}" if name else cell for name, cell in cells if cell))
    if not any(lines):
        return [Block("list", "; ".join(filter(None, columns)), 1, 1, unit="row")]
    # Repeating names could make a small file enormous.
    if sum(map(len, lines)) > 2 * MAX_CHARACTERS:
        raise DocumentError("too_long", "The table is too large. Split it into smaller files")
    return [Block("list", "\n".join(lines), 2, len(lines) + 1, unit="row")]


def _one_line(cell: str) -> str:
    return " ".join(cell.split())


def _delimiter(text: str) -> str:
    """The separator that splits the first rows most consistently."""

    def score(delimiter: str) -> tuple[int, int]:
        sample = itertools.islice(csv.reader(io.StringIO(text), delimiter=delimiter), 20)
        widths = [len(row) for row in sample if row]
        width = min(widths, default=0)
        return (widths.count(width) if width > 1 else 0, width)

    return max(",;\t|", key=score)
