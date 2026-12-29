"""Questions about an invented company, with the text that answers each of them."""

import json
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Literal

from documind.modules.ingestion.chunking import ChunkDraft, chunk
from documind.modules.retrieval.search import Passage
from documind.parser.read_file import read

FOLDER = Path(__file__).parent
MEDIA_TYPES = {".md": "text/markdown", ".csv": "text/csv"}

Kind = Literal["single", "exact", "multi", "followup", "unanswerable"]


@dataclass(frozen=True)
class Quote:
    document: str
    quote: str

    def is_in(self, passage: Passage) -> bool:
        return passage.title == self.document and self.quote in passage.content


@dataclass(frozen=True)
class Case:
    id: str
    kind: Kind
    question: str
    # All of it is needed. Empty means that the documents do not answer the question.
    evidence: tuple[Quote, ...]
    # Earlier questions, and what a person would understand the last one to mean.
    history: tuple[str, ...] = ()
    # A right answer contains one spelling of each fact.
    facts: tuple[tuple[str, ...], ...] = ()
    standalone: str = ""

    def is_answered_by(self, text: str) -> bool:
        text = text.lower()
        return all(any(form.lower() in text for form in fact) for fact in self.facts)

    @property
    def complete_question(self) -> str:
        return self.standalone or self.question


@dataclass(frozen=True)
class SourceFile:
    name: str
    data: bytes
    media_type: str

    @cached_property
    def drafts(self) -> list[ChunkDraft]:
        return chunk(read(self.data, self.media_type).blocks)


def load_cases() -> list[Case]:
    return [
        Case(
            **item
            | {
                "evidence": tuple(Quote(**quote) for quote in item["evidence"]),
                "history": tuple(item.get("history", ())),
                "facts": tuple(map(tuple, item.get("facts", ()))),
            }
        )
        for item in json.loads((FOLDER / "cases.json").read_text())
    ]


def load_corpus() -> list[SourceFile]:
    return [
        SourceFile(path.name, path.read_bytes(), MEDIA_TYPES[path.suffix])
        for path in sorted((FOLDER / "corpus").iterdir())
    ]
