# syntax=docker/dockerfile:1

# ---- build: install the locked dependencies and Raven into a virtualenv
FROM python:3.14-slim-trixie AS build
COPY --from=ghcr.io/astral-sh/uv:0.13.0 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never
WORKDIR /app
# Dependencies first: this layer stays cached as long as uv.lock does not change.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY README.md ./
COPY src ./src
RUN uv sync --frozen --no-dev --no-editable

# ---- runtime: only the virtualenv, no build tools, no source tree, non-root user
FROM python:3.14-slim-trixie
# Fixed IDs, so the host can give the data/ directory to this user: chown 10001:10001 data
RUN groupadd --system --gid 10001 raven \
    && useradd --system --uid 10001 --gid 10001 --home-dir /app --shell /usr/sbin/nologin raven \
    && mkdir -p /app/data \
    && chown raven:raven /app/data
WORKDIR /app
COPY --from=build /app/.venv /app/.venv
# The guides served on /docs/
COPY docs /app/docs
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    RAVEN_DB=/app/data/raven.db \
    RAVEN_DOCS=/app/docs
USER raven
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=2)"]
CMD ["raven", "serve", "--host", "0.0.0.0", "--port", "8000"]
