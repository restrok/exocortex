FROM python:3.12-slim

ARG APP_UID=1001
ARG APP_GID=1001

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

RUN groupadd --system --gid ${APP_GID} exocortex \
    && useradd --system --uid ${APP_UID} --gid exocortex --create-home --home-dir /home/exocortex exocortex \
    && mkdir -p /app /data/brain /sources/codex \
    && chown -R exocortex:exocortex /data/brain /sources/codex

WORKDIR /app

COPY pyproject.toml /app/
COPY src /app/src
COPY evals /app/evals

RUN pip install --no-cache-dir .

USER exocortex

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/healthz', timeout=3)" || exit 1

CMD ["brainctl", "--help"]
