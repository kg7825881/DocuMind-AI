FROM ghcr.io/astral-sh/uv:0.13.17 AS uv

FROM python:3.13-slim-trixie AS build
COPY --from=uv /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --locked --no-default-groups --no-install-project
COPY . .
RUN uv sync --locked --no-default-groups --no-editable

# The large part first, so that changing our code does not download it again.
FROM python:3.13-slim-trixie AS build-parser
COPY --from=uv /uv /bin/uv
ENV UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --locked --no-default-groups --group parser --no-install-project
COPY src/documind/parser/models.py /tmp/models.py
# Plain HTTPS, because the faster protocol can hang without ever timing out.
RUN HF_HUB_DISABLE_XET=1 .venv/bin/python /tmp/models.py /models && rm -rf /models/*/.cache
COPY . .
RUN uv sync --locked --no-default-groups --group parser --no-editable

FROM python:3.13-slim-trixie AS runtime
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin documind
WORKDIR /app
COPY --from=build /app/.venv .venv
COPY alembic.ini ./
COPY migrations migrations
ENV PATH=/app/.venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
USER documind

FROM python:3.13-slim-trixie AS parser
RUN useradd --uid 10002 --no-create-home --shell /usr/sbin/nologin parser
WORKDIR /app
COPY --from=build-parser /models /models
COPY --from=build-parser /app/.venv .venv
ENV PATH=/app/.venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 DOCUMIND_PARSER_MODELS=/models
USER parser
CMD ["python", "-m", "documind.parser.server"]

FROM runtime AS worker
CMD ["celery", "--app", "documind.worker.app:celery_app", "worker", "--concurrency", "1", "--without-gossip", "--without-mingle"]

FROM runtime AS api
EXPOSE 8000
CMD ["uvicorn", "documind.api.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--timeout-graceful-shutdown", "20"]
