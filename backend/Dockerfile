# CardioConnect API image
FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
RUN apt-get update && apt-get install -y --no-install-recommends postgresql-client age \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /srv/app
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY app ./app
COPY migrations ./migrations
COPY alembic.ini .
COPY scripts ./scripts
RUN useradd --system --uid 10001 --home /srv/app cc && mkdir -p /srv/data/documents \
    && chown -R cc:cc /srv/data && chmod 700 /srv/data
USER cc
ENV CC_DOCUMENT_DIR=/srv/data/documents
EXPOSE 8000
# umask 077: encrypted documents are readable only by the service account.
CMD ["sh", "-c", "umask 077 && alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers ${CC_WORKERS:-2} --proxy-headers --forwarded-allow-ips='*' --no-server-header"]
