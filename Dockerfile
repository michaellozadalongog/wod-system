FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TZ=Pacific/Honolulu \
    WOD_DB=/data/wod.db BACKUP_DIR=/data/backups MEDIA_DIR=/data/media
RUN apt-get update && apt-get install -y --no-install-recommends tzdata curl \
    && rm -rf /var/lib/apt/lists/* && useradd -m -u 1000 wod && mkdir /data && chown wod /data

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY --chown=wod . .

ARG WOD_VERSION=dev
ENV WOD_VERSION=$WOD_VERSION
USER wod
VOLUME /data
EXPOSE 8000
HEALTHCHECK --interval=60s --timeout=5s CMD curl -fs http://localhost:8000/healthz || exit 1
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
