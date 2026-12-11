# syntax=docker/dockerfile:1
# Thetis in one container: FastAPI serves the API and the built frontend on one port.
# No secret is baked in: set THETIS_ACCESS_CODE (and ANTHROPIC_API_KEY, if you want the Claude
# features) as the host's secrets, and mount a persistent disk at /data. See DEPLOY.md.

FROM node:22-slim AS web
WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim
# Readings, checks and "today" are kept in local time, so the container needs the hatchery's zone (TZ)
RUN apt-get update && apt-get install -y --no-install-recommends tzdata && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:0.11 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_NO_CACHE=1 UV_PYTHON_DOWNLOADS=never
WORKDIR /app/backend
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --locked --no-dev
COPY backend/app ./app
COPY seed /app/seed
COPY tools /app/tools
COPY fixtures/demo /app/fixtures/demo
COPY fixtures/slides /app/fixtures/slides
COPY --from=web /app/frontend/dist /app/frontend/dist

# The port comes from THETIS_PORT, else the PORT a host sets, else 8000. The host's proxy terminates
# https, so uvicorn trusts its forwarded headers; only that proxy can reach the container.
ENV PATH="/app/backend/.venv/bin:$PATH" \
    THETIS_DATA_DIR=/data \
    THETIS_SEED_CACHE=/data/cache/seed-photos \
    THETIS_HOST=0.0.0.0 \
    FORWARDED_ALLOW_IPS="*" \
    TZ=America/Los_Angeles
EXPOSE 8000
CMD ["python", "-m", "app.serve"]
