# Architecture Decision Records (ADRs)

Status: **PROPOSED** (Phase 1 — owner confirmation required before implementation in Phases 2–9)  
No decision below is implemented in Phase 1.

---

## ADR-001: Single Client API Shape (REST + SSE vs WebSocket)

- **Context:** Currently routes are split across `main.py` (`/chat`, `/app/command`, `/app/login`, `/app/notifications`, `/telegram-webhook`) and 11 included routers with inconsistent payloads. Web, Android, and Windows clients need one contract.
- **Options:**
  1. **REST + SSE (Server-Sent Events)** for streaming text/status, plus optional WebSocket only for future bidirectional voice/agent streams.
  2. **REST + WebSocket for everything.**
  3. **GraphQL / gRPC.**
- **Tradeoffs:**
  - REST + SSE works cleanly through Render proxies, HTTP/2, standard `fetch`/`EventSource`, and Android `OkHttp`, with trivial reconnect and curl debuggability.
  - WebSocket-for-everything adds connection state/heartbeat complexity on serverless/sleeping Render instances.
  - GraphQL/gRPC introduces new dependencies and build steps with little benefit for a single-owner assistant.
- **Recommendation:** **Option 1 — REST + SSE under `/api/v1/*`** (preserving legacy routes as aliases until migrated), adding a dedicated WebSocket endpoint only if bidirectional live audio is introduced in Phase 6+.
- **Owner confirmation:** **Confirmed (2026-12-19)** — Option A (Render Free + MongoDB Atlas Free + S3-compatible storage) selected; documented in `docs/RENDER_ARCHITECTURE.md`.

---

## ADR-002: LLM Policy Modes (Replacing Boolean `ARIA_STRICT_NO_LLM`)

- **Context:** Currently `ARIA_STRICT_NO_LLM` (default `1`) is a boolean flag checked in `core/configuration.py`, `core/llm_gate.py`, `brain/llm/llm_router.py`, `integrations/nvidia_nim.py`, and `brain/development/code_generation_router.py`. It does not distinguish local-only, budget-capped fallback, or coding-only policies.
- **Options:**
  1. Keep `ARIA_STRICT_NO_LLM` boolean only.
  2. Replace internally with `JARVIS_LLM_POLICY` enum (`off`, `local_only`, `fallback_budgeted`, `cloud_allowed`) while honoring `ARIA_STRICT_NO_LLM=1` as an override alias for `off`.
  3. Per-provider boolean flags only.
- **Tradeoffs:**
  - Option 1 is safe by default but too coarse for real assistant usage.
  - Option 2 gives clear cost control, preserves fail-closed backward compatibility (`ARIA_STRICT_NO_LLM=1` always forces `off`), and unifies `LLMRouter`, `nvidia_nim`, and `CodeGenerationRouter` behind `core/llm_gate.py`.
  - Option 3 fragments policy across modules and risks accidental spend.
- **Recommendation:** **Option 2 — `JARVIS_LLM_POLICY`** defaulting to `off` until explicitly changed by the owner, with `ARIA_STRICT_NO_LLM` honored as legacy alias.
- **Owner confirmation:** **Confirmed (2026-12-19)** — Option A (Render Free + MongoDB Atlas Free + S3-compatible storage) selected; documented in `docs/RENDER_ARCHITECTURE.md`.

---

## ADR-003: Canonical Memory System

- **Context:** Memory is spread across root `memory_engine.py` (legacy), `brain/memory/memory_engine.py`, `brain/memory/jarvis_memory_system.py`, `brain/memory/memory_router.py`, `brain/memory/working_memory.py`, and `brain/memory/memory_conversation_manager.py`.
- **Options:**
  1. Keep calling individual memory classes directly from routes/core.
  2. Standardize on **`JarvisMemorySystem`** (`brain/memory/jarvis_memory_system.py`) as the single canonical gateway wrapping existing `MemoryEngine`, `WorkingMemory`, `MemoryRouter`, `RepositoryMemory`, and `ExperienceEngine`.
  3. Rewrite a brand-new memory subsystem.
- **Tradeoffs:**
  - Option 1 perpetuates duplicate/inconsistent recall and storage bugs.
  - Option 2 preserves all existing Mongo/Chroma/SQLite data compatibility and tests while establishing one contract.
  - Option 3 violates the non-rewrite rule and risks data loss.
- **Recommendation:** **Option 2 — `JarvisMemorySystem` as the canonical gateway** (deprecation shims for root `memory_engine.py`).
- **Owner confirmation:** **Confirmed (2026-12-19)** — Option A (Render Free + MongoDB Atlas Free + S3-compatible storage) selected; documented in `docs/RENDER_ARCHITECTURE.md`.

---

## ADR-004: Render Plan and Durable Storage

- **Context:** `render.yaml` targets the Render **free** plan (512 MB RAM, 0.1 CPU, spins down when idle, **no persistent disk**). Local SQLite files vanish on restart/redeploy.
- **Options:**
  1. **Render Free + external MongoDB Atlas Free (M0) + GitHub Release Knowledge Pack** (`JARVIS_ENABLE_VECTOR=0`).
  2. **Render Starter (paid, ~$7/mo) + Persistent Disk** (always-on, local SQLite/Chroma safe).
  3. **Self-host on Oracle Ampere Free / VPS** (templates already exist in `deploy/oracle/`).
- **Tradeoffs:**
  - Option 1 is \$0/mo and survives restarts via Atlas, but suffers cold starts, 512 MB RAM cap, and requires external cron pings (`.github/workflows/cron-tick.yml`).
  - Option 2 removes cold starts and enables persistent disk for SQLite/backups, at a modest monthly cost.
  - Option 3 gives full control and more RAM for \$0/mo (if account available), but shifts OS/TLS/backup operations onto the owner.
- **Recommendation:** **Option 1 for development/MVP**, transitioning to **Option 2 (or Option 3)** when always-on scheduling, faster voice/API latency, or persistent local vector search is needed. Always keep MongoDB `aria_db` as the durable system of record so moving hosts is seamless.
- **Owner confirmation:** **Confirmed (2026-12-19)** — Option A (Render Free + MongoDB Atlas Free + S3-compatible storage) selected; documented in `docs/RENDER_ARCHITECTURE.md`.

---

## ADR-005: Windows Desktop Shell (Tauri v2 vs Electron)

- **Context:** No Windows app currently exists. The target is a lightweight, independently installable dark-glass desktop client connecting to the Render backend.
- **Options:**
  1. **Tauri v2** (WebView2 on Windows, Rust core).
  2. **Electron** (bundled Chromium + Node.js).
  3. **PWA only** (browser-installed).
- **Tradeoffs:**
  - Tauri v2 produces small installers (~5–15 MB) and low RAM (~40–80 MB) while reusing the standalone web UI and offering clean Rust-side tray/hotkey/permissioned-agent hooks. Requires Rust toolchain in CI.
  - Electron is very mature and JS-only, but ships ~150+ MB installers and uses higher idle RAM.
  - PWA has zero install overhead but lacks reliable global hotkeys, system tray, and local agent integration.
- **Recommendation:** **Option 1 — Tauri v2** wrapping the standalone web UI, introduced in Phase 8.
- **Owner confirmation:** **Confirmed (2026-12-19)** — Option A (Render Free + MongoDB Atlas Free + S3-compatible storage) selected; documented in `docs/RENDER_ARCHITECTURE.md`.

---

## ADR-006: Android UI Approach

- **Context:** `android/` is a Java project (`AriaGlassActivity.java` loading `assets/index.html` in a WebView, plus legacy `MainActivity.java`) with `applicationId com.aria.assistant`, `minSdk 23`, `targetSdk 35`.
- **Options:**
  1. **Keep WebView + Java indefinitely.**
  2. **Big-bang rewrite to Kotlin + Jetpack Compose.**
  3. **Incremental Kotlin + Jetpack Compose screen-by-screen** alongside existing Java classes, keeping `applicationId com.aria.assistant`, signing env vars, `aria_auth` SharedPreferences, and notification IDs.
- **Tradeoffs:**
  - Option 1 is fastest to ship but limits native feel, background audio, and smooth dark-glass rendering.
  - Option 2 risks breaking working auth, voice, and notification bridges and violates the incremental rule.
  - Option 3 delivers native UX gradually with low risk and easy rollback per screen.
- **Recommendation:** **Option 3 — Incremental Kotlin + Jetpack Compose**, keeping `AriaGlassActivity` working during migration.
- **Owner confirmation:** **Confirmed (2026-12-19)** — Option A (Render Free + MongoDB Atlas Free + S3-compatible storage) selected; documented in `docs/RENDER_ARCHITECTURE.md`.

---

## ADR-007: Web Frontend Stack

- **Context:** No standalone web app exists (only `android/app/src/main/assets/index.html`, 65 KB embedded UI). Both web users and the future Tauri v2 Windows shell will consume this UI.
- **Options:**
  1. **React + Vite + TypeScript + Tailwind CSS.**
  2. **Next.js (App Router).**
  3. **Vanilla HTML/JS (extending `assets/index.html`).**
- **Tradeoffs:**
  - React + Vite + TS + Tailwind is lightweight, builds to static assets servable from any CDN/FastAPI/Tauri, has zero SSR server cost, and has the largest ecosystem for accessible dark-glass components and streaming UI.
  - Next.js adds unnecessary server/SSR complexity when the backend is already FastAPI.
  - Vanilla JS becomes hard to maintain once chat streaming, approvals, memory, knowledge citations, and coding panels are added.
- **Recommendation:** **Option 1 — React + Vite + TypeScript + Tailwind CSS** (static SPA, no SSR).
- **Owner confirmation:** **Confirmed (2026-12-19)** — Option A (Render Free + MongoDB Atlas Free + S3-compatible storage) selected; documented in `docs/RENDER_ARCHITECTURE.md`.

---

## ADR-008: Sandboxing Model for the Coding Workspace

- **Context:** `brain/development/` contains repo analysis, code writing, git, and deployment modules. Autonomous code execution/editing must never expose host credentials or unrestricted filesystem access.
- **Options:**
  1. **In-process subprocess with `FilesystemGuard`** only (current pattern).
  2. **Rootless container / ephemeral Docker sandbox** (no host mounts outside target repo clone, no prod env secrets, network disabled during tests, resource limits) + mandatory `ApprovalManager` gate before push/PR/deploy.
  3. **Remote ephemeral runner (e.g., GitHub Actions / cloud sandbox)** for test execution and PR validation.
- **Tradeoffs:**
  - Option 1 is insufficient against malicious or buggy generated code.
  - Option 2 isolates filesystem, network, and env secrets reliably for local/self-hosted development.
  - Option 3 works even when the backend runs on Render free tier (no Docker-in-Docker), using CI runners for execution.
- **Recommendation:** **Option 2 (Docker sandbox) for local/VPS development + Option 3 (CI/remote runner) when hosted on Render**, always gated by `brain/development/approval_manager.py`.
- **Owner confirmation:** **Confirmed (2026-12-19)** — Option A (Render Free + MongoDB Atlas Free + S3-compatible storage) selected; documented in `docs/RENDER_ARCHITECTURE.md`.
