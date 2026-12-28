"""Splits a document into passages of a useful size for search."""

import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field, replace

from documind.modules.ingestion.blocks import Block, Unit

TARGET_TOKENS = 400
MAX_TOKENS = 512
# A repeated sentence longer than this costs more than the continuity is worth.
_MAX_OVERLAP_TOKENS = 100

_WORD = re.compile(r"\w+|[^\w\s]")
_SENTENCE = re.compile(r".+?(?:[.!?](?=\s)|[。！？]|\n|$)\s*", re.DOTALL)  # noqa: RUF001


def estimate_tokens(text: str) -> int:
    """Approximate the embedding model's own count, which Ollama does not expose.

    Measured against qwen3-embedding, it is 10 to 30% high for English and French,
    and 20% low for Hindi. The model accepts far more than ``MAX_TOKENS``, so an
    error changes a chunk's size slightly and never loses text.
    """
    total = 0
    for word in _WORD.findall(text):
        if word.isascii():
            total += -(-len(word) // 6)
        elif ord(word[0]) >= 0x2E80:  # Chinese, Japanese and Korean have no spaces
            total += len(word)
        else:
            total += -(-len(word) // 2)
    return total


@dataclass(frozen=True)
class ChunkDraft:
    content: str
    heading_path: tuple[str, ...]
    start: int | None
    end: int | None
    unit: Unit | None
    token_count: int

    def header(self, title: str) -> str:
        return " > ".join((title, *self.heading_path))


@dataclass
class _Section:
    heading: Block | None
    path: tuple[str, ...]
    blocks: list[Block] = field(default_factory=list)


def chunk(blocks: Iterable[Block]) -> list[ChunkDraft]:
    """Chunks never cross a heading, so each one has an exact place to cite."""
    drafts: list[ChunkDraft] = []
    sections = list(_sections(blocks))
    for index, section in enumerate(sections):
        following = sections[index + 1].path if index + 1 < len(sections) else ()
        is_parent = following[: len(section.path)] == section.path
        if section.blocks:
            drafts.extend(_pack(section))
        elif section.heading and not is_parent:
            # Nothing below it repeats this heading, so its words would be lost.
            drafts.append(_draft([section.heading], section.path))
    return drafts


def _sections(blocks: Iterable[Block]) -> Iterator[_Section]:
    stack: list[Block] = []
    section = _Section(None, ())
    for block in blocks:
        if block.kind != "heading":
            section.blocks.append(block)
            continue
        if section.heading or section.blocks:
            yield section
        stack = [h for h in stack if h.level < block.level] + [block]
        section = _Section(block, tuple(h.text for h in stack))
    if section.heading or section.blocks:
        yield section


def _pack(section: _Section) -> Iterator[ChunkDraft]:
    """Combine whole blocks up to the target size, splitting only what is too big."""
    pending: list[Block] = []
    size = 0
    for block in section.blocks:
        tokens = estimate_tokens(block.text)
        if pending and size + tokens > TARGET_TOKENS:
            yield _draft(pending, section.path)
            pending, size = [], 0
        if tokens > MAX_TOKENS:
            for piece in _split(block):
                yield _draft([piece], section.path)
        else:
            pending.append(block)
            size += tokens
    if pending:
        yield _draft(pending, section.path)


def _draft(blocks: list[Block], path: tuple[str, ...]) -> ChunkDraft:
    content = "\n\n".join(block.text for block in blocks)
    return ChunkDraft(
        content,
        path,
        blocks[0].start,
        blocks[-1].end,
        blocks[0].unit,
        estimate_tokens(content),
    )


def _split(block: Block) -> Iterator[Block]:
    """Split one oversized block, keeping track of the lines or rows each piece came from."""
    if block.kind in ("table", "code", "list"):
        units = block.text.splitlines(keepends=True)
    else:
        units = _SENTENCE.findall(block.text)
    # Every piece of a table needs its column names and the line below them.
    repeated = "".join(units[:2]) if block.kind == "table" else ""
    budget = TARGET_TOKENS - min(estimate_tokens(repeated), TARGET_TOKENS // 2)

    line = block.start or 0
    piece: list[str] = []
    size = 0
    piece_line = line
    is_first = True

    def finish() -> Block:
        text = "".join(piece).rstrip()
        content = text if is_first else repeated + text
        if block.unit not in ("line", "row"):  # the position does not follow the text
            return replace(block, text=content)
        return replace(block, text=content, start=piece_line, end=piece_line + text.count("\n"))

    for unit in (part for whole in units for part in _shorten(whole, budget)):
        tokens = estimate_tokens(unit)
        if piece and size + tokens > budget:
            yield finish()
            is_first = False
            last_unit = piece[-1]
            overlap = estimate_tokens(last_unit)
            if (
                block.kind == "paragraph"
                and len(piece) > 1
                and overlap <= _MAX_OVERLAP_TOKENS
                and overlap + tokens <= budget
            ):
                piece, size = [last_unit], overlap
                piece_line = line - last_unit.count("\n")
            else:
                piece, size, piece_line = [], 0, line
        piece.append(unit)
        size += tokens
        line += unit.count("\n")
    if piece and "".join(piece).strip():
        yield finish()


def _shorten(unit: str, budget: int) -> Iterator[str]:
    """Cut a single huge sentence or line, at spaces where possible."""
    if estimate_tokens(unit) <= budget:
        yield unit
        return
    # At most one token per character, so a slice this long always fits.
    rest = unit
    while rest:
        end = min(len(rest), budget)
        if end < len(rest):
            space = rest.rfind(" ", budget // 2, end)
            end = space + 1 if space != -1 else end
        yield rest[:end]
        rest = rest[end:]
