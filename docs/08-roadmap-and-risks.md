# 08. Roadmap and Risks

## 1. Milestones

Each phase ends with a working demonstration, passing tests, updated docs and your approval.

| Phase | Delivers | Done when |
|---|---|---|
| **1. Architecture** | These documents | You approve them |
| **2. Foundation** | Repository, Compose stack, settings, first migration, database roles, health checks, logging, **CI** | One command starts everything; CI is green; stopping PostgreSQL fails readiness, stopping Redis does not |
| **3. Identity and access** | Login, sessions, invites, roles, collections, grants, the access rule, row-level security | Permission matrix passes for every role and endpoint; a query with no organization set returns nothing; a revoked user is blocked on the next request |
| **4. Documents** | Upload, five parsers, chunking, embedding, activation, versions, deletion, purge, sweeps | Killing a worker at any stage recovers without duplicates; a failed update leaves the old version serving; a deleted document disappears at once |
| **5. RAG engine** | Hybrid search, reranking, answers, citations, follow-ups, streaming, **about 40 evaluation cases with retrieval metrics** | Hybrid and reranking are each kept only if the metrics support them; unanswerable questions are declined; no unreadable passage ever reaches a prompt |
| **6. Frontend** | Admin and user interfaces | Main flows pass end-to-end tests and an accessibility check |
| **7. Evaluation** | Full dataset, judged metrics, calibration, comparison page, tuning | A report justifies the default configuration, including quality per dollar |
| **8. Hardening** | Adversarial documents, load tests, failure tests, security review | Targets in 01 are met or the gap is documented |
| **9. Deployment** | Production images, hosting, backups, dashboards, alerts, runbook | A release deploys from CI, and a backup has actually been restored |

Phase 4 is the largest and will be split: first TXT and Markdown end to end including updates and deletion, then PDF, DOCX and CSV. That proves the lifecycle before parsing adds complexity.

## 2. Risks

| # | Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|---|
| R1 | A permission bug leaks content | Low | Critical | One shared rule, row-level security, randomized tests comparing search results with a simple reference implementation |
| R2 | Local reranking is too slow | **Confirmed on a laptop saving power** | Medium | 15 candidates instead of 30. On a server, a GPU or a hosted service |
| R3 | 16 GB is not enough to run everything locally | **High** | Medium | Native model serving, one ingestion job at a time, optional monitoring, hosted models by configuration |
| R4 | PDF extraction quality varies | High | High | Varied test files from day one, admin preview of extracted text, clear failure for scans |
| R5 | Evaluation results are noise | Medium | High | Confidence intervals, held-out set, calibrated judge |
| R6 | Filtered vector search misses results | Medium | High | Exact search for small sets, iterative scan for large ones, recall measured against exact |
| R7 | Prompt injection misleads an answer | Medium | Medium | No tools, no remote content, citations, adversarial tests |
| R8 | Hosted model cost runs away | Medium | Medium | Daily budgets, context caps, cost estimate before evaluation runs |
| R9 | Changing embedding model | Medium | Medium | Profiles allow both sets of vectors to coexist |
| R10 | Scope is too large to finish | **High** | High | Every phase is usable alone. After Phase 6 there is a complete product to show |
| R11 | A dependency is abandoned, as MinIO was | Medium | Low | Standard interfaces: S3, SQL, OpenAI-compatible API |

## 3. Decisions accepted with Phase 1

Approved on 2026-12-27.

| # | Question | Decision |
|---|---|---|
| 1 | Hosted or local models for answering? | Build both. Develop with local, measure with hosted. Hosted runs need an API key and cost money |
| 2 | Which hosted answering model? | Claude Opus 5.6, reviewed against cheaper models in Phase 7 |
| 3 | Redact old answers when their source is deleted? | Yes |
| 4 | Leave OCR out of v1? | Yes |
| 5 | Where will it be hosted? | Decide in Phase 9 |

## 4. Release gates

DocuMind is built as a product an organization could adopt. Finishing the nine phases is not the same as being ready for that, so each audience has its own gate.

| Gate | Audience | Required |
|---|---|---|
| **Demo** | Us, with public sample documents | Phases 2 to 6 complete |
| **Pilot** | One friendly organization, non-sensitive documents | Phases 7 to 9 complete, virus scanning on, a tested backup restore, alerts that reach a person, a signed-off list of which model providers may receive its documents |
| **Production** | An organization relying on it with internal documents | Single sign-on or multi-factor login, an independent security review, data export and verified erasure, an upgrade and rollback procedure, agreed availability and support terms, privacy and contract review by a qualified person |

Three items on the production gate are outside the nine phases: single sign-on, data export, and the independent review. They are planned after the pilot, when real requirements are known.

Two rules apply from Phase 2 so these gates stay reachable:

- CI checks dependency licences and known vulnerabilities.
- Every database migration must work while the previous application version is still running.

## 5. Progress

| Phase | Status |
|---|---|
| 1. Architecture | Approved 2026-12-27 |
| 2. Foundation | Approved 2026-12-28 |
| 3. Identity and access | Approved 2026-12-28 |
| 4. Documents, part 1: TXT and Markdown | Approved 2026-12-28 |
| 4. Documents, part 2: PDF, DOCX, CSV | Approved 2026-12-29 |
| 5. RAG engine | Approved 2026-12-30 |
| 6. Frontend | Built 2026-12-30, awaiting approval |

**Measured in Phase 4:** a dense 50-page PDF (the first 50 pages of the Bash manual) was ready in 77 seconds on one worker on a 16 GB M3, against a target of 180 (NFR-4). Reading took 46 seconds in Docker without a GPU, and embedding 353 passages took 30. Reading 158 pages took 223 seconds, so time per page grows somewhat with length. The parser used at most 950 MB of memory.

To revisit: CI ignores one Pillow advisory (CVE-2026-137940) that has no fix yet and concerns a function nothing here uses. Remove the exception from the `Makefile` once a fixed version is out.

**Measured in Phase 5:** see [the results](03-rag-pipeline.md#results) and [latency](03-rag-pipeline.md#latency). Retrieval missed its target of 800 ms because of reranking, on a laptop in Low Power Mode.

**Accessibility in Phase 6:** automated checks find no WCAG 2.1 A or AA problem on the main pages. They cannot judge everything, so someone should still use the main flows with a screen reader before the pilot.

Carried forward: the hosted model has not been tried with a real key; retrieval latency needs measuring on the hardware of a real deployment (Phase 8).
