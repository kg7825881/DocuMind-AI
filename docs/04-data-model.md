# 04. Data Model

PostgreSQL 18 with `pgvector` and `citext`.

## 1. Conventions

- Primary keys are UUIDv7 (`uuidv7()`, built into PostgreSQL 18): not guessable by counting, and ordered by time so indexes stay compact.
- Every organization-owned table has `tenant_id`. Foreign keys between such tables are **composite** (`tenant_id`, `id`), so the database itself refuses a cross-tenant reference.
- Row-level security is enabled on every organization-owned table (section 5).
- Timestamps are `timestamptz`. Statuses are `text` with a `CHECK`, which is easier to migrate than enum types.

## 2. Entity relationships

### Identity, access and catalog

```mermaid
erDiagram
    tenants ||--o{ memberships : has
    users ||--o{ memberships : holds
    users ||--o{ sessions : opens
    sessions ||--o{ refresh_tokens : rotates
    tenants ||--o{ invites : issues
    tenants ||--o{ collections : owns
    collections ||--o{ documents : contains
    collections ||--o{ collection_grants : "readable through"
    users ||--o{ collection_grants : receives
    documents ||--o{ document_grants : "readable through"
    users ||--o{ document_grants : receives
    documents ||--|{ document_versions : has
    documents |o--o| document_versions : "active version"
    document_versions ||--o{ jobs : "processed by"
    document_versions ||--o{ chunks : "split into"
    chunks ||--o{ chunk_embeddings : "embedded as"
    embedding_profiles ||--o{ chunk_embeddings : produces
```

### Conversations and evaluation

```mermaid
erDiagram
    users ||--o{ conversations : owns
    conversations ||--o{ messages : contains
    messages ||--o{ message_evidence : "was given"
    messages ||--o{ message_citations : cites
    messages ||--o| message_feedback : rated
    messages ||--o| answer_runs : "produced by"
    documents ||--o{ message_evidence : supplies
    documents ||--o{ message_citations : "cited in"
    rag_configs ||--o{ answer_runs : configures
    eval_datasets ||--o{ eval_cases : contains
    eval_cases ||--o{ eval_case_sources : "expects quote"
    eval_datasets ||--o{ eval_runs : "run as"
    rag_configs ||--o{ eval_runs : configures
    eval_runs ||--o{ eval_results : yields
    eval_cases ||--o{ eval_results : "measured in"
```

## 3. Tables

Key columns only; `id`, `tenant_id` and `created_at` are implied where relevant.

### Identity

| Table | Columns | Notes |
|---|---|---|
| `tenants` | name, slug, **knowledge_epoch** bigint, settings jsonb | Epoch drives cache invalidation |
| `users` | email citext unique, password_hash, display_name | A global person, not tenant-owned. Visible only to fellow members, themselves, and a login naming their email |
| `memberships` | user_id, role `admin`/`user`, is_active | Primary key (tenant_id, user_id). **Also unique on user_id**, see below |
| `sessions` | user_id, expires_at, revoked_at, user_agent | One per login. Each refresh extends it by 14 days, up to 90 in total |
| `refresh_tokens` | session_id, token_hash, used_at | Only the SHA-256 hash is stored. Expires with its session |
| `invites` | email, role, user_id, token_hash, purpose `join`/`reset`, created_by, expires_at, used_at | Single use. 7 days to join, 24 hours to reset |

**Why a person can belong to only one organization in v1:** an admin can reset a member's password. If accounts were shared, one organization's admin could use that to enter another organization. The database enforces the limit. Lifting it means redesigning resets first.

Refresh tokens and links start with the organization's ID, so they can be looked up under row-level security. The ID is only a hint; the random part is what proves anything.

### Catalog

| Table | Columns | Notes |
|---|---|---|
| `collections` | name, description, visibility `organization`/`restricted` | Unique name per tenant |
| `documents` | collection_id, title, access_mode `inherit`/`restricted`, **active_version_id** nullable, deleted_at, purge_after | `active_version_id` must belong to the same document (composite, deferrable foreign key) |
| `document_versions` | document_id, version_no, status, stage, filename, media_type, size_bytes, sha256, storage_key, chunk_count, error_code, error_detail, idempotency_key, uploaded_by, activated_at | Unique (document_id, version_no). At most one `active` per document, enforced by an index |
| `collection_grants` | collection_id, user_id, granted_by | Primary key (collection_id, user_id) |
| `document_grants` | document_id, user_id, granted_by | Primary key (document_id, user_id) |
| `jobs` | type `ingest`/`purge`/`erase`, target_id, status, attempt, lease_expires_at, run_after, last_error | Unique open job per (type, target_id) |

### Search

| Table | Columns | Notes |
|---|---|---|
| `chunks` | document_id, version_id, ordinal, content, context_header, heading_path text[], line_start, line_end, page_start, page_end, row_start, row_end, token_count, **tsv** generated | Unique (version_id, ordinal). Only the pair that suits the format is filled; Word files have none |
| `embedding_profiles` | model, dimensions | Prevents comparing vectors from different models. Not organization data |
| `chunk_embeddings` | chunk_id, profile_id, version_id, embedding `halfvec(1024)` | Primary key (chunk_id, profile_id) |

**Why embeddings are a separate table:** changing the embedding model means writing new vectors alongside the old ones and then switching the configured model, with no downtime. It also allows two models to be compared.

**Why `halfvec(1024)`:** half precision uses half the space, and 1M vectors take about 2 GB before the index. Many current models can output 1024 dimensions. A different size requires a migration, which is an accepted limitation.

### Conversations

| Table | Columns | Notes |
|---|---|---|
| `conversations` | user_id, title, collection_ids uuid[], document_ids uuid[], last_message_at | Owner-only, also in the database |
| `messages` | conversation_id, role, question_id, content, status `streaming`/`complete`/`cancelled`/`failed`, grounding, error_code, client_message_id, erased_at | IDs are ordered by time. Unique (conversation_id, client_message_id) |
| `message_evidence` | message_id, document_id, version_id, rank, score, was_cited | **Everything the model was shown**, cited or not |
| `message_citations` | message_id, marker, document_id, version_id, quote, heading_path, lines, pages or rows | Stores its own quote, because old chunks are purged |
| `message_feedback` | message_id, rating, comment | |
| `answer_runs` | user_id, message_id, config_id, outcome, stage_ms jsonb, input_tokens, output_tokens, model, degraded, invalid_citations, error_code | Source for the dashboard and the daily token budgets. Outlives its conversation |

`answer_runs` holds no text, so admins may see totals from it. The rewritten question is not stored at all.

Admins also see how often each document was cited, and the comments on ratings. Row-level security hides both from everyone but the owner of the conversation, so two database functions, `count_citing_answers` and `read_feedback`, return just that: counts per document, and the rating, comment and time, without the person, question or answer. They check for themselves that the current user is an active admin of the current organization, so a mistake in the API cannot open them to others.

### Evaluation and audit

| Table | Columns | Notes |
|---|---|---|
| `rag_configs` | settings jsonb, content_hash unique | Settings and model names. Immutable; a change creates a new row |
| `eval_datasets` | name, version, content_hash | Imported from files in the repository |
| `eval_cases` | dataset_id, type, split, turns jsonb, expected_answer, answerable | |
| `eval_case_sources` | case_id, document_key, quote | Quotes, not chunk IDs |
| `eval_runs` | dataset_id, config_id, git_commit, judge_model, status, summary jsonb | |
| `eval_results` | run_id, case_id, answer, metrics jsonb, latency_ms, tokens_in, tokens_out | Unique (run_id, case_id) |
| `audit_events` | actor_id, action, target_type, target_id, details jsonb, ip | Application roles can insert and read, not update or delete |

## 4. Reading rule and indexes

### Who can read a document

A document is readable when it is **not deleted**, belongs to the caller's organization, and any of these holds:

1. The caller is an admin.
2. The caller has a grant on the document.
3. The document inherits access **and** its collection is organization-wide or granted to the caller.

There are no "deny" rules: with grants only, the answer never depends on evaluation order. To hide one document in an open collection, set it to `restricted`.

### Shape of the search query

Shown because correctness depends on it. The access rule and version pointer are part of the search itself.

```sql
WITH readable AS (
    SELECT d.id, d.active_version_id
    FROM documents d
    JOIN collections c ON c.id = d.collection_id
    WHERE d.deleted_at IS NULL
      AND d.active_version_id IS NOT NULL
      AND ( :is_admin
         OR EXISTS (SELECT 1 FROM document_grants g
                    WHERE g.document_id = d.id AND g.user_id = :user_id)
         OR (d.access_mode = 'inherit'
             AND (c.visibility = 'organization'
                  OR EXISTS (SELECT 1 FROM collection_grants g
                             WHERE g.collection_id = c.id AND g.user_id = :user_id))) )
)
SELECT e.chunk_id, e.embedding <=> :query AS distance
FROM chunk_embeddings e
JOIN readable r ON r.active_version_id = e.version_id
WHERE e.profile_id = :profile_id
ORDER BY distance
LIMIT 40;
```

Row-level security adds the `tenant_id` condition.

### Main indexes

| Index | Purpose |
|---|---|
| HNSW on `chunk_embeddings (embedding halfvec_cosine_ops)` | Approximate search, for readers of more than 100,000 passages |
| B-tree on `chunk_embeddings (version_id, profile_id)` | Exact search and purging |
| GIN on `chunks (tsv)` | Keyword search |
| B-tree on `documents (tenant_id, collection_id) WHERE deleted_at IS NULL` | Lists and access |
| B-tree on both grant tables `(user_id, …)` | Access |
| B-tree on `jobs (run_after)` for open jobs | Finding due work |
| B-tree on `message_evidence (document_id)` and `message_citations (document_id)` | Redaction and purging |

`tsv` combines a stemmed English vector with an unstemmed one. Other languages work through semantic search, but keyword stemming is English-only in v1.

**Keyword search runs in a database function that bypasses row-level security.** PostgreSQL will not use a text index below a security policy, because the search operator is not marked as safe, and reading every passage instead took 675 ms on 150,000 of them. The function accepts only version IDs, which the access rule has already selected, and limits itself to the current organization. A test calls it as an attacker would.

It counts how rare each word is, which PostgreSQL's own ranking does not. Words found in 10,000 passages or more are ignored: they say little and cost seconds.

**Vectors are stored uncompressed in the table** (`STORAGE PLAIN`). By default PostgreSQL moves values of this size elsewhere, which made exact search about four times slower.

## 5. Database roles

| Role | Rights |
|---|---|
| `documind_owner` | Owns tables, runs migrations. Never used by running services |
| `documind_api` | Read and write, subject to row-level security |
| `documind_worker` | Only the tables its jobs need, plus reading `jobs` across organizations to find work. No access to accounts. It can delete sessions, links, audit events and finished jobs only once they are past their time, which the database enforces |

Each transaction sets the organization with `SET LOCAL`, which resets at commit, so a pooled connection cannot carry one organization's identity into another's request. With no organization set, policies match **no rows**. Conversations and everything in them also require the current user to be their owner. Login has to look up memberships before the organization is known, so `memberships` also allows a verified user to see their own rows, read-only. `users` can be changed only by the person themselves.

## 6. Retention

| Data | Removed |
|---|---|
| Chunks and vectors of deleted or superseded versions | Within minutes |
| Files of superseded versions | After the last 5 versions (configurable) |
| Files of deleted documents, and answers that quoted them | After 30 days (configurable, can be 0). Until then those answers are hidden |
| Deleted conversations | At once |
| Audit events | Kept 1 year. IDs only, no content |
| Expired sessions and their tokens | The next night |
| Expired links, finished jobs | After 30 days |
