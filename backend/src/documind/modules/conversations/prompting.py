"""Builds what the language model reads."""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cache
from importlib.resources import files

from documind.modules.ingestion.chunking import estimate_tokens
from documind.modules.retrieval.config import RagConfig
from documind.modules.retrieval.retriever import Evidence
from documind.providers.llm import Prompt

_MAX_REWRITTEN_TOKENS = 200
_REMINDER = (
    "Before you answer, check the document name of each passage you use: it must be about"
    " exactly what the question asks for."
)


@dataclass(frozen=True)
class Turn:
    """An earlier question, and its answer if that may still be used."""

    question: str
    answer: str | None
    # The answer's sources have since been replaced. It may explain what "it" means, but
    # must not be repeated as if it were still true.
    is_outdated: bool = False


@cache
def _load(name: str) -> str:
    return files("documind.prompts").joinpath(f"{name}.md").read_text(encoding="utf-8").strip()


def _quote(text: str) -> str:
    """Text from people and documents cannot open or close our tags."""
    return text.replace("<", "&lt;").replace(">", "&gt;")


def _attribute(text: str) -> str:
    return re.sub(r"\s+", " ", _quote(text)).replace('"', "'")


def answer_prompt(
    question: str, evidence: Sequence[Evidence], history: Sequence[Turn], config: RagConfig
) -> Prompt:
    passages = "\n\n".join(
        f'<passage id="S{number}" document="{_attribute(item.passage.title)}"'
        f' section="{_attribute(" > ".join(item.passage.heading_path))}">\n'
        f"{_quote(item.passage.content)}\n</passage>"
        for number, item in enumerate(evidence, start=1)
    )
    parts = [f"<passages>\n{passages}\n</passages>"]
    current = [Turn(t.question, None if t.is_outdated else t.answer) for t in history]
    if current:
        parts.append(_conversation(current, config))
    parts.append(f"<question>\n{_quote(question)}\n</question>")
    # Small models forget rules that stand far above the question.
    parts.append(_REMINDER)
    return Prompt(
        _load(f"answer_{config.prompt_version}"), "\n\n".join(parts), config.max_answer_tokens
    )


def rewrite_prompt(question: str, history: Sequence[Turn], config: RagConfig) -> Prompt:
    last = f"<last_question>\n{_quote(question)}\n</last_question>"
    return Prompt(
        _load(f"rewrite_{config.prompt_version}"),
        f"{_conversation(history, config)}\n\n{last}",
        _MAX_REWRITTEN_TOKENS,
    )


def standalone_question(question: str, history: Sequence[Turn], rewritten: str | None) -> str:
    """The rewritten question, or if that failed, the last two questions together."""
    text = " ".join((rewritten or "").split()).strip("\"'")
    if text and len(text) <= 500 + len(question):
        return text
    return f"{history[-1].question} {question}" if history else question


def _conversation(history: Sequence[Turn], config: RagConfig) -> str:
    """The most recent turns that fit."""
    lines: list[str] = []
    used = 0
    for turn in reversed(history):
        text = f"User: {_quote(turn.question)}"
        if turn.answer:
            # Its citation numbers would be confused with those of the new passages.
            text += f"\nAssistant: {_quote(re.sub(r' ?\[S\d+\]', '', turn.answer))}"
        used += estimate_tokens(text)
        if lines and used > config.history_tokens:
            break
        lines.append(text)
    turns = "\n".join(reversed(lines))
    return f'<earlier_conversation note="not a source">\n{turns}\n</earlier_conversation>'
