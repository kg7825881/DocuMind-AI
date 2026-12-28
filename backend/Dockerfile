FROM ghcr.io/astral-sh/uv:0.13.17 AS uv

FROM python:3.13-slim-trixie AS build
COPY --from=uv /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --locked --no-dev --no-install-project
COPY . .
RUN uv sync --locked --no-dev --no-editable

FROM python:3.13-slim-trixie AS runtime
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin documind
WORKDIR /app
COPY --from=build /app/.venv .venv
COPY alembic.ini ./
COPY migrations migrations
ENV PATH=/app/.venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
USER documind

# Parsers that need large libraries will be added to this target only.
FROM runtime AS worker
CMD ["celery", "--app", "documind.worker.app:celery_app", "worker", "--concurrency", "1", "--without-gossip", "--without-mingle"]

FROM runtime AS api
EXPOSE 8000
CMD ["uvicorn", "documind.api.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--timeout-graceful-shutdown", "20"]
