# DocuMind AI

A multi-document assistant that answers questions from an organization's own files, respects who may read what, and cites its sources.

**Status: Phase 1 (architecture) approved on 2026-12-27. Phase 2 (foundation) is next. There is no application code yet.**

## Documentation

| Document | Contents |
|---|---|
| [01 Requirements](docs/01-requirements.md) | Scope, functional and non-functional requirements |
| [02 Architecture](docs/02-architecture.md) | System, modules, ingestion, caching, directory structure |
| [03 RAG pipeline](docs/03-rag-pipeline.md) | Chunking, retrieval, citations, models, evaluation |
| [04 Data model](docs/04-data-model.md) | Tables, relationships, access rule, retention |
| [05 API](docs/05-api.md) | Endpoints and streaming protocol |
| [06 Security](docs/06-security.md) | Trust boundaries, threats, controls, limitations |
| [07 Decisions](docs/07-decisions.md) | Technology choices, trade-offs, architecture review |
| [08 Roadmap and risks](docs/08-roadmap-and-risks.md) | Milestones, risks, open decisions |

Start with 02, then 07.
