"""Every choice that affects the quality of an answer, in one place."""

from dataclasses import dataclass


@dataclass(frozen=True)
class RagConfig:
    """The defaults were chosen with ``scripts/evaluate.py``. See docs/03-rag-pipeline.md."""

    # Turned off only to measure what each contributes.
    use_semantic_search: bool = True
    use_keyword_search: bool = True

    # Passages taken from each search, then kept after combining both.
    search_results: int = 40
    rerank_candidates: int = 15  # this decides how long reranking takes
    # Reciprocal rank fusion: larger values make the top ranks matter less.
    fusion_constant: int = 60
    # Up to this many readable passages, compare the question with every one. Nothing
    # is missed, which the approximate index cannot promise once access limits results.
    exact_search_limit: int = 100_000

    # Below these, a passage is not evidence. If none is left, the question is declined.
    # Deliberately low: useful passages scored as little as 0.013, and what gets through
    # by mistake costs one call to the language model, which then declines.
    min_rerank_score: float = 0.003
    # Used instead when there is no reranker. Depends on the embedding model. It stops only
    # questions about something else entirely, because similarity cannot tell the rest apart.
    min_similarity: float = 0.3

    # What the model is shown.
    context_tokens: int = 3500
    max_passages: int = 10

    # Earlier messages of the same conversation.
    history_messages: int = 6
    history_tokens: int = 1500

    prompt_version: str = "v1"
    max_answer_tokens: int = 2000


DEFAULT_CONFIG = RagConfig()
