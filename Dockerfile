FROM python:3.12-slim AS frontend-build

RUN apt-get update && apt-get install -y \
    curl \
    && curl -fsSL https://deb.nodesource.com/setup_20.x | bash - \
    && apt-get install -y nodejs \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY . .

RUN cd frontend && npm ci && npm run build

FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends gpg gpg-agent gpgconf \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

COPY . .

RUN uv sync

COPY --from=frontend-build /app/frontend/dist ./frontend/dist

RUN chmod +x /app/entrypoint.sh

ENTRYPOINT ["/app/entrypoint.sh"]
