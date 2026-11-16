# syntax=docker/dockerfile:1
# Build context is the repo root (see compose.yaml).
FROM ghcr.io/astral-sh/uv:0.13.8 AS uv

FROM python:3.12-slim-trixie
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv \
    PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1
WORKDIR /app

COPY backend/pyproject.toml backend/uv.lock backend/.python-version ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev --no-install-project

COPY backend/alembic.ini ./
COPY backend/migrations ./migrations
COPY backend/src ./src
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev

# A named volume mounted here starts with this owner, so the worker can write raw files.
RUN useradd --system --uid 10001 alphapulse && mkdir -p /data/raw && chown alphapulse /data/raw
USER alphapulse
EXPOSE 8000
CMD ["alphapulse", "api"]
