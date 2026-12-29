# DocuMind AI

A multi-document assistant that answers questions from an organization's own files, respects who may read what, and cites its sources.

**Status: Phases 1 to 4 are approved. Phase 5 (questions and answers) is built and awaiting approval: people can ask questions about the documents they may read, follow up, and check every source. Everything works through the API; screens arrive in Phase 6.**

## Quick start

With Docker and [Ollama](https://ollama.com) running, get the models (about 6 GB) and start everything:

```bash
make models
```

```bash
make up
```

In a second terminal, start the model that sorts search results (2.3 GB):

```bash
make reranker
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
