# Review service: agents post typed questions, James answers them on the site, agents read the answers
# (nornir-docker/review-kit/README.md). Internal only: compose.review-kit.yaml publishes it on the LAN address.
# Build context: the monorepo root. Standard library only; no pip install.
FROM python:3.14-slim

COPY nornir-docker/review-kit/server /app/server
COPY nornir-docker/review-kit/schema /app/schema
COPY nornir-docker/review-kit/web /app/web

ENV REVIEW_KIT_DATA=/data REVIEW_KIT_PORT=8097 PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
EXPOSE 8097
# /db: the database on a local volume (SQLite's WAL does not work over the 9p bind mount of /data)
RUN mkdir /db && chown 1000:1000 /db
VOLUME /data /db
USER 1000:1000
HEALTHCHECK --interval=60s --timeout=5s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8097/api/types', timeout=4)"
CMD ["python", "/app/server/review_service.py"]
