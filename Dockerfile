# Video Translator image.
#
# Stage 1 builds the Pop Material SPA with Node + pnpm from web/package.json and
# web/pnpm-lock.yaml (frozen install, output web/dist).
# Stage 2 installs the locked Python runtime into /app/.venv with uv.
# Stage 3 is the slim runtime: ffmpeg (libass + libx264), Noto CJK fonts,
# non-root user, /data volume, healthcheck and `vidtrans serve`.
#
# Build:  docker build -t vidtrans:local .
# Run:    see docker-compose.yml or docs/deployment.md

# --- Stage 1: frontend -------------------------------------------------------
FROM node:22-bookworm-slim AS web-build

WORKDIR /web

# Pin the pnpm version that generated web/pnpm-lock.yaml.
RUN npm install --global pnpm@12.18.0

COPY web/package.json web/pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile

COPY web/ ./
RUN pnpm build

# --- Stage 2: Python virtualenv from uv.lock --------------------------------
FROM python:3.12-slim-bookworm AS python-build

COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /uvx /bin/

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv

WORKDIR /app

# README.md is referenced by pyproject.toml as the project readme.
COPY pyproject.toml uv.lock README.md ./
COPY src ./src

RUN uv sync --frozen --no-dev --no-editable

# --- Stage 3: runtime --------------------------------------------------------
FROM python:3.12-slim-bookworm AS runtime

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH="/app/.venv/bin:${PATH}" \
    VIDTRANS_DATA_DIR=/data \
    VIDTRANS_HOST=0.0.0.0 \
    VIDTRANS_PORT=8080 \
    VIDTRANS_WEB_DIST_DIR=/app/web/dist

# ffmpeg from Debian ships libass + libx264; fonts-noto-cjk supplies
# "Noto Sans CJK SC" for hard-subtitle rendering, and fontconfig builds its
# cache so libass can resolve the family name.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates \
        ffmpeg \
        fontconfig \
        fonts-noto-cjk \
    && rm -rf /var/lib/apt/lists/*

RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app \
        --home-dir /home/app --create-home --shell /usr/sbin/nologin app

WORKDIR /app

COPY --from=python-build --chown=app:app /app/.venv /app/.venv
COPY --from=web-build --chown=app:app /web/dist /app/web/dist

RUN mkdir -p /data && chown -R app:app /data

USER app

EXPOSE 8080
VOLUME ["/data"]

# /api/v1/health is public and returns 200 when the API is up. Read the port
# from VIDTRANS_PORT so overriding the container port does not break the probe.
HEALTHCHECK --interval=10s --timeout=5s --start-period=20s --retries=6 \
    CMD ["python", "-c", "import os, urllib.request; port = os.environ.get('VIDTRANS_PORT', '8080'); urllib.request.urlopen(f'http://127.0.0.1:{port}/api/v1/health', timeout=4)"]

CMD ["vidtrans", "serve"]
