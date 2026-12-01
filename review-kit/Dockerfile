# Review kit: question pages and James's answers for tile-pair review sets (rescue-damaged-section skill).
# Internal only: compose.review-kit.yaml publishes it on the workstation's LAN address; no proxy route.
# Build context: the monorepo root (the server and page code live with the skill that uses them).
FROM python:3.14-slim

COPY .cursor/skills/rescue-damaged-section/scripts/review_kit/review_server.py /app/review_server.py

ENV REVIEW_KIT_DATA=/data REVIEW_KIT_PORT=8097 PYTHONUNBUFFERED=1
EXPOSE 8097
VOLUME /data
USER 1000:1000
HEALTHCHECK --interval=60s --timeout=5s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8097/', timeout=4)"
CMD ["python", "/app/review_server.py"]
