"""Measures search and answers with real models: ``make evaluate``.

It uses a temporary database, never the running application. Services come from the
command line, and default to Ollama and ``make reranker`` on this machine.
"""

import argparse
import asyncio
import json
import time
from collections.abc import Sequence
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import structlog
from pydantic import SecretStr
from tests.integration.postgres import DatabaseUrls, connect, start_postgres

from documind.core.settings import ApiSettings
from documind.db.database import Database
from documind.modules.conversations import store
from documind.modules.conversations.answering import AnswerService, Question
from documind.modules.retrieval.config import DEFAULT_CONFIG
from documind.modules.retrieval.retriever import Retrieval, Retriever
from documind.modules.retrieval.search import Scope, search_by_meaning
from documind.providers.embedding import Embedder
from documind.providers.llm import create_model
from documind.providers.reranking import Reranker
from evaluation.dataset import Case, load_cases, load_corpus
from evaluation.harness import (
    Library,
    NoCache,
    RememberingEmbedder,
    RememberingReranker,
    build_library,
    search_all,
    without_thresholds,
)
from evaluation.lookalikes import make_lookalikes
from evaluation.metrics import ranks, score

Results = list[tuple[Case, Retrieval]]


def show(name: str, results: Results) -> None:
    s = score([(case, [e.passage for e in r.evidence]) for case, r in results])
    print(
        f"{name:32} {s.complete_at_1:6.0%} {s.complete_at_3:6.0%}"
        f" {s.complete_at_10:6.0%} {s.reciprocal_rank:8.2f}"
    )


async def compare_searches(
    api: Database, settings: ApiSettings, embedder: Embedder, library: Library, cases: list[Case]
) -> None:
    base = without_thresholds(DEFAULT_CONFIG)
    none = Reranker(settings.model_copy(update={"reranker_base_url": None}))
    reranker = RememberingReranker(settings)
    searches = {
        "keyword": replace(base, use_semantic_search=False),
        "semantic": replace(base, use_keyword_search=False),
        "hybrid": base,
    }
    print(f"\n{'evidence complete within first':32} {'1':>6} {'3':>6} {'10':>6} {'rank':>8}")
    await show_similarities(api, embedder, library, cases)
    reranked: Results = []
    for name, config in searches.items():
        show(name, await search_all(api, embedder, none, config, library.reader, cases))
    print("\nQuestions whose evidence is among the candidates for reranking:")
    counts = (10, 15, 20, 30)
    print(f"{'candidates':32}", *(f"{count:6}" for count in counts))
    for name, config in searches.items():
        wide = replace(config, max_passages=max(counts), context_tokens=10**9)
        results = await search_all(api, embedder, none, wide, library.reader, cases)
        found = [ranks(c, [e.passage for e in r.evidence]) for c, r in results if c.evidence]
        shares = (
            sum(all(rank and rank <= count for rank in quotes) for quotes in found) / len(found)
            for count in counts
        )
        print(f"{name:32}", *(f"{share:6.0%}" for share in shares))
    print()
    if reranker.model is None:
        return
    for name, config in searches.items():
        reranked = await search_all(api, embedder, reranker, config, library.reader, cases)
        show(f"{name}, reranked", reranked)
    await show_thresholds(reranked)
    await reranker.close()


async def show_similarities(
    api: Database, embedder: Embedder, library: Library, cases: list[Case]
) -> None:
    """Without a reranker, the closest passage decides whether to answer at all."""
    closest: dict[bool, list[float]] = {True: [], False: []}
    for case in cases:
        vector = await embedder.embed_question(case.complete_question)
        async with api.tenant_session(library.reader.tenant_id) as db:
            found = await search_by_meaning(
                db, Scope(library.reader), vector, embedder.model, DEFAULT_CONFIG
            )
        closest[bool(case.evidence)].append(round(found[0][1], 2))
    print("\nSimilarity of the closest passage, lowest first:")
    print("  with an answer   ", *sorted(closest[True])[:12])
    print("  without an answer", *sorted(closest[False]))


async def show_thresholds(results: Results) -> None:
    print("\nBest score of each question without an answer:")
    for case, r in results:
        if not case.evidence:
            print(f"  {r.evidence[0].score or 0:.3f}  {case.question}")
    print("Lowest scores of evidence that is needed:")
    needed = []
    for case, r in results:
        for quote, rank in zip(
            case.evidence, ranks(case, [e.passage for e in r.evidence]), strict=True
        ):
            needed.append(
                (r.evidence[rank - 1].score or 0 if rank else -1, case.id, quote.document)
            )
    for value, name, document in sorted(needed)[:8]:
        print(f"  {'missing' if value < 0 else f'{value:.3f}'}  {name}  {document}")


async def measure_speed(
    api: Database, settings: ApiSettings, library: Library, cases: list[Case]
) -> None:
    embedder, reranker = Embedder(settings), Reranker(settings)
    results = await search_all(api, embedder, reranker, DEFAULT_CONFIG, library.reader, cases)
    retriever = Retriever(api, embedder, reranker, NoCache(), DEFAULT_CONFIG)
    await retriever.find(Scope(library.reader), "warm up")
    print("\nmilliseconds                         p50    p95")
    stages: dict[str, list[float]] = {}
    for _, result in results[1:]:
        for stage, value in result.stage_ms.items():
            stages.setdefault(stage, []).append(value)
    for stage, values in stages.items():
        values.sort()
        print(f"{stage:32} {values[len(values) // 2]:7.0f} {values[int(len(values) * 0.95)]:6.0f}")


async def answer_all(
    api: Database, settings: ApiSettings, library: Library, cases: list[Case]
) -> list[dict[str, Any]]:
    model = create_model(settings, settings.llm_model)
    # Search first, then answer. All models at once may not fit into memory, and taking
    # turns would make every answer slow. Follow-ups still search while they are answered.
    embedder, reranker = RememberingEmbedder(settings), RememberingReranker(settings)
    opening = [Case(c.id, c.kind, c.history[0] if c.history else c.question, ()) for c in cases]
    await search_all(api, embedder, reranker, DEFAULT_CONFIG, library.reader, opening)
    service = AnswerService(
        api,
        Retriever(api, embedder, reranker, NoCache(), DEFAULT_CONFIG),
        model,
        model,
        DEFAULT_CONFIG,
        described_models={"llm_model": model.model},
        timeout_seconds=settings.answer_timeout_seconds,
    )
    limits = store.Limits(settings.answer_timeout_seconds, 10**9, 10**9)
    report = []
    for case in cases:
        async with api.tenant_session(library.reader.tenant_id, library.reader.user_id) as db:
            conversation: UUID = (await store.create(db, library.reader, "", [])).id
        for text in (*case.history, case.question):
            started = time.perf_counter()
            async with api.tenant_session(library.reader.tenant_id, library.reader.user_id) as db:
                asked = await store.ask(
                    db,
                    library.reader,
                    await store.get(db, library.reader, conversation),
                    text,
                    uuid4(),
                    limits,
                )
            answer, cited, end, first = "", list[str](), {"grounding": "error"}, None
            async for event in service.stream(
                library.reader, Question(text, conversation, asked, ())
            ):
                match event.name:
                    case "delta":
                        first = first or time.perf_counter() - started
                        answer += event.data["text"]
                    case "citation":
                        cited.append(event.data["title"])
                    case "done":
                        end = event.data
        needed = {quote.document for quote in case.evidence}
        is_declined = end["grounding"] == "declined"
        problems = []
        if is_declined and needed:
            problems.append("declined although the answer is there")
        elif not is_declined and not needed:
            problems.append("answered although nothing says so")
        else:
            if not case.is_answered_by(answer):
                problems.append("a fact is missing or wrong")
            if not needed <= set(cited):
                problems.append("a needed document is not cited")
        report.append(
            {
                "id": case.id,
                "question": case.question,
                "ok": not problems,
                "problems": problems,
                "grounding": end["grounding"],
                "cited": cited,
                # Citing a similar document next to the right one misleads the reader.
                "cites_others": bool(needed) and not set(cited) <= needed,
                "answer": answer,
                "first_text_seconds": round(first or 0, 1),
                "seconds": round(time.perf_counter() - started, 1),
            }
        )
        print(f"{'; '.join(problems) or 'ok':8} {case.id:16} {answer!r}", flush=True)
    await model.close()
    return report


async def run(
    urls: DatabaseUrls, settings: ApiSettings, options: argparse.Namespace
) -> list[dict[str, Any]]:
    owner, api = connect(settings, urls.owner), connect(settings, urls.api)
    cases = [case for case in load_cases() if options.only in case.id]
    embedder = RememberingEmbedder(settings)
    files = load_corpus()
    if options.large:
        files += make_lookalikes(files)
    library = await build_library(owner, settings, embedder, files)
    print(f"{len(cases)} questions, {library.passages} passages")
    report: list[dict[str, Any]] = []
    if options.answers:
        report = await answer_all(api, settings, library, cases)
        summarize(report)
    else:
        await compare_searches(api, settings, embedder, library, cases)
        await measure_speed(api, settings, library, cases)
    await owner.close()
    await api.close()
    return report


def summarize(report: Sequence[dict[str, Any]]) -> None:
    groups: dict[str, list[bool]] = {}
    for item in report:
        groups.setdefault(item["id"].rpartition("-")[0], []).append(item["ok"])
    print("\nRight facts from the right documents, or rightly declined:")
    for name, values in groups.items():
        print(f"  {name:14} {sum(values)} of {len(values)}")
    others = [item["id"] for item in report if item["cites_others"]]
    print(f"  also cited a document that is not needed: {len(others)}", *others)
    first = sorted(item["first_text_seconds"] for item in report)
    print(f"  first text after {first[len(first) // 2]} s (median), {first[-1]} s (slowest)")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--answers", action="store_true", help="also write and check the answers")
    parser.add_argument("--large", action="store_true", help="add about 900 similar passages")
    parser.add_argument("--only", default="", help="cases whose ID contains this")
    parser.add_argument("--output", help="save the answers as JSON")
    parser.add_argument("--embedding-url", default="http://localhost:11434/v1")
    parser.add_argument("--embedding-model", default="qwen3-embedding:0.6b")
    parser.add_argument("--query-prefix", default=None)
    parser.add_argument("--reranker-url", default="http://localhost:8082")
    parser.add_argument("--reranker-model", default="BAAI/bge-reranker-v2-m3")
    parser.add_argument("--llm-provider", default="openai")
    parser.add_argument("--llm-url", default="http://localhost:11434/v1")
    parser.add_argument("--llm-model", default="documind-answers")
    parser.add_argument("--llm-options", default='{"reasoning_effort": "none", "temperature": 0}')
    options = parser.parse_args()
    structlog.configure(wrapper_class=structlog.make_filtering_bound_logger(40))
    changes = (
        {} if options.query_prefix is None else {"embedding_query_prefix": options.query_prefix}
    )
    with start_postgres() as urls:
        settings = ApiSettings.model_validate(
            {
                "environment": "local",
                "database_url": SecretStr(urls.api),
                "access_token_secret": SecretStr("x" * 32),
                "allowed_origins": frozenset(),
                # Not used here, but required.
                **dict.fromkeys(("broker_url", "cache_url"), SecretStr("redis://127.0.0.1:1")),
                "s3_bucket": "unused",
                "s3_access_key_id": SecretStr("unused"),
                "s3_secret_access_key": SecretStr("unused"),
                "embedding_base_url": options.embedding_url,
                "embedding_model": options.embedding_model,
                "reranker_base_url": options.reranker_url or None,
                "reranker_model": options.reranker_model,
                "reranker_timeout_seconds": 60,
                "llm_provider": options.llm_provider,
                "llm_base_url": options.llm_url,
                "llm_model": options.llm_model,
                "llm_options": json.loads(options.llm_options),
                **changes,
            }
        )
        report = asyncio.run(run(urls, settings, options))
    if options.output:
        content = {"config": asdict(DEFAULT_CONFIG), "answers": report}
        Path(options.output).write_text(json.dumps(content, indent=2))


if __name__ == "__main__":
    main()
