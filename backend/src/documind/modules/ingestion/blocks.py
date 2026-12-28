"""The structure every parser produces, whatever the file format."""

from dataclasses import asdict, dataclass
from typing import Any, Literal, Self

BlockKind = Literal["heading", "paragraph", "list", "table", "code"]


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
    line_start: int
    line_end: int
    level: int = 0  # headings only: 1 is the highest

    def to_json(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Self:
        return cls(**data)
