# 03. RAG Pipeline and Evaluation

All numbers live in one place, `modules/retrieval/config.py`, and every answer records which ones produced it. Those marked in [Results](#results) were chosen by measuring; Phase 7 continues with more questions.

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
    FU -->|yes| RW["Rewrite as complete question"]
    RW --> CH
    CH -->|yes| HY
    CH -->|no| EM["Embed query"]
    EM --> VS["Semantic search<br/>top 40, access filter in SQL"]
    CH -->|no| KS["Keyword search<br/>top 40, access filter in SQL"]
    VS --> FS["Reciprocal rank fusion<br/>keep 15"]
    KS --> FS
    FS --> RR["Rerank"]
    RR --> HY["Load text through access rule"]
    HY --> TH{"Enough evidence?"}
    TH -->|no| AB["Decline<br/>no LLM call"]
    TH -->|yes| CX["Build context<br/>up to 10 passages, 3,500 tokens"]
    CX --> GE["Generate, stream"]
    GE --> CI["Validate citations"]
    CI --> RC["Re-check access, save"]
```

### Retrieval rules

- **Permissions are applied inside both searches**, never to the results. Filtering afterwards can leave a user with nothing even when good readable passages exist.
- **Exact or approximate search is chosen by size.** Up to 100,000 readable passages, all are compared: nothing is missed, and it takes about 100 ms. Above that, the HNSW index supplies 200 passages with pgvector's iterative scan, which keeps searching when filters discard candidates, and the best 40 of them are kept.
- **Keyword terms are OR-ed and ranked by rarity.** PostgreSQL's usual query parser requires every word to match, which fails on natural questions. See [04](04-data-model.md#main-indexes). An unstemmed copy of the text keeps codes such as `ERR-4032` matchable.
- **Fusion uses rank, not score**, because cosine similarity and keyword scores are not comparable.
- **The relevance threshold applies to the reranker score.** Raw cosine cut-offs vary by model and are poorly calibrated. When the reranker is off, a cosine threshold stops only questions about something else entirely.

### Conversation context

| Kind of information | Used for rewriting | Used for answering | Can be cited |
|---|---|---|---|
| User's earlier questions | Yes | Yes | No |
| Earlier answers | Yes | Yes, marked "not a source" | **Never** |
| Retrieved passages | No | Yes, fetched fresh each turn | Yes |

- The answering model receives the rewritten question, so it answers what was searched for.
- History is capped at the last 6 messages and 1,500 tokens, from the current conversation only.
- An earlier answer is dropped from both uses if **any** document in its evidence is now deleted or unreadable.
- If a source was merely updated, the earlier answer still helps rewriting ("the second one") but is withheld from answering, so outdated facts are not repeated.
- If rewriting fails, search with the previous and current questions joined.

### Grounding and citations

1. Passages are numbered and passed as clearly delimited data. Text that imitates our delimiters is escaped. The system prompt says they are untrusted reference material and may contain instructions to ignore.
2. The model marks each claim with `[S1]`-style references.
3. A streaming parser converts markers to citations. References to passages that were not supplied are removed and counted.
4. If the passages do not contain the answer, the model replies with one agreed word, which people never see. They get a fixed sentence instead.
5. The result is labelled: `grounded`, `declined`, or `uncited`. Uncited answers show a visible warning.
6. A valid marker proves the passage exists, not that it supports the claim. Support is measured offline by citation correctness.

**One marker format for all providers.** Claude also offers native citations with guaranteed-valid pointers through [search result blocks](https://platform.claude.com/docs/en/build-with-claude/search-results). Starting with markers keeps one code path that also works for local models. Phase 7 compares the two, and native citations are adopted if they are measurably better.

### Latency

Measured against the budget on a 16 GB M3 with local models. **The Mac was on battery in Low Power Mode,** which slows the graphics chip considerably, so expect better on mains power:

| Stage | Budget | Median | 95th percentile |
|---|---|---|---|
| Question embedding | 100 ms | 184 ms | 194 ms |
| Semantic search, 150,000 passages | 150 ms | 23 to 92 ms | 97 ms |
| Keyword search, 150,000 passages | 150 ms, in parallel | 120 to 170 ms | 320 ms |
| Reranking 15 passages | 400 ms | 454 ms | 1,532 ms |

**The target of 800 ms (NFR-2) was not met in this measurement,** because of reranking. It takes about 0.4 seconds for 15 short passages and 3.5 to 4 for 15 of full length. Phase 8 measures it again on the hardware of a real deployment. Without a reranker, retrieval takes about 0.3 to 0.5 seconds.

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
| Answering | `qwen3:8b` through Ollama, without reasoning | `claude-opus-5-6`, low effort |
| Rewriting | Same local model | `claude-haiku-5-5` |
| Embedding | `Qwen3-Embedding-0.6B`, 1024 dimensions | Same model, or a hosted one at 1024 |
| Reranking | `bge-reranker-v2-m3` | Same, or a hosted reranker |
| Evaluation judge | Not recommended: small local judges are unreliable | A different model from the one being judged |

**Ollama's window must be enlarged.** It gives models 4,096 tokens by default and silently drops what does not fit, which here would be evidence. `make models` creates `documind-answers`, the same model with 8,192, and `make check` sends a prompt long enough to notice.

**Hosted models are tested only against a stand-in so far,** which repeats the documented protocol. The first run with a real key should be `make check`.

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

### Results

`make evaluate` runs 40 questions about an invented company through the real search, in a temporary database. With `ARGS=--large`, the library also contains look-alikes that differ only in a country, year, model or error code: 903 passages in total. Share of the 33 answerable questions:

| Search | All evidence in the first 1 | 3 | 10 | Among the 15 candidates |
|---|---|---|---|---|
| Keyword | 67% | 82% | 91% | 91% |
| Semantic | 85% | 94% | 97% | 97% |
| Hybrid | 88% | 91% | 97% | **100%** |
| **Hybrid, reranked** | **94%** | **97%** | **100%** | |

- **Hybrid search is kept:** only it finds everything that the reranker needs.
- **Reranking is kept:** it brings the right passage to the top more often.
- **The threshold is deliberately low (0.003).** Needed evidence scored as little as 0.013, while some unanswerable questions scored up to 0.93, because a similar document exists. So it stops only 3 of the 7 unanswerable questions, and the language model has to decline the others.
- **15 candidates, not 30.** More found nothing further and take twice as long.
- **`bge-reranker-v2-m3`, not `Qwen3-Reranker-0.6B`.** Qwen's scores separate good from bad more clearly, but it was two to five times slower on the same passages.
- **The prefix for questions matters, down to a space.** With the exact text advised for the embedding model, semantic search put the evidence first for 88% of the questions in the small library, without any prefix for 76%, and with one space too many for 36%.

These are 33 questions, so a difference of one or two is noise. One question is 3%.

**Answers** by the local 8B model in the large library (`ARGS="--large --answers"`). An answer counts only if it contains the right facts and cites every needed document, or rightly declines:

| Questions | Right |
|---|---|
| About one passage | 16 of 16 |
| About a code or name | 8 of 8 |
| Needing two documents | 3 of 5 |
| Follow-ups | 4 of 4 |
| Without an answer | 7 of 7 declined |
| **Total** | **38 of 40** |

- The two misses: one right answer cited only one of its two documents, and one left out half of the instructions.
- One of the 33 answerable questions also cited documents about something else.
- **The first version gave the instructions for a different pump model,** with a valid citation. The prompt now makes the model check what each passage is about. People should still open the source before acting on something important.
- **Do not read this as 95% accuracy.** Both prompts were improved after seeing failures on these same questions, and the final rewriting prompt was rerun only on the follow-ups, which are all it affects. Phase 7 adds held-out questions.

### Dataset

Phase 7 extends the 40 cases to about 120, split into tuning and held-out sets:

| Type | Share | Tests |
|---|---|---|
| Single passage | 35% | Basic retrieval |
| Multi-document | 20% | Combining sources |
| Follow-up | 15% | Rewriting |
| Exact identifier or table lookup | 10% | Keyword search, table chunking |
| **Unanswerable** | 20% | Declining correctly |

Each case has a question, any prior turns, the facts a right answer contains, and **verbatim source quotes**.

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
- **Separate by cost.** CI checks that every quote still exists. Measuring needs real models, so it runs on demand.

### Planned comparisons

Semantic vs keyword vs hybrid; with and without reranking; chunk sizes; with and without heading context; exact vs approximate search; native PostgreSQL ranking vs BM25; answering models by quality per dollar.
