"""The structure every parser produces, whatever the file format."""

from dataclasses import asdict, dataclass
from typing import Any, Literal, Self

BlockKind = Literal["heading", "paragraph", "list", "table", "code"]
# What a position counts. Word files have none: their pages depend on the printer.
Unit = Literal["line", "page", "row"]


class DocumentError(Exception):
    """This file cannot be processed, and trying again will not help.

    ``detail`` is shown to admins, so it never quotes the document.
    """

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class Block:
    kind: BlockKind
    text: str
    start: int | None
    end: int | None
    level: int = 0  # headings only: 1 is the highest
    unit: Unit | None = "line"

    def to_json(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Self:
        return cls(**data)


@dataclass(frozen=True)
class Extraction:
    """Everything read from a file, in order."""

    blocks: list[Block]
    page_count: int | None = None

    def to_json(self) -> dict[str, Any]:
        return {"blocks": [b.to_json() for b in self.blocks], "page_count": self.page_count}

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Self:
        return cls([Block.from_json(block) for block in data["blocks"]], data["page_count"])
