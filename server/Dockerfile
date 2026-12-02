# M-Group Platform server image (spec §15). Build context is the server/ directory.
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

RUN useradd --create-home --uid 10001 mgroup

WORKDIR /app/server
COPY pyproject.toml ./
COPY app ./app
COPY alembic ./alembic
COPY alembic.ini ./
RUN pip install --no-cache-dir . \
    && mkdir -p /app/server/data \
    && chown -R mgroup:mgroup /app/server/data

USER mgroup
EXPOSE 8000
# Migrations run on every start; they are idempotent at head.
CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers"]
