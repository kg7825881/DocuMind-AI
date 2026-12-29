"""Checks the model's citations while its answer is still arriving."""

import re
from collections.abc import Iterator
from dataclasses import dataclass, field

NOT_FOUND = "NOT_FOUND"

# "[S1]", and the variants models produce: "[S1, S2]", "[s1; 2]", "(S1)" is left alone.
_MARKER = re.compile(r"(\s*)\[\s*(S\d+(?:\s*[,;&]\s*S?\d+)*)\s*\]", re.IGNORECASE)
_UNFINISHED = re.compile(r"\s*(?:\[[\sS\d,;&]{0,40})?$", re.IGNORECASE)


@dataclass(frozen=True)
class Cited:
    """``marker`` is the number shown to the person; ``passage`` is the one supplied."""

    marker: int
    passage: int


@dataclass
class CitationReader:
    """Numbers sources in the order they are first used, and removes invented ones."""

    supplied: int
    invalid: int = 0
    markers: dict[int, int] = field(default_factory=dict)
    _pending: str = ""

    def read(self, text: str) -> Iterator[str | Cited]:
        """Text that is safe to show, and each source just before its first use."""
        self._pending += text
        # Keep back anything that may turn out to be the start of a marker.
        unfinished = _UNFINISHED.search(self._pending)
        end = unfinished.start() if unfinished else len(self._pending)
        ready, self._pending = self._pending[:end], self._pending[end:]
        yield from self._convert(ready)

    def finish(self) -> Iterator[str | Cited]:
        ready, self._pending = self._pending.rstrip(), ""
        yield from self._convert(ready)

    def _convert(self, text: str) -> Iterator[str | Cited]:
        position = 0
        for match in _MARKER.finditer(text):
            shown = ""
            for number in map(int, re.findall(r"\d+", match[2])):
                if not 1 <= number <= self.supplied:
                    self.invalid += 1
                    continue
                if number not in self.markers:
                    self.markers[number] = len(self.markers) + 1
                    yield Cited(self.markers[number], number)
                shown += f"[S{self.markers[number]}]"
            before = text[position : match.start()] + (match[1] + shown if shown else "")
            if before:
                yield before
            position = match.end()
        if text[position:]:
            yield text[position:]


@dataclass
class DeclineReader:
    """Recognizes an answer that is only ``NOT_FOUND``, before any of it is shown."""

    declined: bool = False
    _start: str | None = ""

    def read(self, text: str) -> str:
        """Text to pass on. Nothing while undecided, or once the model has declined."""
        if self.declined:
            return ""
        if self._start is None:
            return text
        self._start += text
        start = self._start.lstrip(" \n*`\"'[")
        if start.startswith(NOT_FOUND):
            self.declined = True
            return ""
        if NOT_FOUND.startswith(start):
            return ""
        text, self._start = self._start.lstrip(), None
        return text

    def finish(self) -> str:
        """Whatever was held back when the answer ended."""
        text, self._start = self._start or "", None
        return "" if self.declined else text.strip()
