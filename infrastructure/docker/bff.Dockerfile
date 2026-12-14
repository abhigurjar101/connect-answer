# syntax=docker/dockerfile:1.10
#
# connect-bff: Browser BFF: cookie sessions for the web apps (Gunicorn + UvicornWorker, connect.hosts.bff.app:create_app).
#
# Build from the repository root:
#   docker build -f infrastructure/docker/bff.Dockerfile -t connect-bff .
# CI passes PYTHON_BASE and UV_IMAGE pinned by digest from infrastructure/docker/base-images.env.
# The build stages are identical in every backend Dockerfile, so BuildKit builds them once.

ARG PYTHON_BASE=python:3.14-slim-trixie
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.13.7

FROM ${UV_IMAGE} AS uv

FROM ${PYTHON_BASE} AS builder
COPY --from=uv /uv /uvx /bin/
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PYTHON=/usr/local/bin/python3 \
    UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /src
# Dependencies first, so a source-only change reuses this layer.
COPY pyproject.toml uv.lock ./
COPY backend/pyproject.toml backend/pyproject.toml
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --package connect-backend --no-install-workspace
# Then the application, installed non-editable so the runtime needs no source tree.
COPY backend backend
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --package connect-backend --no-editable

FROM ${PYTHON_BASE} AS runtime
LABEL org.opencontainers.image.title="connect-bff" \
      org.opencontainers.image.source="https://dev.azure.com/dpat1411/Connect%20Answer%20AI/_git/Connect%20Answer%20AI" \
      org.opencontainers.image.vendor="Connect Answer"
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    MALLOC_ARENA_MAX=2 \
    PATH=/app/.venv/bin:$PATH \
    CONNECT_HTTP_PORT=8080 \
    CONNECT_HEALTH_PORT=8081 \
    CONNECT_MIGRATIONS_ROOT=/app/database
RUN groupadd --system --gid 10001 connect \
 && useradd --system --uid 10001 --gid 10001 --no-create-home --home-dir /nonexistent \
      --shell /usr/sbin/nologin connect
WORKDIR /app
COPY --from=builder --chown=10001:10001 /app/.venv /app/.venv
# Alembic lines read by connect-migrate (control-plane, platform, tenant fleet).
COPY --chown=10001:10001 database /app/database
COPY --chown=10001:10001 infrastructure/docker/healthcheck.py /app/healthcheck.py
COPY --chown=10001:10001 infrastructure/docker/gunicorn.conf.py /app/gunicorn.conf.py
USER 10001:10001
# 8080: HTTP and the /health/* probes.
EXPOSE 8080
HEALTHCHECK --interval=10s --timeout=3s --start-period=60s --retries=3 \
  CMD ["python", "/app/healthcheck.py", "8080", "/health/live"]
STOPSIGNAL SIGTERM
CMD ["gunicorn", "--config", "/app/gunicorn.conf.py", "connect.hosts.bff.app:create_app()"]
