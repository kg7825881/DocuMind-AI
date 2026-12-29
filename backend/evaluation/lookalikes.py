"""Makes the library larger, with documents that resemble the ones asked about.

A question is easy among a hundred passages. In an organization, the right passage sits
among many that differ only in a country, a year, a model or an error code.
"""

import random
import re
from collections.abc import Iterator

from evaluation.dataset import SourceFile

# None of these may answer a question that is meant to have no answer.
_COUNTRIES = [
    "Austria",
    "Belgium",
    "Brazil",
    "Canada",
    "Chile",
    "Croatia",
    "Denmark",
    "Estonia",
    "Finland",
    "Greece",
    "Hungary",
    "Iceland",
    "Italy",
    "Japan",
    "Kenya",
    "Latvia",
    "Lithuania",
    "Malaysia",
    "Mexico",
    "Morocco",
    "Norway",
    "Peru",
    "Poland",
    "Portugal",
    "Romania",
    "Singapore",
    "Slovakia",
    "Slovenia",
    "Spain",
    "Sweden",
    "Thailand",
    "Turkey",
    "Vietnam",
]
_YEARS = range(2005, 2023)
_MODELS = [f"HX-{number}" for number in range(410, 1000, 20)]
_CITIES = "Bergen Graz Porto Tartu Lyon Turin Malmo Gdansk Osaka Lima Nairobi Quito".split()  # noqa: SIM905


def make_lookalikes(corpus: list[SourceFile]) -> list[SourceFile]:
    """The same documents every time, with other numbers in them."""
    text = {file.name: file.data.decode() for file in corpus}
    pick = random.Random(7)  # noqa: S311

    def vary(source: str, *names: tuple[str, str]) -> bytes:
        for old, new in names:
            source = source.replace(old, new)
        kept = {new for _, new in names}
        words = re.split(r"([A-Z]+-\d+|\d+)", source)
        # Codes keep their form. Other numbers change a little.
        return "".join(_other(word, pick, kept) for word in words).encode()

    def documents() -> Iterator[tuple[str, bytes]]:
        for country in _COUNTRIES:
            base = pick.choice(["germany", "ireland", "india"])
            source = text[f"leave-policy-{base}.md"]
            names = ((base.capitalize(), country), ("GmbH", ""), ("Pvt Ltd", ""))
            yield f"leave-policy-{country.lower()}.md", vary(source, *names)
        for year in _YEARS:
            base = pick.choice(["2025", "2026"])
            source = text[f"travel-policy-{base}.md"]
            yield f"travel-policy-{year}.md", vary(source, (base, str(year)))
        for model in _MODELS:
            base = pick.choice(["HX-200", "HX-300"])
            source = text[f"{base.lower()}-manual.md"]
            yield f"{model.lower()}-manual.md", vary(source, (base, model))
        for city in _CITIES:
            source = text["dublin-office.md"]
            yield f"{city.lower()}-office.md", vary(source, ("Dublin", city), ("Liffey", "Atlas"))
        for number in range(12):
            source = text["service-desk-runbook.md"]
            codes = [(code, f"ERR-{pick.randint(7000, 9999)}") for code in _codes(source)]
            yield f"plant-{number + 1}-runbook.md", vary(source, *codes, ("Service desk", "Plant"))

    return [SourceFile(name, data, "text/markdown") for name, data in documents()]


def _codes(source: str) -> list[str]:
    return sorted(set(re.findall(r"ERR-\d+", source)))


def _other(word: str, pick: random.Random, kept: set[str]) -> str:
    if word in kept or not word.isdigit():
        return word
    return str(max(1, int(word) + pick.randint(1, 9)))
