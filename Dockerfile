# JARVIS - lean image for Render's free tier (512 MB RAM, 0.1 CPU, ephemeral disk).
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .

# Precompile bytecode at build time: Render's free tier wakes from idle on 0.1 CPU, so avoid
# recompiling ~25k lines of Python on every cold start.
RUN python -m compileall -q /app /usr/local/lib/python3.12/site-packages >/dev/null 2>&1 || true

# Knowledge pack: baked into the image, read-only at runtime. Falls back to the bundled seed pack
# if the URL is unset/unavailable (the build still succeeds, the fallback is printed loudly).
ARG KNOWLEDGE_PACK_URL=""
ARG KNOWLEDGE_PACK_SHA256=""
RUN python scripts/fetch_knowledge_pack.py

# Safe defaults: no external LLM, no Chroma, no live web, ephemeral SQLite unless MONGODB_URI is set.
ENV ARIA_STRICT_NO_LLM=1 \
    JARVIS_ENABLE_VECTOR=0 \
    JARVIS_ENABLE_WEB=0 \
    JARVIS_TELEGRAM_MODE=webhook \
    JARVIS_KNOWLEDGE_DB=/app/data/knowledge.db \
    JARVIS_DB_PATH=/tmp/jarvis.db

RUN useradd --create-home --uid 10001 jarvis && chown -R jarvis:jarvis /app
USER jarvis

EXPOSE 10000
# Single worker (0.1 CPU); Render injects $PORT.
CMD ["sh", "-c", "exec uvicorn main:app --host 0.0.0.0 --port \"${PORT:-10000}\" --workers 1"]
