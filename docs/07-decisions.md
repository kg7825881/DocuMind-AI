# 07. Technology Decisions

Versions, licences and maintenance status were checked on 2026-12-27. Exact versions are pinned in Phase 2.

## 1. Changes to your proposed stack

| Brief | Recommendation | Why |
|---|---|---|
| S3-compatible storage (usually MinIO locally) | **SeaweedFS** locally, real S3 in the cloud | [MinIO's repository](https://github.com/minio/minio) is archived, and it [reportedly no longer receives security fixes](https://glukhov.org/data-infrastructure/object-storage/minio-dead/). SeaweedFS is active and Apache-2.0. Garage is a good AGPL alternative. RustFS (Apache-2.0) is also viable, but its stable releases are only weeks old |
| Evaluation in Phase 7 | **Minimal retrieval evaluation in Phase 5** | Phase 5 chooses chunking, fusion and reranking. Without measurement those choices are guesses, made expensive to revisit |
| CI/CD in Phase 9 | **CI in Phase 2**, deployment in Phase 9 | Tests that do not run automatically stop being trusted |
| Security tests in Phase 8 | Written **with each feature**; Phase 8 adds adversarial and load tests | Access control added later is access control with gaps |

Everything else in your stack is kept.

## 2. Decisions

### D1. PostgreSQL with pgvector, not a dedicated vector database
Permissions, version pointers and vectors share one transaction, which makes updates and deletions safe. A separate store would need synchronizing, and every synchronization gap is a potential leak.
**Cost:** search competes with other queries for memory, and filtered approximate search needs care.
**Revisit when:** beyond roughly 5 to 10 million chunks, or when measured latency misses its target.

### D2. PostgreSQL full-text search first, BM25 later if it earns its place
Built-in ranking ignores how rare a word is across the corpus, so it is weaker than BM25. It works on every managed PostgreSQL. [pg_textsearch](https://github.com/timescale/pg_textsearch) offers real BM25 under a permissive licence but [has limited managed hosting support](https://neon.com/faqs/pg-search-vs-pg-textsearch-vs-lakebase-search-bm25). Fusion uses only ranks and a reranker follows, which should shrink the gap. Phase 7 measures it.

### D3. Celery with Redis, with the database as the real job record
Celery is widely used and handles retries, scheduling and separate queues. Its weakness here is that a database commit and a Redis enqueue are not atomic, so jobs can be lost. The `jobs` table and sweep fix that.
**Alternative:** a PostgreSQL-backed queue such as Procrastinate enqueues inside the transaction and removes the sweep. It is arguably the simpler design. We keep Celery because you asked for it, Redis is needed anyway, and the fix is small.

### D4. No LangChain or LlamaIndex
We need two LLM calls, one embedding call and custom SQL with permission checks. A framework would hide the parts this project exists to demonstrate, and add an abstraction that changes often.
**Cost:** we write our own thin adapters.

### D5. Docling for PDF and DOCX
It recovers reading order, headings and tables, which decide chunk quality. MIT licensed. PyMuPDF is much faster, but it is AGPL or commercially licensed and gives less structure.
**Cost:** Docling is slow and brings PyTorch, so it is installed only in the worker image.

### D6. React with Vite, not Next.js
Everything is behind a login, so server rendering and SEO add nothing. A static build is simpler to host and keeps one backend. TanStack Query handles server data. Components are our own, on the browser's native elements; see [Settled in Phase 6](#settled-in-phase-6).

### D7. JWT access tokens with rotating refresh tokens
As you asked. Because we check the database on each request, plain server-side sessions would be equally secure and simpler. JWT stays useful if other clients or services need to verify callers.

### D8. Local models run on the Mac, not in Docker
Docker on macOS has no GPU access. On a 16 GB M3, the LLM, Docling and reranker also compete for memory, so ingestion runs one job at a time in development and the local LLM should stay small.

### D9. Marker-based citations first
See [03-rag-pipeline.md](03-rag-pipeline.md#grounding-and-citations). One code path for all providers, with native citations compared later.

## 3. Component summary

| Area | Choice |
|---|---|
| Backend | Python 3.13, FastAPI, Pydantic v2, SQLAlchemy 2 async with asyncpg, Alembic, `uv` |
| Frontend | React, TypeScript strict, Vite, Tailwind, TanStack Query, React Router |
| Data | PostgreSQL 18, pgvector, Redis, SeaweedFS or S3 |
| Jobs | Celery 5 with beat |
| Models | Anthropic SDK; OpenAI-compatible adapter; Ollama locally |
| Quality | Ruff, mypy strict, import-linter, Oxlint, pytest, Testcontainers, Vitest, Playwright, k6 |
| Operations | Docker Compose, GitHub Actions, structlog, OpenTelemetry, Prometheus, Grafana |

Your machine has Python 3.14. The project uses 3.13, installed by `uv`, because machine-learning packages tend to lag behind new Python releases.

### Settled in Phase 2

- **pgvector 0.8.7, not 1.0.0.** Version 1.0.0 is brand new, and we need nothing from it. We can upgrade once managed providers support it.
- **One uvicorn process per container.** More capacity comes from more containers, which keeps metrics and shutdown simple.
- **boto3 in threads for storage.** The official SDK is blocking, but storage calls are few and it is the best maintained option.

### Settled in Phase 3

- **One attempt limiter instead of counters and lockout on the user row.** Lockout applies only to accounts that exist, so it reveals them. The limiter treats every email alike, and falls back to per-process counting if Redis is down.
- **zxcvbn instead of a common-password list.** Few listed passwords are 12 characters long, so a list would pass `password1234`. zxcvbn also catches patterns, repetition and personal details.
- **SQLAlchemy models without relationships.** Implicit loading would hide queries that matter for access control. Migrations stay hand-written, and a test compares them with the models.
- **The permission check and the work share one transaction,** committed before the response is sent, so a client is never told that something succeeded when it did not.

### Settled in Phase 4

- **Queue messages carry nothing.** The plan was to send job IDs. A bare wake-up is simpler: one path takes new work, retries and work left by a dead worker.
- **Text parsers are our own small functions** over `markdown-it-py`, which records the lines each block came from. `charset-normalizer` recognizes older encodings.
- **The parser is a container, not a process inside the worker.** Containers may not create their own isolated networks without extra privileges, and granting those would weaken the worker. It also keeps PyTorch out of the worker image.
- **Docling without its OCR, office and web extras,** and with PyTorch's CPU build. Its two models are pinned by revision and built into the image, because the parser cannot download anything.
- **PDFs download like every other file.** The plan was to display them directly. The web app fetches files with a token anyway, so it can show them without a weaker rule here.
- **An upload is compared with the latest version, not the active one,** so sending the same file twice while the first is processing is also refused.

### Settled in Phase 5

- **The two searches, their combination and the reranker were each measured.** See [03](03-rag-pipeline.md#results).
- **Exact search up to 100,000 readable passages,** twice the planned limit. Measured on 150,000 synthetic passages it takes about 100 ms. Above that, the approximate index is asked for 200 passages, which are sorted again. With 40 it missed 7 to 16% of the right ones when access limited the results; with 200, 1 to 3%.
- **The answer is written by a task of its own,** not by the request. A disconnect cancels the request at any point, and only a separate task can then still save what was written.
- **Neighbouring passages are not merged,** as first planned. Each stays a source of its own, so a citation points to one place.
- **No library for retrieval pipelines** such as LangChain. The whole path is a few hundred lines, and every step carries an access rule that must be easy to see.
- **The reranker is a small HTTP service in this repository,** in the format several hosted services use, so either can be chosen by configuration.

### Settled in Phase 6

- **Native dialogs, menus and fields instead of shadcn/ui on Radix,** as first planned. Radix adds inline styles, which our security policy blocks, and allowing them would weaken it for the whole app. Browsers now provide accessible dialogs themselves.
- **PDFs open in the browser's own viewer,** not in pdf.js. It is faster, needs no extra megabyte of code and runs apart from our page. **Cost:** it can go to the cited page but not highlight the passage, so the quote stays next to the answer. Browsers without a viewer, such as many on phones, offer a download.
- **Word files show the quote and a download.** Showing them faithfully needs a conversion service.
- **Yellow means evidence and nothing else.** A numbered marker in an answer and the passage behind it are visibly the same thing. The typeface, Atkinson Hyperlegible Next, was made for people with low vision, and is served by us.
- **A running answer belongs to the app, not to the chat page,** so looking something up meanwhile does not stop it. Closing the tab does.
- **Members and admins see different apps at one address.** Members get a chat with their history, their profile and a choice of documents; admins get the management pages. It is one build with two layouts, chosen by role, because a second site would mean a second sign-in and two versions of the chat. The layout is for clarity only: the API still checks every request.
- **A chosen document stays chosen when it is deleted or closed.** The search then finds less, and the chat says why. Searching everything instead would answer from documents the person had deliberately left out.
- **Types come from the API's own description.** `frontend/openapi.json` is committed, and tests fail if it or the types made from it are out of date.
- **Browser tests run against the real stack,** through its proxy, so headers, cookies and streaming take part. Only the models are stand-ins. They check accessibility on every main page, in light and dark, and at 320 pixels wide.

## 4. Architecture review

**Scalability.** The API and workers hold no state and scale by adding processes. PostgreSQL is the ceiling. In order, the remedies are more memory, a read replica for search, partitioning by organization, then a dedicated vector store.

**Security.** The strongest property is one access rule plus independent database isolation. The weakest point is parsing untrusted files, hence the isolated container.

**Maintainability.** One codebase, one database, few abstractions. The main burden is the number of supporting services, so monitoring is an optional Compose profile.

**Cost.** Infrastructure is modest. Answering dominates and varies 40x by model. Controls: decline without calling the model, cap context, use a small model for rewriting, enforce daily budgets.

**Is it over-built?** Partly, on purpose. For a single small team, the multi-tenant isolation could be dropped. It is kept because you asked for that path, and adding `tenant_id` later means rewriting every table and query.
