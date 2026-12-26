# JARVIS Target Architecture

Status: **PROPOSED** (Phase 1 — awaiting owner confirmation of [DECISIONS.md](DECISIONS.md))  
Scope: Evolution of the existing ARIA repository into JARVIS. Not a rewrite. Preserve working modules, Mongo database `aria_db`, Chroma collections (e.g., `aria_memory`), SQLite paths, env vars (`JARVIS_*` preferred, `ARIA_*` honored), and Android `applicationId com.aria.assistant`.

## 1. High-Level Topology

```mermaid
flowchart LR
    subgraph Clients["Clients (Independently Installable)"]
        TG["Telegram Bot"]
        WEB["Web App (SPA)"]
        AND["Android App (com.aria.assistant)"]
        WIN["Windows Desktop App (Tauri v2)"]
    end

    subgraph API["FastAPI Backend (Render)"]
        GW["Unified Client API (REST + SSE/WS)"]
        AUTH["Owner Session & Device Auth"]
        APP["Approval Manager (Single Gate)"]
        ORCH["Orchestrator / Cognitive Core"]
    end

    subgraph Brain["Core Subsystems"]
        LLM["Unified LLM Router + Policy Gate"]
        MEM["Canonical Memory Gateway (JarvisMemorySystem)"]
        KNOW["Knowledge Pack (SQLite FTS5) + Research"]
        PERS["Personality + Voice/Multimodal"]
        AUTO["Scheduler & Durable Job Queue"]
        CODE["Sandboxed Coding & GitHub Agent"]
    end

    subgraph Storage["Durable Persistence"]
        MONGO["MongoDB Atlas (aria_db)"]
        SQLITE["SQLite (WAL) / Dev Local"]
        VEC["Optional ChromaDB (aria_memory)"]
        OBJ["Object Storage / Release Packs"]
    end

    TG --> GW
    WEB --> GW
    AND --> GW
    WIN --> GW
    GW --> AUTH --> ORCH
    ORCH --> APP
    ORCH --> LLM
    ORCH --> MEM
    ORCH --> KNOW
    ORCH --> PERS
    ORCH --> AUTO
    ORCH --> CODE
    MEM --> MONGO
    MEM --> SQLITE
    MEM --> VEC
    KNOW --> OBJ
    KNOW --> SQLITE
    AUTO --> MONGO
```

## 2. Target Package Boundaries (Phase 2+)

Keep existing imports working via thin deprecation shims; do not delete working code until tests and callers are migrated.

| Layer | Target Responsibility | Current Anchor(s) |
| --- | --- | --- |
| `api/` | Thin HTTP/SSE/WS route modules (split out of `main.py`) | `main.py` (4,460 lines), `api/upload.py` |
| `core/` | Config, paths, logging, auth, LLM policy gate, DI bootstrap | `core/configuration.py`, `core/bootstrap.py` (2,817 lines), `core/llm_gate.py` |
| `brain/llm/` | Single provider router including Mistral, Groq, Gemini, OpenRouter, NVIDIA, Ollama | `brain/llm/llm_router.py`, `integrations/nvidia_nim.py`, `brain/development/code_generation_router.py` |
| `brain/memory/` | Single gateway over working/session, SQLite/Mongo durable, and optional vector memory | `brain/memory/jarvis_memory_system.py` |
| `brain/knowledge/` | Read-only FTS5 knowledge pack + freshness/citation + live research fallback | `brain/knowledge/pack.py`, `brain/knowledge/knowledge_manager.py` |
| `brain/development/` | Sandboxed repo editing, testing, Git/GitHub PRs, single approval gate | `brain/development/approval_manager.py`, `sandbox.py` |
| `personality/` | Consistent persona, adaptive tone, honest AI boundaries | `personality/engine.py`, `personality/emotion.py` |
| `multimodal/` | Pluggable STT, TTS, OCR, vision, document parsing | `multimodal/`, `voice_engine.py` |
| `autonomy/` | Single scheduler + durable job queue + briefings/alerts | `autonomy/scheduler.py`, `autonomy/durable_job_queue.py` |
| `storage/` | MongoDB (`aria_db`) primary for stateless hosts; SQLite WAL fallback for local/tests | `storage/sqlite_store.py` |
| `clients/` (future) | Standalone web SPA and Windows Tauri v2 shell; existing `android/` evolves incrementally | `android/` |

## 3. Unified Client API Shape (Proposed)

All clients (Web, Android, Windows, and Telegram adapter) share one versioned contract under `/api/v1/*`, keeping legacy endpoints (`/chat`, `/app/*`, `/telegram-webhook`, `/health`, `/ready`) working until migrated:

- **Health & diagnostics:** `GET /health` (liveness), `GET /ready` (readiness), `GET /api/v1/status`
- **Auth & devices:** `POST /api/v1/auth/login`, `POST /api/v1/auth/refresh`, `POST /api/v1/auth/logout`, `GET /api/v1/auth/devices`
- **Conversations & streaming:** `GET/POST /api/v1/conversations`, `POST /api/v1/conversations/{id}/messages`, `GET /api/v1/conversations/{id}/stream` (SSE for token/progress streaming; WebSocket reserved for bidirectional voice/agent control)
- **Memory & knowledge:** `GET/POST/DELETE /api/v1/memory`, `POST /api/v1/knowledge/search`
- **Approvals & runs:** `GET /api/v1/approvals`, `POST /api/v1/approvals/{id}/decide`, `GET /api/v1/runs`
- **Automations & notifications:** `GET/POST /api/v1/jobs`, `GET /api/v1/notifications`

## 4. Compatibility Guarantees

- MongoDB database name `aria_db` and existing collection names remain unchanged.
- ChromaDB collection names (`aria_memory`, `aria_knowledge_minilm_v1`) remain unchanged when vector search is enabled.
- SQLite paths continue to resolve via `core/paths.py`.
- Environment variables honor `JARVIS_*` first, falling back to `ARIA_*` / legacy names.
- Android `applicationId com.aria.assistant`, signing env vars (`ARIA_KEYSTORE_*`, `ARIA_KEY_*`), SharedPreferences keys (`aria_auth`), and notification IDs remain unchanged.
