# JARVIS - lean image for non-root hosts (Render free, Oracle, Hugging Face Spaces, any container platform).
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# Non-root user with an explicit UID/GID (some hosts require 1000; override with --build-arg).
ARG APP_UID=10001
ARG APP_GID=10001
RUN groupadd --gid ${APP_GID} jarvis && useradd --uid ${APP_UID} --gid ${APP_GID} --create-home --shell /usr/sbin/nologin jarvis

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .
# Precompile bytecode at build time (cold starts on 0.1 CPU) and bake the knowledge pack (seed fallback if no URL).
ARG KNOWLEDGE_PACK_URL=""
ARG KNOWLEDGE_PACK_SHA256=""
RUN python -m compileall -q /app >/dev/null 2>&1 || true
RUN python scripts/fetch_knowledge_pack.py

# The writable state folder is created and owned BEFORE switching user. core/paths.py also falls back to /tmp
# automatically, so a read-only root filesystem works when JARVIS_DATA_DIR (or /tmp) is writable.
RUN mkdir -p /app/data && chown -R jarvis:jarvis /app
ENV JARVIS_DATA_DIR=/app/data \
    ARIA_STRICT_NO_LLM=1 \
    JARVIS_ENABLE_VECTOR=0 \
    JARVIS_ENABLE_WEB=0 \
    JARVIS_TELEGRAM_MODE=webhook
USER ${APP_UID}:${APP_GID}

EXPOSE 10000
CMD ["sh", "-c", "exec uvicorn main:app --host 0.0.0.0 --port \"${PORT:-10000}\" --workers 1"]
