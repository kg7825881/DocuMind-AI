# 09. Development Guide

## 1. Run it

You need Docker (Engine 28 or newer) and an embedding model (below), and for working on the code also [uv](https://docs.astral.sh/uv/) and Node.js 24 or newer.

```bash
make up
```

This creates `.env` with random passwords, or adds any variable that an update needs, then builds the images, runs migrations and waits until every service is healthy. Then open <http://localhost:8080>.

The first build downloads PyTorch and two models for reading PDFs, so it can take many minutes. Later builds reuse them.

### Embedding model

Processing documents needs a model that turns text into vectors. It runs outside Docker, because containers on a Mac cannot use the GPU. With [Ollama](https://ollama.com) running:

```bash
ollama pull qwen3-embedding:0.6b
```

Any OpenAI-compatible service that returns 1024 dimensions works: set `DOCUMIND_EMBEDDING_BASE_URL` and `DOCUMIND_EMBEDDING_MODEL` in `.env`. Without one, uploads are accepted, retried for about 45 minutes, and then marked failed; an admin can retry them later. Documents processed with one model cannot be searched with another.

The larger `qwen3-embedding:8b` also works, but processed only about 65 tokens per second on a 16 GB M3. A job may take 30 minutes, so that model cannot finish documents beyond roughly 100,000 tokens (about 200 pages).

### Commands

| Command | Does |
|---|---|
| `make up` / `make down` | Start or stop everything. Data is kept |
| `make check` | Confirm the database, cache, storage, embedding model and worker all work, including a real queued task |
| `make organization`, `make reset-link` | Create an organization, or a password reset link. See below |
| `make logs` | Follow the application logs |
| `make lint` | Formatting, types and module boundaries |
| `make test` | All tests. Database tests start their own temporary PostgreSQL |
| `make security` | Known vulnerabilities and licences |
| `./scripts/test-outages.sh` | Stop Redis and PostgreSQL in turn and check the behaviour |
| `./scripts/test-documents.py` | Upload, replace and delete a document, killing the worker halfway. Use a disposable stack |
| `./scripts/test-sign-in.sh` | Walk through signing in. Leaves a test organization behind, so use a disposable stack |

API documentation is at <http://localhost:8000/api/docs> locally and switched off in staging and production.

**Changing a password in `.env` after the first start** does not change it inside PostgreSQL, because roles are created only once. Change it with `ALTER ROLE` as well.

### First sign-in

There is no public sign-up, so the first organization comes from a command:

```bash
make organization NAME="Acme" ADMIN=you@example.com
```

It prints a one-time token. Until the screens exist, use the [API page](http://localhost:8000/api/docs):

1. `POST /auth/invites/accept` with the token, a password and your name.
2. `POST /auth/login` with your email and password. Copy `access_token` from the answer.
3. Press **Authorize**, paste it, and try any endpoint. It lasts 10 minutes; `POST /auth/refresh` gives another.

To add a document, create a collection with `POST /collections`, then send a `.pdf`, `.docx`, `.csv`, `.txt` or `.md` file to `POST /documents`. `GET /documents/{id}` shows its progress, and `GET /documents/{id}/versions/1/preview` shows the passages found.

If the only admin forgets their password, `make reset-link EMAIL=you@example.com` prints a reset token for step 1.

Use `localhost`, not `127.0.0.1`: the refresh cookie accepts only known addresses. It is also marked Secure, which Safari may refuse over plain HTTP, so use another browser locally.

### Faster frontend work

With the stack running:

```bash
cd frontend && npm ci && npm run dev
```

Vite serves <http://localhost:5173> with instant reload and forwards API calls to the running stack.

## 2. What runs

| Service | Role | Reachable from your computer |
|---|---|---|
| `web` | Caddy: serves the React app, forwards `/api` and `/health` | 8080 |
| `api` | FastAPI | 8000 |
| `worker` | Celery, one job at a time | No |
| `parser` | Opens uploaded files. No passwords, and no network except to the worker | No |
| `scheduler` | Celery beat: finds due jobs every minute, cleans up every night. Run exactly one | No |
| `postgres` | Data and vectors | 5432 |
| `redis` | Queue (database 0) and cache (database 1) | No |
| `storage` | SeaweedFS, S3-compatible | No |
| `migrate`, `init-storage` | Run once at startup, then exit | No |

Ports are bound to `127.0.0.1`, so other devices on your network cannot reach them.

## 3. How things work

### Settings
Every setting is an environment variable starting with `DOCUMIND_`, defined in `core/settings.py`. Missing required settings stop the process at startup. The database owner's address is a separate setting that only the migration container receives.

### Database roles
`infra/postgres/bootstrap.sh` does the few things that need a superuser: roles, ownership and extensions. Everything else is a migration, run as `documind_owner`. The API and worker use their own limited roles.

Code normally opens the database in one of two ways:

- `database.tenant_session(tenant_id)` sees one organization's rows.
- `database.session_without_tenant()` sees no protected rows.

A third, `database.login_session(email)`, sees one account and is used only to sign in.

A test inspects every table and **fails if a migration adds one without row-level security**.

### Adding an endpoint
Declare `caller: Member` or `caller: Admin` as a parameter. It verifies the person and provides `caller.db`, a transaction limited to their organization. Then add a line to `RULES` in `tests/integration/test_permissions.py` saying what each role should get. **The tests fail until you do.**

Anything that lists or opens documents starts from `readable_documents(caller.reader)` in `modules/access.py`. Anything that changes who can read what calls `bump_knowledge_epoch` in the same transaction.

### Adding a background job
Add a type to `jobs`, call `jobs.add` in the same transaction as the change that needs it, and handle it in `ingestion/runner.py`. A job can run twice or stop anywhere, so:

- write only inside `jobs.holding(...)`, which refuses a worker that lost the job;
- keep slow work, such as calling a model, outside transactions;
- lock in the order organization, document, job, version.

To see it work, `tests/integration/test_documents.py` stops a worker at each step.

### Adding a file format
Write a function in `parser/` that returns `Block`s with their location, call it in `parser/read_file.py`, and add the extension and, for binary files, the signature in `modules/documents.py`. Raise `DocumentError` with a message the admin can act on. Never open an uploaded file outside `parser/`.

### Adding a migration

```bash
cd backend && uv run alembic revision -m "add versions" --rev-id 0006
```

Write the SQL by hand, including the policy and grants. Each migration must work while the previous application version is still running: add first, switch code, remove in a later release.

### Logging
Logs are JSON. Only fields listed in `ALLOWED_FIELDS` are written. Others are dropped and their names appear in `dropped_fields`. Exception messages are included locally and omitted in staging and production, because they can quote user data. Library logs are limited to warnings, because libraries such as `httpx` log full URLs.

### Health
`/health/live` says the process runs. `/health/ready` also needs PostgreSQL. Redis and storage do not affect readiness, by design.

## 4. Continuous integration

| Job | Checks |
|---|---|
| `backend` | Format, lint, types, module boundaries, tests against real PostgreSQL and storage |
| `frontend` | Lint, tests, types, production build |
| `stack` | Builds and starts everything, then runs `make check`, the outage, sign-in and document tests. A small stand-in replaces the embedding model |
| `supply-chain` | Vulnerabilities, licences, and secrets anywhere in Git history |

GitHub Actions are pinned to exact commits, so a changed tag cannot alter the build.
