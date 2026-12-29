"""The evaluation set must stay correct when its documents are edited."""

from uuid import uuid4

from evaluation.dataset import Case, Quote, load_cases, load_corpus
from evaluation.lookalikes import make_lookalikes
from evaluation.metrics import ranks, score

from documind.modules.retrieval.search import Passage


def test_every_quote_is_whole_in_one_passage() -> None:
    corpus = {file.name: file for file in load_corpus()}
    cases = load_cases()
    assert len(cases) >= 40
    assert len({case.id for case in cases}) == len(cases)
    for case in cases:
        assert bool(case.evidence) == (case.kind != "unanswerable")
        assert bool(case.facts) == bool(case.evidence)
        assert bool(case.history) == (case.kind == "followup") == bool(case.standalone)
        for quote in case.evidence:
            found = [d for d in corpus[quote.document].drafts if quote.quote in d.content]
            assert len(found) == 1, (case.id, quote)


def _passage(title: str, content: str) -> Passage:
    ids = [uuid4() for _ in range(3)]
    return Passage(*ids, 1, title, (), "", content, 1, *(None,) * 6)


def test_metrics() -> None:
    one = Case("a", "single", "?", (Quote("x", "yes"),))
    two = Case("b", "multi", "?", (Quote("x", "yes"), Quote("y", "no")))
    wrong, x, y = _passage("y", "yes"), _passage("x", "oh yes"), _passage("y", "no")
    assert ranks(two, [wrong, x, y]) == [2, 3]
    perfect = score([(one, [x]), (two, [y, x])])
    assert (perfect.complete_at_1, perfect.reciprocal_rank) == (1, 1)
    late = score([(one, [wrong, x]), (two, [x, wrong])])
    assert (late.complete_at_1, late.complete_at_3, late.reciprocal_rank) == (0, 0.5, 0.75)
    assert score([(Case("c", "unanswerable", "?", ()), [x])]).complete_at_1 == 0


def test_lookalikes_contain_no_answers() -> None:
    corpus = load_corpus()
    lookalikes = make_lookalikes(corpus)
    assert [f.data for f in lookalikes] == [f.data for f in make_lookalikes(corpus)]
    assert not {f.name for f in lookalikes} & {f.name for f in corpus}
    for word in (b"France", b"HX-400", b"2024", b"ERR-6001", b"ERR-403", b"ERR-512"):
        assert not [f.name for f in lookalikes if word in f.data], word
