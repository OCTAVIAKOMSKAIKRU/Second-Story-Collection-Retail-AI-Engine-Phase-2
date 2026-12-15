# The Second Story shop, the same on every machine: docker compose up, then http://localhost:5000
# If Docker Hub rate-limits you, the same official image is mirrored:
#   docker compose build --build-arg BASE=public.ecr.aws/docker/library/python:3.12-slim
ARG BASE=python:3.12-slim
FROM ${BASE}

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
# Runtime data (orders, events, alerts) lives in /app/var, a volume, never in the image.
RUN useradd --create-home --uid 10001 shop \
 && mkdir -p /app/var \
 && chown -R shop:shop /app/var /app/data
USER shop

ENV HOST=0.0.0.0 \
    PORT=5000 \
    STORE_DB=/app/var/store.db \
    EVENTS_DIR=/app/var/events \
    ALERTS_DIR=/app/var/alerts \
    PYTHONUNBUFFERED=1
EXPOSE 5000
CMD ["python", "app.py"]
