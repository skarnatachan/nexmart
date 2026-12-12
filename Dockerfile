FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HOME=/home/app

# curl is only used by the container healthcheck
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 1000 app

WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY --chown=app:app . .
RUN chmod +x docker/entrypoint.sh \
    && mkdir -p /app/media /app/staticfiles /app/chroma_db /home/app/.cache \
    && chown -R app:app /app/media /app/staticfiles /app/chroma_db /home/app

USER app
ENTRYPOINT ["/app/docker/entrypoint.sh"]
EXPOSE 8000
