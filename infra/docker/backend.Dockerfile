# Build context: repository root. Layout mirrors the repo so config/ is found at /srv/config.
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /srv/apps/backend

COPY apps/backend/pyproject.toml ./
COPY apps/backend/app ./app
RUN pip install .

COPY apps/backend/alembic.ini ./
COPY apps/backend/migrations ./migrations
COPY config /srv/config

RUN useradd --system --uid 10001 marketlens
USER marketlens

EXPOSE 8000
# Migrate, seed/top-up demo data (idempotent), then serve.
CMD ["sh", "-c", "alembic upgrade head && python -m app.scripts.seed && uvicorn app.main:app --host 0.0.0.0 --port 8000"]
