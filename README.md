# DocuMind AI

A multi-document assistant that answers questions from an organization's own files, respects who may read what, and cites its sources.

**Status: Phases 1 to 3 are approved. Phase 4 (documents) is built and awaiting approval: PDF, Word, CSV, text and Markdown files can be uploaded, replaced, restored and deleted, and are prepared for search. Everything works through the API; screens arrive in Phase 6, and asking questions in Phase 5.**

## Quick start

With Docker running, and [Ollama](https://ollama.com) with the `qwen3-embedding:0.6b` model for processing documents:

```bash
make up
```

Then open <http://localhost:8080>. To create the first organization and sign in, follow [First sign-in](docs/09-development.md#first-sign-in). See the [development guide](docs/09-development.md) for everything else.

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
| [09 Development](docs/09-development.md) | Running, testing and extending the project |

Start with 02, then 07.
