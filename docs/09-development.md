# 09. Development Guide

## 1. Run it

You need Docker (Engine 28 or newer), the models (below), and for working on the code also [uv](https://docs.astral.sh/uv/) and Node.js 24 or newer.

```bash
make up
```

This creates `.env` with random passwords, or adds any variable that an update needs, then builds the images, runs migrations and waits until every service is healthy. Then open <http://localhost:8080>.

The first build downloads PyTorch and two models for reading PDFs, so it can take many minutes. Later builds reuse them.

### Models

Three models run outside Docker, because containers on a Mac cannot use the GPU. With [Ollama](https://ollama.com) running, this gets the one for searching and the one for answering, about 6 GB:

```bash
make models
```

The third sorts search results. It downloads 2.3 GB the first time and runs until you press Ctrl+C:

```bash
make reranker
```

Without it, everything works but answers are less precise. `make check` tells you which models respond.

All three and Docker barely fit into 16 GB of memory. If answers are slow, check these in order:

- **Low Power Mode.** On a 16 GB M3 it reduced writing to about 5 tokens per second.
- **Ollama's prompt cache,** which may grow to 8 GB and is useless here, because every question brings other passages. To switch it off, run `launchctl setenv LLAMA_ARG_CACHE_RAM 0` and restart Ollama. This lasts until you log out.
- **Docker Desktop,** which keeps memory it no longer needs until it is restarted.

**Answering with Claude instead:** set the variables described in `.env`. Questions and the passages found for them are then sent to Anthropic, so this is a decision for whoever owns the documents. Claude Opus 5.6 requires the provider to keep requests for 30 days.

**Another embedding model:** any OpenAI-compatible service that returns 1024 dimensions works: set `DOCUMIND_EMBEDDING_BASE_URL` and `DOCUMIND_EMBEDDING_MODEL` in `.env`. Without one, uploads are accepted, retried for about 45 minutes, and then marked failed; an admin can retry them later. Documents processed with one model cannot be searched with another.

The larger `qwen3-embedding:8b` also works, but processed only about 65 tokens per second on a 16 GB M3. A job may take 30 minutes, so that model cannot finish documents beyond roughly 100,000 tokens (about 200 pages).

### Commands

| Command | Does |
|---|---|
| `make up` / `make down` | Start or stop everything. Data is kept |
| `make check` | Confirm the database, cache, storage, worker and all three models work, including a real queued task and a long prompt |
| `make organization`, `make reset-link` | Create an organization, or a password reset link. See below |
| `make models`, `make reranker` | Get the models, and run the one that sorts results |
| `make evaluate` | Measure search with real models, in a temporary database. `ARGS="--large --answers"` adds similar documents and checks answers, which takes much longer |
| `make logs` | Follow the application logs |
| `make lint` | Formatting, types and module boundaries |
| `make test` | All tests except those in a browser. Database tests start their own temporary PostgreSQL |
| `make test-browser` | The main flows and accessibility, in your installed Google Chrome. Use a disposable stack, with stand-in models (below) |
| `make api-types` | Update the frontend after changing an endpoint |
| `make security` | Known vulnerabilities and licences |
| `./scripts/test-outages.sh` | Stop Redis and PostgreSQL in turn and check the behaviour |
| `./scripts/test-documents.py` | Upload, replace and delete a document, killing the worker halfway. Use a disposable stack |
| `./scripts/test-answers.py` | Ask questions with and without access. Use a disposable stack |
| `./scripts/test-sign-in.sh` | Walk through signing in. Leaves a test organization behind, so use a disposable stack |

API documentation is at <http://localhost:8000/api/docs> locally and switched off in staging and production.

**Changing a password in `.env` after the first start** does not change it inside PostgreSQL, because roles are created only once. Change it with `ALTER ROLE` as well.

### First sign-in

There is no public sign-up, so the first organization comes from a command:

```bash
make organization NAME="Acme" ADMIN=you@example.com
```

It prints a link that works once. Open it, choose a name and password, and sign in. The app then leads you to the next steps: create a collection, upload documents, and ask something.

Invite others under **People**. DocuMind sends no email, so you pass each link on yourself. If the only admin forgets their password, this prints a link to set a new one:

```bash
make reset-link EMAIL=you@example.com
```

The links start with `DOCUMIND_WEB_URL`, which Compose sets to `http://localhost:<WEB_PORT>`.

To try the API directly, open the [API page](http://localhost:8000/api/docs), send your email and password to `POST /auth/login`, press **Authorize** and paste the `access_token`. It lasts 10 minutes.

Use `localhost`, not `127.0.0.1`: the refresh cookie accepts only known addresses. It is also marked Secure, which Safari may refuse over plain HTTP, so use another browser locally.

### Faster frontend work

With the stack running:

```bash
cd frontend && npm ci && npm run dev
```

Vite serves <http://localhost:5173> with instant reload and forwards API calls to the running stack. The security policy applies only in the real build, so check new kinds of content at port 8080 too.

### Browser tests

They expect the stand-in models, whose answers are predictable, and leave test organizations behind. So use a separate copy of the repository with its own project name, image names and ports, or let CI run them. The stand-ins start with:

```bash
python3 backend/tests/model_server.py 11434
```

To use them, set `DOCUMIND_RERANKER_BASE_URL=http://host.docker.internal:11434` in that copy's `.env`, and quit Ollama, which uses the same port.

Each run signs in dozens of times. After a few runs within 15 minutes, the limit of 100 sign-ins per address refuses more.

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

- `database.tenant_session(tenant_id, user_id)` sees one organization's rows. Conversations are visible only if the user is given, and only their own.
- `database.session_without_tenant()` sees no protected rows.

A third, `database.login_session(email)`, sees one account and is used only to sign in.

A test inspects every table and **fails if a migration adds one without row-level security**.

### Adding an endpoint
Declare `caller: Member` or `caller: Admin` as a parameter. It verifies the person and provides `caller.db`, a transaction limited to their organization. Then add a line to `RULES` in `tests/integration/test_permissions.py` saying what each role should get. **The tests fail until you do.**

Anything that lists or opens documents starts from `readable_documents(caller.reader)` in `modules/access.py`. Anything that changes who can read what calls `bump_knowledge_epoch` in the same transaction.

The frontend's types come from the API, so run `make api-types` as well. A test fails if you forget.

### Adding a page
Add a route in `app/routes.tsx`, and a link in `app/Layout.tsx` for admins or `app/MemberLayout.tsx` for members. Wrap it in `AdminOnly` if it is for admins. That only avoids a confusing page; **the API decides what anyone may see**. Fetch with `api` from `api/client.ts` inside a query, and show `Waiting` until there is data. It covers loading, failure and trying again.

- Use the parts in `ui/`. Yellow (`marker`, `marked`) is only for evidence.
- No inline scripts, `<style>` elements or other hosts: the security policy blocks them.
- Call `expectAccessible(page)` in its browser test.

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
cd backend && uv run alembic revision -m "add something" --rev-id 0009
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
| `frontend` | Lint, tests, types, whether the API types are current, production build |
| `stack` | Builds and starts everything, then runs `make check`, the outage, sign-in, document and answer tests, and the browser tests with accessibility checks. A small stand-in replaces the models |
| `supply-chain` | Vulnerabilities, licences, and secrets anywhere in Git history |

GitHub Actions are pinned to exact commits, so a changed tag cannot alter the build.
