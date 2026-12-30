# 02. System Architecture

## 1. Shape of the system

A **modular monolith** in one Python codebase, run as separate processes, plus a static React app.

```mermaid
flowchart LR
    B["Browser<br/>React SPA"] -->|HTTPS, SSE| P["Reverse proxy<br/>TLS, static files"]
    P --> A["API<br/>FastAPI"]
    A --> PG[("PostgreSQL + pgvector<br/>source of truth")]
    A --> R[("Redis<br/>broker, cache, rate limits")]
    A --> S[("S3-compatible storage<br/>original files")]
    R --> W["Workers<br/>Celery"]
    W --> PA["Parser<br/>no network, no passwords"]
    BT["Scheduler<br/>Celery beat"] --> R
    W --> PG
    W --> S
    A --> M["Model endpoints<br/>LLM, embedder, reranker"]
    W --> M
```

| Process | Responsibility | Scales with |
|---|---|---|
| API | Auth, CRUD, retrieval, answer streaming | Concurrent users |
| Worker | Chunking, embedding, purging, evaluation runs | Upload volume |
| Parser | Opens uploaded files, one at a time, each in a new process | Upload volume |
| Scheduler | Periodic sweeps. Exactly one instance | Does not scale |
| Reranker service | Runs the local cross-encoder. Not needed with a hosted reranker | Query volume |

**Why not microservices?** Document activation, permission checks and retrieval must agree inside a single database transaction. Splitting them across services would replace that guarantee with distributed coordination, at a scale that does not need it. Module boundaries keep a later split possible.

**PostgreSQL is the only source of truth.** Redis can be wiped at any time without losing data or leaking access. Storage holds bytes, and the database decides whether they are reachable.

## 2. Backend modules

```mermaid
flowchart TB
    subgraph Entry["Entry points"]
        API["HTTP routes"]
        WK["Celery tasks"]
        CLI["Admin CLI"]
    end
    subgraph Modules["Business modules"]
        ID["identity<br/>login, sessions, users"]
        AC["access<br/>readable-documents rule"]
        CA["catalog<br/>documents, versions, collections"]
        IN["ingestion<br/>parse, chunk, embed, activate"]
        RE["retrieval<br/>search, fuse, rerank"]
        CO["conversations<br/>answers, citations, history"]
        EV["evaluation<br/>datasets, runs, metrics"]
        AD["insights<br/>usage, health, audit"]
    end
    subgraph Providers["Provider adapters"]
        LLM["LLM"]
        EMB["Embedder"]
        RR["Reranker"]
        BL["Blob storage"]
    end
    API --> Modules
    WK --> Modules
    CLI --> Modules
    CA --> AC
    RE --> AC
    CO --> RE
    CO --> AC
    EV --> RE
    EV --> CO
    IN --> CA
    Modules --> Providers
```

Rules, enforced in CI by an import linter:

1. Routes and tasks validate input, call services, and shape the output. No business logic, and modules never import web framework code.
2. Modules call each other's services and do not query each other's tables. The exception is `access`, whose rule has to read collections and documents. All tables are declared in one file, `db/models.py`, because foreign keys cross modules.
3. Vendor SDKs are imported only inside `providers/`.
4. An interface exists only where there are at least two real implementations: LLM, embedder, reranker and document parser. Everything else is a plain class.
5. **Exactly one function defines which documents a person can read.** It lives in `access` and is used by listing, download, retrieval, citations and history.

## 3. Ingestion

### Version states

```mermaid
stateDiagram-v2
    [*] --> queued: upload accepted
    queued --> processing: worker claims job
    processing --> active: activation commits
    processing --> queued: transient error, retry with backoff
    processing --> failed: permanent error or retries exhausted
    failed --> queued: admin retries
    processing --> superseded: newer version already active
    active --> superseded: newer version activates
    superseded --> [*]
```

Progress inside `processing` (extracting, chunking, embedding) is a separate field shown in the UI. It never affects correctness.

### Upload to active

```mermaid
sequenceDiagram
    actor Admin
    participant API
    participant S3 as Storage
    participant DB as PostgreSQL
    participant Q as Redis queue
    participant W as Worker
    Admin->>API: Upload file
    API->>API: Check size, type, signature
    API->>S3: Stream bytes and compute SHA-256
    API->>DB: Commit version and job as queued
    API->>Q: Wake a worker
    API-->>Admin: 202 Accepted
    Q->>W: Deliver
    W->>DB: Claim job, take lease and attempt number
    W->>S3: Read original
    W->>W: Extract, normalize, chunk, embed
    W->>DB: Write chunks and vectors, still unreachable
    W->>DB: Activate in one transaction
```

### Why this survives failures

| Failure | What happens |
|---|---|
| API dies after commit, before enqueue | The scheduler wakes a worker every minute, which takes whatever is due. The database job row is the truth; the queue message only wakes a worker and names no job |
| Worker dies mid-job | Its lease runs out after 5 minutes and another worker takes the job |
| Job delivered twice | The second worker cannot claim a leased job |
| Slow worker returns after losing its lease | Its attempt number is stale, so every later write is rejected |
| Job re-run | Chunks left by the earlier attempt are deleted first. Nobody can see chunks until activation |
| File stored but database commit fails | A daily sweep removes storage objects with no version row |

### Activation, the critical transaction

1. Lock the document row.
2. Stop if the document is deleted, the attempt number is stale, or a higher version is already active.
3. Point `active_version_id` at the new version; mark the previous one superseded.
4. Increment the organization's `knowledge_epoch`.
5. Commit, then schedule a purge of the old version's chunks.

Retrieval only sees chunks whose version equals `active_version_id`. Changing one pointer switches everything at once, so users see the complete old version or the complete new one. If processing fails, the pointer never moved.

### Deletion

1. **In the request:** set `deleted_at`, clear the pointer, increment the epoch, write the audit entry, create a purge job. Retrieval is blocked as soon as this commits.
2. **Within minutes:** the worker deletes chunks and vectors. Unfinished processing is cancelled.
3. **After the retention period (default 30 days):** the worker deletes stored files, citation quotes, and the text of answers that cited the document. Setting retention to 0 does this immediately.

Restoring within the retention period reprocesses the original file.

## 4. Caching

| Cache | Key | Why it cannot serve stale or forbidden content |
|---|---|---|
| Search result, 10 minutes | Organization, `knowledge_epoch`, user, role, collections, configuration, models, question | Any activation, deletion, move or permission change increments the epoch. Holds chunk IDs only, and the text is re-read through the access rule |

The epoch is stored in PostgreSQL and changes **inside the same transaction** as the change it describes, so there is no gap where data has changed but the cache has not. Old entries expire by TTL. A search that ran without the embedder or reranker is not cached.

Question embeddings are not cached separately, as first planned: computing one is quick, and the cache would keep a trace of what people ask.

**Generated answers are not cached.** Matching "similar" questions across people with different permissions risks leaks for modest savings.

## 5. Degraded operation

| Unavailable | Behaviour |
|---|---|
| Redis | No cache. Uploads are accepted and wait as `queued`. Rate limits fall back to per-process counters |
| Embedder | Keyword-only search; the answer is recorded as degraded. Ingestion retries |
| Reranker | Fused order is used; the answer is recorded as degraded |
| LLM | Clear error, which still lists where the passages were found |
| Storage | Chat keeps working; uploads and source viewing return 503 |
| PostgreSQL | Service is down; readiness check fails |

## 6. Observability

- **Logs:** structured JSON with request, user, organization and job IDs. Never content.
- **Metrics:** Prometheus for request rate, errors, latency per retrieval stage, queue depth, job age, provider errors and tokens.
- **Traces:** OpenTelemetry from HTTP request through each RAG stage and into workers.
- **Per-answer record:** configuration, stage timings, token counts and scores in PostgreSQL. This feeds the dashboard and explains any single bad answer.
- **Health:** `/health/live` checks the process only. `/health/ready` checks PostgreSQL. Other dependencies are reported on the admin page and do not fail readiness, because a Redis outage should not take chat offline.

## 7. Deployment shape

Local: Docker Compose for everything except models. **Docker on macOS cannot use the Apple GPU**, so Ollama and the local reranker run natively on the Mac and containers reach them over the network.

Cloud: the same images on one VM behind a TLS proxy, with managed PostgreSQL and real S3. The API holds no state, so it can move to a container platform by adding replicas. Host selection is a Phase 9 decision.

## 8. Directory structure

```text
documind/
├── README.md
├── docker-compose.yml
├── .env.example
├── .github/workflows/
├── docs/
├── backend/
│   ├── pyproject.toml
│   ├── Dockerfile              # targets: api, worker, parser
│   ├── migrations/             # Alembic
│   ├── src/documind/
│   │   ├── api/                # app factory, middleware, error mapping,
│   │   │                       # caller checks, routes/
│   │   ├── worker/             # Celery app, task entry points, schedule
│   │   ├── core/               # settings, logging, telemetry, errors
│   │   ├── db/                 # engine, session, tenant context, tables
│   │   ├── parser/             # the isolated service that opens files
│   │   ├── reranker/           # small model service, run outside Docker on a Mac
│   │   ├── providers/          # language model, embedding, reranking, storage
│   │   ├── prompts/            # versioned prompt files
│   │   └── modules/
│   │       ├── identity/       # a package once a module outgrows one file
│   │       ├── access.py
│   │       ├── catalog.py
│   │       ├── audit.py
│   │       ├── ingestion/      # chunking, pipeline, cleanup
│   │       ├── retrieval/
│   │       ├── conversations/
│   │       └── insights.py     # numbers for the admin pages
│   ├── evaluation/             # documents, questions, measurements
│   └── tests/                  # unit/ integration/
├── frontend/
│   ├── openapi.json            # the API's description, checked by a backend test
│   ├── e2e/                    # Playwright: main flows and accessibility
│   └── src/
│       ├── app/                # routes, a layout each for admins and members
│       ├── features/           # account, chat, documents, collections,
│       │                       # people, overview, activity
│       ├── ui/                 # buttons, fields, dialogs, tables
│       └── api/                # session, client, types generated from openapi.json
└── infra/                      # proxy, Prometheus, Grafana
```

Folders are created when a phase needs them, not up front.
