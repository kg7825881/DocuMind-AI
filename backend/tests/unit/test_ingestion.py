"""Reading and splitting documents."""

import pytest

from documind.modules.ingestion import sandbox
from documind.modules.ingestion.blocks import Block, DocumentError
from documind.modules.ingestion.chunking import MAX_TOKENS, chunk, estimate_tokens
from documind.modules.ingestion.parsers import decode, parse_markdown, parse_text


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16", "cp1252"])
def test_common_encodings_are_recognized(encoding: str) -> None:
    text = "Les employés français reçoivent leur prime à Noël, même après un congé."
    assert decode((text * 5).encode(encoding)) == text * 5


def test_central_european_text_is_not_mistaken_for_western() -> None:
    text = "Pracownicy otrzymują premię świąteczną również po dłuższej nieobecności w źródle. " * 5
    assert decode(text.encode("cp1250")) == text


def test_text_that_cannot_be_read_is_refused() -> None:
    with pytest.raises(DocumentError) as caught:
        decode(bytes(range(128, 256)) * 50 + b"\x81\x8d\x8f" * 100)
    assert caught.value.code == "unreadable_text"


def test_characters_the_database_refuses_are_removed() -> None:
    assert decode(b"a\x00b\r\nc") == "ab\nc"


def test_paragraphs_know_their_lines() -> None:
    assert parse_text("one\ntwo\n\n\nthree") == [
        Block("paragraph", "one\ntwo", 1, 2),
        Block("paragraph", "three", 5, 5),
    ]


def test_markdown_structure_and_metadata() -> None:
    source = (
        "---\ntitle: X\n---\n# A `b`\n\ntext\n\n| h |\n|---|\n| 1 |\n\n- x\n- y\n\n```\n# no\n```\n"
    )
    assert parse_markdown(source) == [
        Block("paragraph", "title: X", 2, 2),
        Block("heading", "A `b`", 4, 4, 1),
        Block("paragraph", "text", 6, 6),
        Block("table", "| h |\n|---|\n| 1 |", 8, 10),
        Block("list", "- x\n- y", 12, 13),
        Block("code", "```\n# no\n```", 15, 17),
    ]


def test_chunks_follow_headings() -> None:
    drafts = chunk(parse_markdown("# A\n\n## B\n\none\n\n### C\n\ntwo\n\n## D\n\n# E\n\nthree"))
    assert [(d.heading_path, d.content) for d in drafts] == [
        (("A", "B"), "one"),
        (("A", "B", "C"), "two"),
        (("A", "D"), "D"),  # nothing below it, but its words must stay findable
        (("E",), "three"),
    ]
    assert drafts[1].header("Guide") == "Guide > A > B > C"


SENTENCES = " ".join(f"Sentence number {n} says something about topic {n}." for n in range(300))
TABLE = "| id | name |\n|---|---|\n" + "\n".join(f"| {n} | person {n} |" for n in range(400))


@pytest.mark.parametrize(
    "text",
    [
        SENTENCES,
        SENTENCES.replace(". ", ".\n"),
        "word " * 5000,
        "x" * 20_000,
        "退款将在三十天内完成。" * 300,
        TABLE,
        "```\n" + "\n".join(f"line_{n} = {n}" for n in range(500)) + "\n```",
    ],
    ids=["sentences", "lines", "no-sentences", "no-spaces", "chinese", "table", "code"],
)
def test_long_blocks_are_split_without_losing_text_or_place(text: str) -> None:
    lines = text.split("\n")
    drafts = chunk(parse_markdown(text))
    assert len(drafts) > 1
    joined = "".join(d.content for d in drafts)
    for token in {*text.split()}:
        if len(token) < 100:
            assert token in joined
    for draft in drafts:
        assert estimate_tokens(draft.content) <= MAX_TOKENS
        last_line = draft.content.split("\n")[-1].strip()
        assert last_line in lines[draft.line_end - 1]
    assert drafts[-1].line_end == len(lines)


def test_every_part_of_a_table_repeats_its_header() -> None:
    drafts = chunk(parse_markdown(TABLE))
    assert all(d.content.startswith("| id | name |\n|---|---|\n|") for d in drafts)
    assert drafts[1].line_start == drafts[0].line_end + 1


def test_split_paragraphs_overlap_by_one_sentence() -> None:
    first, second, *_ = chunk(parse_markdown(SENTENCES))
    assert second.content.startswith(first.content.rsplit(". ", 1)[1])


async def test_parsing_happens_without_the_workers_secrets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    given: dict[str, object] = {}
    start = sandbox.asyncio.create_subprocess_exec

    async def spy(*args: str, **options: object) -> object:
        given.update(options)
        return await start(*args, **options)  # type: ignore[arg-type]

    monkeypatch.setattr(sandbox.asyncio, "create_subprocess_exec", spy)
    assert await sandbox.parse(b"hello", "text/plain") == [Block("paragraph", "hello", 1, 1)]
    assert given["env"] == {}


async def test_a_parser_that_crashes_or_hangs_is_contained(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(DocumentError, match="too_complex"):
        await sandbox.parse(b"x", "unknown/type")
    monkeypatch.setattr(sandbox, "TIME_LIMIT_SECONDS", 0.01)
    with pytest.raises(DocumentError, match="too_complex"):
        await sandbox.parse(b"x", "text/plain")
