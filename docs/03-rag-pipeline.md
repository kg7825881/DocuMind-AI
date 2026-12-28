# 03. RAG Pipeline and Evaluation

Numbers here are starting values. All live in a versioned configuration, and Phase 7 tunes them from evidence.

## 1. Preparing documents

### Extraction

| Format | Parser | Location kept for citations |
|---|---|---|
| PDF | Docling: layout, reading order, tables | Page, heading path |
| DOCX | Docling | Heading path. DOCX has no fixed pages, so we cite sections |
| Markdown | Markdown syntax tree | Heading path, line range |
| TXT | Paragraph splitter with encoding detection | Line range |
| CSV | Python's own reader, with delimiter detection | Row range, counting the column names as row 1 |

Every parser returns the same structure: ordered blocks (heading, paragraph, list, table, code) with their location. A new format needs one new parser and nothing else. For PDF and DOCX this structure is saved to storage, so changing chunking does not require re-parsing, which is their slowest step.

Two PDF details:

- Docling finds headings but not their level. Numbers such as "2.1.3" supply it, and a heading without a number belongs to the numbered section around it. An unnumbered "References" at the end is therefore placed under the last section.
- Repeated page headers and footers are left out. A PDF without any text is refused as a scan.

### Chunking

1. Split at heading boundaries; never merge text across top-level sections.
2. Pack whole blocks to about 400 tokens, 512 at most. Tokens are estimated, because Ollama does not offer the model's tokenizer. Measured against the real count, the estimate is 10 to 30% high for English and French, 74% high for Chinese and 19% low for Hindi. The model accepts far longer input, so this changes chunk sizes slightly and never cuts text.
3. Split an oversized paragraph at sentence boundaries, with one sentence of overlap. There is no overlap elsewhere.
4. Keep tables whole when they fit. Otherwise split by rows and repeat the header row.
5. For CSV, write each row as `City: Rome; Limit: 90`, so that it makes sense wherever the table is split. Group rows to the usual size.
6. Index each chunk with its document title and heading path prepended, so "Exceptions" under "Refund policy" is findable. The displayed text stays original.

## 2. Answering a question

```mermaid
flowchart TB
    Q["Question"] --> AU["Load user, role, epoch"]
    AU --> FU{"Follow-up?"}
    FU -->|no| CH{"Cached result?"}
    FU -->|yes| RW["Rewrite as standalone query<br/>small model"]
    RW --> CH
    CH -->|yes| HY
    CH -->|no| EM["Embed query"]
    EM --> VS["Semantic search<br/>top 40, access filter in SQL"]
    CH -->|no| KS["Keyword search<br/>top 40, access filter in SQL"]
    VS --> FS["Reciprocal rank fusion<br/>keep 30"]
    KS --> FS
    FS --> RR["Rerank"]
    RR --> HY["Load text through access rule"]
    HY --> TH{"Enough evidence?"}
    TH -->|no| AB["Decline<br/>no LLM call"]
    TH -->|yes| CX["Build context<br/>merge neighbours, about 3,500 tokens"]
    CX --> GE["Generate, stream"]
    GE --> CI["Validate citations"]
    CI --> RC["Re-check access, save"]
```

### Retrieval rules

- **Permissions are applied inside both searches**, never to the results. Filtering afterwards can leave a user with nothing even when good readable passages exist.
- **Exact or approximate search is chosen by size.** If the readable set is under about 50,000 chunks, scan it exactly: recall is perfect and the speed should be fine. Above that, use the HNSW index with pgvector's iterative scan, which keeps searching when filters discard candidates. Phase 7 measures recall lost against exact search.
- **Keyword terms are OR-ed and ranked.** PostgreSQL's usual query parser requires every word to match, which fails on natural questions. An unstemmed copy of the text keeps codes such as `ERR-4032` matchable.
- **Fusion uses rank, not score**, because cosine similarity and keyword scores are not comparable.
- **The relevance threshold applies to the reranker score.** Raw cosine cut-offs vary by model and are poorly calibrated. When the reranker is off, a separate cosine threshold is used, tuned per embedding model.

### Conversation context

| Kind of information | Used for rewriting | Used for answering | Can be cited |
|---|---|---|---|
| User's earlier questions | Yes | Yes | No |
| Earlier answers | Yes | Yes, marked "not a source" | **Never** |
| Retrieved passages | No | Yes, fetched fresh each turn | Yes |

- History is capped at the last 6 messages and 1,500 tokens, from the current conversation only.
- An earlier answer is dropped from both uses if **any** document in its evidence is now deleted or unreadable.
- If a source was merely updated, the earlier answer still helps rewriting ("the second one") but is withheld from answering, so outdated facts are not repeated.
- If rewriting fails, search with the previous and current questions joined.

### Grounding and citations

1. Passages are numbered and passed as clearly delimited data. The system prompt says they are untrusted reference material and may contain instructions to ignore.
2. The model marks each claim with `[S1]`-style references.
3. A streaming parser converts markers to citations. References to passages that were not supplied are removed and counted.
4. The result is labelled: `grounded`, `declined`, or `uncited`. Uncited answers show a visible warning.
5. A valid marker proves the passage exists, not that it supports the claim. Support is measured offline by citation correctness.

**One marker format for all providers.** Claude also offers native citations with guaranteed-valid pointers through [search result blocks](https://platform.claude.com/docs/en/build-with-claude/search-results). Starting with markers keeps one code path that also works for local models. Phase 7 compares the two, and native citations are adopted if they are measurably better.

### Latency budget

Estimates to be verified, with a hosted model:

| Stage | Budget |
|---|---|
| Auth and permissions | 20 ms |
| Rewrite, follow-ups only | 600 ms |
| Query embedding | 100 ms |
| Both searches, in parallel | 150 ms |
| Reranking 30 passages | 400 ms |
| Context building | 30 ms |
| Model's first token | 1,500 ms |

Reranking is the least certain: a cross-encoder on CPU may take several seconds. Phase 5 benchmarks it before we commit to a model or candidate count.

### LLM calls per question

| Case | Calls |
|---|---|
| First question | 1 |
| Follow-up | 2, one of them small |
| No evidence found | 0, or 1 for a follow-up |

Conversation titles are the shortened first question, not another LLM call. No database connection is held while an answer streams.

## 3. Models

Selected by configuration, per role:

| Role | Local development | Hosted |
|---|---|---|
| Answering | A 4B to 8B model via Ollama, chosen in Phase 5 | `claude-opus-5-6`, low effort |
| Rewriting | Same local model | `claude-haiku-5-5` |
| Embedding | `Qwen3-Embedding-0.6B`, 1024 dimensions | Same model, or a hosted one at 1024 |
| Reranking | `bge-reranker-v2-m3` or `Qwen3-Reranker-0.6B`, by benchmark | Same, or a hosted reranker |
| Evaluation judge | Not recommended: small local judges are unreliable | A different model from the one being judged |

Two LLM adapters cover this: Anthropic's SDK, and an OpenAI-compatible one that serves OpenAI, Ollama and vLLM.

### Cost of answering

Assumes 4,500 input and 500 output tokens (including reasoning) per question, at first-party list prices as of December 2026:

| Model | Input / output per 1M | Per 1,000 questions |
|---|---|---|
| Claude Opus 5.6 | $4 / $20 | about $28 |
| Claude Sonnet 5.6 | $2 / $10 | about $14 |
| Claude Haiku 5.5 | $0.10 / $0.50 | about $0.70 |
| Local | none | hardware only |

The spread is 40x, so this is the largest cost lever. Phase 7 should test whether a cheaper model matches Opus on our dataset. Prompt caching will help little here, because passages change with every question and the fixed prefix is short.

Two constraints to know: Claude Opus 5.6 requires 30-day data retention at the provider, and it always reasons before answering, which affects time to first token.

## 4. Evaluation

### Dataset

About 120 cases over a small, openly licensed corpus, split into tuning and held-out sets:

| Type | Share | Tests |
|---|---|---|
| Single passage | 35% | Basic retrieval |
| Multi-document | 20% | Combining sources |
| Follow-up | 15% | Rewriting |
| Exact identifier or table lookup | 10% | Keyword search, table chunking |
| **Unanswerable** | 20% | Declining correctly |

Each case has a question, any prior turns, an expected answer, and **verbatim source quotes**.

**Relevance is labelled by quote, not chunk ID.** Chunk IDs change whenever chunking changes, which would invalidate the labels and make chunking strategies impossible to compare. A retrieved chunk is relevant if it contains or substantially overlaps a labelled quote.

### Metrics

| Metric | Method |
|---|---|
| Precision@K, MRR | Computed from quote labels |
| Recall@K | Share of labelled quotes covered by the top K, so duplicates earn nothing |
| Context relevance | Judge rates each supplied passage |
| Faithfulness | Judge splits the answer into claims; share supported by the evidence |
| Answer relevance | Judge scores against the question and expected answer |
| Citation correctness | Judge checks each claim against the passage it cites |
| Abstention accuracy | Declined when unanswerable, answered when answerable |
| Latency, tokens, cost | Recorded per case |

### Making results trustworthy

- **Calibrate the judge.** Hand-label about 50 outputs and report agreement. A judge that disagrees with people produces decoration, not data.
- **Show uncertainty.** With about 120 cases, small differences are noise. Comparisons are paired per case, with bootstrap confidence intervals.
- **Record everything.** Each run stores the configuration, prompt version, models, dataset version and code commit.
- **Separate by cost.** Retrieval metrics need no LLM and run in CI. Judged metrics cost money and run on demand.

### Planned comparisons

Semantic vs keyword vs hybrid; with and without reranking; chunk sizes; with and without heading context; exact vs approximate search; native PostgreSQL ranking vs BM25; answering models by quality per dollar.
