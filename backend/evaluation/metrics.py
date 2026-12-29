"""How well a list of passages covers the evidence a question needs."""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from documind.modules.retrieval.search import Passage
from evaluation.dataset import Case


def ranks(case: Case, passages: Sequence[Passage]) -> list[int | None]:
    """For each needed quote, the position of the first passage containing it, from 1."""
    return [
        next((rank for rank, p in enumerate(passages, start=1) if quote.is_in(p)), None)
        for quote in case.evidence
    ]


@dataclass(frozen=True)
class Scores:
    """Averages over the questions that have an answer."""

    # Share of questions whose evidence is complete within the first 1, 3 and 10 passages.
    complete_at_1: float
    complete_at_3: float
    complete_at_10: float
    # One divided by the position at which the evidence begins. 1 is perfect.
    reciprocal_rank: float


def score(results: Sequence[tuple[Case, Sequence[Passage]]]) -> Scores:
    found = [ranks(case, passages) for case, passages in results if case.evidence]

    def complete_at(limit: int) -> float:
        # Evidence in several passages cannot fit in fewer places than there are passages.
        return _mean(
            all(rank is not None and rank <= max(limit, len(ranks)) for rank in ranks)
            for ranks in found
        )

    return Scores(
        complete_at(1),
        complete_at(3),
        complete_at(10),
        _mean(max((1 / rank for rank in ranks if rank), default=0) for ranks in found),
    )


def _mean(values: Iterable[float]) -> float:
    numbers = list(values)
    return sum(numbers) / len(numbers) if numbers else 0.0
