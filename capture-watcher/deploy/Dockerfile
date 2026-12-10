# Capture watcher image (part B of nornir/.cursor/plans/capture_watcher.plan.md).
# Build context: nornir-docker/capture-watcher/ (compose.yaml sets context: ..).
# Python 3.14 stdlib + requests, installed from the package's pyproject.toml (console script `capture-watcher`).
FROM python:3.14-slim

ARG SOURCE_REVISION=
LABEL org.opencontainers.image.title="capture-watcher" \
      org.opencontainers.image.source="https://github.com/jamesra/nornir-docker" \
      org.opencontainers.image.revision="${SOURCE_REVISION}"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

COPY pyproject.toml README.md /src/
COPY capture_watcher /src/capture_watcher
RUN pip install "/src[mqtt]" && rm -rf /src

# compose.yaml sets user: to the host owner of Data/ and Work/ (uid 1000 on srv); this is the fallback.
USER 1000:1000
WORKDIR /tmp
ENTRYPOINT ["capture-watcher"]
CMD ["run"]
