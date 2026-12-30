# 01. Product Requirements

Status: approved on 2026-12-27.

## 1. Product statement

DocuMind AI lets an organization upload its documents and lets its members ask questions that are answered **only** from documents they are allowed to read, with citations they can open and check.

Three properties define success, in priority order:

1. **Access is correct.** A user never sees content, a citation, or a filename from a document they cannot read.
2. **Answers are grounded.** Every factual claim points to evidence, and the assistant declines when evidence is missing.
3. **Quality is measured.** Every retrieval or prompt change is judged by an evaluation run, not by impression.

## 2. Roles

| Role | Can do |
|---|---|
| Admin | Manage documents, collections, users and grants in their organization. Read every document in it. See usage, health and evaluation. |
| User | Chat over readable documents, open sources, manage their own conversations. |

Admins see usage totals and submitted feedback, but **not** the text of other people's conversations. "Monitor assistant activity" is met with aggregates.

## 3. Refinements to the original brief

These fill gaps or tighten ambiguous points. Please object to any you disagree with.

| Topic | Decision | Why |
|---|---|---|
| Collections | A document belongs to exactly one collection | With many-to-many, one document inherits conflicting permissions |
| Sign-up | No public registration. Admins create one-time invite links | An enterprise knowledge base should not have open sign-up. Links avoid needing an email service in v1 |
| Multi-file upload | The browser sends one request per file | Gives each file its own progress, failure and retry |
| Old answers | Answers citing a deleted or no longer readable document are redacted in history | Otherwise chat history becomes a way around deletion |
| CSV | Supports lookup ("what is the price of X?"), not calculation ("total sales by region") | Retrieval returns some rows, so any total would be silently wrong. Calculation needs text-to-SQL, a separate feature |
| Scanned PDFs | Rejected with a clear "no text layer" error in v1 | OCR adds a slow path and a new quality problem. The parser we chose can add it later |
| Restoring a version | Creates a new version from the old file | History stays linear and the normal ingestion path is reused |

## 4. Functional requirements

IDs are referenced by the roadmap and, later, by tests.

### Identity and access
- **FR-A1** Log in, log out, refresh a session, and log out of all sessions.
- **FR-A2** Admin invites, deactivates, and changes the role of users. The last active admin cannot be removed.
- **FR-A3** Collections are visible to the whole organization or restricted to granted users.
- **FR-A4** A document inherits its collection's access, or is restricted to its own grants.
- **FR-A5** Permission changes apply to the next request, with no wait for token expiry.

### Documents
- **FR-D1** Upload PDF, DOCX, TXT, Markdown and CSV, singly or many at once.
- **FR-D2** List, filter and search documents; see processing status and a readable failure reason.
- **FR-D3** Retry failed processing.
- **FR-D4** Replace a document. The old version keeps serving until the new one is ready.
- **FR-D5** Delete a document. It stops being retrievable when the request returns.
- **FR-D6** View version history and restore an earlier version.
- **FR-D7** Create, edit and delete collections; move documents between them.

### Chat
- **FR-C1** Ask questions across all readable documents, or limit to chosen documents or collections, also in the middle of a conversation.
- **FR-C2** Ask follow-ups that use the current conversation only.
- **FR-C3** Receive streamed answers with citations to document, version, and page or section.
- **FR-C4** Open the cited source at the cited page, where permitted.
- **FR-C5** Get an explicit "not found in your documents" answer when evidence is insufficient.
- **FR-C6** List, open, rename and delete conversations.
- **FR-C7** Stop a running answer; rate an answer.
- **FR-C8** Members get an app of their own: a chat with their history and profile, where they choose documents but cannot upload any. Admins get the management pages as well.

### Operations and evaluation
- **FR-O1** Dashboard for documents, usage, tokens, latency, failures and system health.
- **FR-O2** Audit log of administrative actions.
- **FR-E1** Versioned evaluation datasets with questions, expected answers and source passages.
- **FR-E2** Run a dataset against a named configuration and compare runs side by side.
- **FR-E3** Report Precision@K, Recall@K, MRR, faithfulness, answer relevance, context relevance, citation correctness, latency and tokens. Also report **abstention accuracy**, which the brief omitted: without it, a system that always answers looks better than one that correctly declines.

## 5. Non-functional requirements

These numbers are **design targets, not measurements**. Phases 7 and 8 test them. NFR-2 was first measured in Phase 5 and is [not met on a laptop saving power](03-rag-pipeline.md#latency).

| ID | Area | Target |
|---|---|---|
| NFR-1 | Scale | 10,000 documents, 1M chunks, 100 active users, 20 simultaneous answers |
| NFR-2 | Retrieval latency | p95 under 800 ms from question to selected evidence, excluding query rewriting |
| NFR-3 | First token | p95 under 3 s with a hosted model. No target for local models |
| NFR-4 | Ingestion | A 50-page text PDF is ready within 3 minutes on one worker |
| NFR-5 | Update safety | Zero interval in which a document has no active version, or two |
| NFR-6 | Deletion | Not retrievable once the API returns; chunks and vectors purged within 5 minutes |
| NFR-7 | Isolation | Zero cross-user or cross-tenant leaks in the authorization test suite |
| NFR-8 | Degradation | Losing Redis, the reranker or the embedder degrades service without corrupting data |
| NFR-9 | Accessibility | WCAG 2.1 AA for main flows |
| NFR-10 | Privacy | No passwords, tokens, questions, answers or document text in logs |
| NFR-11 | Portability | Runs on a 16 GB laptop with local models, or in the cloud with hosted ones, by configuration |

### Limits
50 MB per file, 500 pages per PDF, 2 million characters per text or CSV file, 4,000 characters per question. The page limit was 1,000 until reading speed was measured in Phase 4: a job must finish within 30 minutes.

## 6. Out of scope for v1

OCR, images inside documents, calculation over tables, SSO, user groups, connectors such as Drive or SharePoint, email delivery, multi-organization switching in the UI, billing, and agentic multi-step research. The data model leaves room for SSO, groups and multiple organizations.
