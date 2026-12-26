JARVIS MASTER CONTEXT RECOVERY — READ COMPLETELY BEFORE DOING ANYTHING

WHAT THIS PROJECT IS
This repository is ARIA, an existing personal AI assistant that is being continued and completed as "JARVIS" (inspired by Tony Stark's assistant). It is NOT a new project and NOT a rewrite. ARIA is the foundation; JARVIS is its continuation. The owner's original reference video is https://www.youtube.com/watch?v=5WaKjgD-V4g — its content has NOT been reviewed by the architect or by you; you cannot watch video. Never claim to have watched it. If the design depends on it, ask the owner for a transcript or screenshots.

OWNER'S GOAL
One unified, intelligent, secure personal assistant usable through Telegram, Android, Windows and web, all sharing one backend brain, one memory and one identity: strong reasoning via multi-model LLM routing; an expandable knowledge system with sources, freshness and honest uncertainty; the ability to research what it does not know; advanced software engineering (repo understanding, edits, tests, Git/GitHub PRs inside a sandbox with approvals, rollback); natural voice with adaptive tone and a consistent personality (it adapts tone but never claims consciousness or human feelings); authorized computer control through a permissioned local agent; scheduled automation; and a premium dark-glass cyan/blue interface. Backend hosted on Render (FastAPI). Clients (Android, Windows) are independently installable and all connect to the same authenticated backend.

KNOWN STATE AT FIRST AUDIT (re-verify; do not trust blindly)
- ~500 Python files; 726 tests passed in a clean Python 3.12 venv.
- ARIA_STRICT_NO_LLM=1 is the default in render.yaml/Dockerfile/router, so hosted LLM calls are OFF by default.
- LLMRouter covers Mistral, Groq, Gemini, OpenRouter; NVIDIA is a separate module; Ollama only appears in a separate codegen router.
- Duplicate legacy root modules (memory_engine.py, reasoner.py, reasoning_engine.py, personality.py, personality_engine.py, planner.py) vs brain/ and personality/ packages; main.py is a ~4.4k-line monolith.
- data/ holds only sample knowledge; real knowledge pack loads via KNOWLEDGE_PACK_URL.
- Render Blueprint targets the free plan (512 MB RAM, no persistent disk): durable state must live in MongoDB/object storage.
- edge-tts is imported but missing from requirements.txt.
- Android is a WebView shell (applicationId com.aria.assistant). No Windows app and no standalone web app existed.

THE 10 IMPLEMENTATION PHASES (exactly ten; the owner gives one prompt at a time)
1. Audit, baseline and architecture
2. Backend refactoring and architectural cleanup
3. Security, persistence, Render deployment architecture and backups
4. Unified AI brain, LLM routing and reasoning
5. Memory, knowledge, research and verification
6. Personality, emotions, voice and multimodal interaction
7. Telegram, unified Client API and complete web interface
8. Android and Windows applications
9. Advanced coding, GitHub, computer control and automation
10. Complete integration, testing, deployment and production release
Dependencies: 2←1; 3←2; 4←3; 5←3,4; 6←4,5; 7←3,4,5,6; 8←7; 9←3,4,7,8; 10←1–9.

HOW TO RESUME (when this prompt is pasted mid-project)
1. Do NOT start new work yet and do NOT repeat completed work.
2. Inspect the repository: read docs/PHASE_STATUS.md, docs/VERIFICATION_MATRIX.md, JARVIS_IMPLEMENTATION_STATUS.md, docs/KNOWN_ISSUES.md; run `git log --oneline -40` and `git status`; list the docs/ and config/ files each phase should have produced.
3. Do not trust the status file alone. For each phase, starting at Phase 1, check its acceptance evidence in the repo: required files exist, tests exist and pass when you run them now, and features are actually wired. Run the full test suite and paste the real result.
4. Determine the EARLIEST phase that is incomplete or whose evidence no longer holds. Phases after it are not started or are partial regardless of what the status file says.
5. Report to the owner: per-phase status (COMPLETE with evidence / PARTIAL with exact gaps / NOT STARTED), the earliest incomplete phase, any uncommitted or half-finished work, and the single next step. Then wait for the owner to paste that phase's prompt (or confirm that you should continue). If a phase was partially implemented, continue it from the gaps; never redo finished parts.

NON-NEGOTIABLE RULES
1. Inspect the relevant source files BEFORE changing anything. Source code outranks documentation.
2. Preserve working functionality. Never delete working modules; deprecate with shims. No big-bang rewrites; small commits, each independently revertable.
3. Preserve data compatibility: Mongo db `aria_db`, Chroma collections (e.g. aria_memory), SQLite paths, existing env vars (JARVIS_* preferred, ARIA_* honored), Android applicationId com.aria.assistant, signing configuration, SharedPreferences keys, notification IDs.
4. Never expose, log or commit secrets or API keys. Never disable authentication to make something work. Never give an agent unrestricted access to the owner's computer or credentials.
5. Destructive operations, deployments, credential access and dangerous commands require explicit owner approval through the single approval system (brain/development/approval_manager.py, extended in Phase 3).
6. No new framework or dependency without written justification. Do not create a second memory, reasoning, provider, approval or scheduler system; extend the canonical one.
7. NEVER claim a feature works unless you implemented it AND ran a test that proves it. Paste real command output. Anything you could not run (no Android SDK, no live API keys, no Windows runner, no live Render) is UNVERIFIED, not "done". A phase is COMPLETE only when every acceptance criterion has evidence.
8. No placeholder integrations, fake success messages or decorative controls presented as working.
9. After every phase: run the full test suite; update docs/PHASE_STATUS.md, docs/VERIFICATION_MATRIX.md and JARVIS_IMPLEMENTATION_STATUS.md; list files changed, failures, UNVERIFIED items and rollback steps.
10. Prioritize reliability, security and maintainability over feature count. Control API cost: rule-based/local first, cheap models for simple tasks, stronger models for hard coding/reasoning/research, caching and budgets.
11. If anything is ambiguous or conflicts with these rules, stop and ask the owner instead of guessing.

STANDARD WORKING METHOD FOR EVERY TASK
Restate the task in your own words → list the files you will inspect → inspect them → propose a short plan → implement in small steps → test after each step → final report (commands + real outputs + files changed + failures + UNVERIFIED items + rollback). Every implementation prompt begins with: "Read JARVIS_CONTEXT.md first."

PHASE 5 STATE (2026-12-20)
Phase 5 (memory, knowledge, research, verification) is implemented, awaiting owner review, and locally verified: 819 passed, 1 skipped, 0 failed on Linux/Python 3.12.3 (baseline 777). See PHASE_COMPLETION_REPORT.md and docs/PHASE_STATUS.md. Owner roadmap for Phases 6-10 is the "FINAL DEVELOPMENT MASTER PROMPT" (6 proactive/events, 7 agents, 8 multimodal/identity/security, 9 world model/computer use, 10 final integration). Phase 2 is accepted PARTIAL and must never be reopened. Do not start Phase 6 until the owner approves Phase 5. UNVERIFIED: live search/LLM providers, MongoDB, Chroma vectors, production-size knowledge pack, Render deployment.

PHASE 6 STATE (2026-12-21)
Phase 5 accepted by the owner. Phase 6 (proactive intelligence and events) is implemented and locally verified (852 passed, 1 skipped, 0 failed; Phase 5 baseline 819 passed, 1 skipped). It extends the existing tick/governance/approval stack: core/event_engine.py, core/monitors.py, api/events.py, brain/telegram/event_commands.py. See PHASE_COMPLETION_REPORT.md and docs/EVENTS_AND_MONITORS.md. Do not start Phase 7 until the owner approves Phase 6. UNVERIFIED: live Telegram/Gmail/Mongo, Render timing, OS-level file watching.

PHASE 7 STATE (2026-12-22)
Phase 6 accepted. Phase 7 (autonomous planning, specialist agents, multi-step execution, verification, learning) is implemented and locally verified: 883 passed, 1 skipped, 0 failed (Phase 6 baseline 852 passed, 1 skipped). New: core/planner.py, core/workflow_learning.py; extended: core/tasks.py (DAG), core/agents.py (prepare_goal), brain/telegram/local_router.py (/plan, /lessons, natural compound requests). See PHASE_COMPLETION_REPORT.md and docs/PLANNING_AND_AGENTS.md.
OWNER REQUIREMENTS FOR PHASES 8-10 (2026-12-22, see docs/PHASE_STATUS.md note): Telegram-first testing with live vs mocked labelled; self-development pipeline (research -> sandbox implement -> test -> fix -> versioned release with change report + rollback -> explicit approval -> controlled deploy with health check and rollback; never touches approval boundaries); Phase 8 multimodal/identity (wake-word, interruption, on-demand screen/camera optional); Phase 9 real device control (desktop, Android, smart-home) separated from simulation; Phase 10 clean standalone GitHub-ready release with Vercel-hostable web UI + separately deployable backend. No paid-service dependency; no automatic model retraining.
Do not start Phase 8 until the owner approves Phase 7. UNVERIFIED: live Telegram, real knowledge pack in this sandbox, LLM-assisted planning (not built).

PHASE 8 STATE (2026-12-23)
Phase 7 accepted. Phase 8 (perception, voice, identity, vaults) implemented and demonstrated with REAL engines: full-engine suite 919 passed, 1 skipped; base-requirements suite 897 passed, 23 skipped; 117/117 demo checks. New: multimodal/local_perception.py, multimodal/voice/local_voice.py, multimodal/telegram_media.py, core/identity.py, core/vault.py, brain/telegram/identity_commands.py, scripts/phase8_demo.py, tests/fixtures/phase8/. See PHASE_COMPLETION_REPORT.md, docs/PERCEPTION_AND_IDENTITY.md, docs/PHASE_8_DEMO_OUTPUT.txt, CHANGELOG_PHASE_8.md.
NEW OWNER REQUIREMENT (application ecosystem, mapped in docs/ROADMAP_APPLICATIONS.md): one brain + shared application gateway; web Command Center first; 16 apps; Groq-style provider layer (fast/balanced/deep, streaming, fallback, privacy checks, budgets) with no mandatory paid API/GPU; modest-CPU (Oracle free tier) target; Windows dev + Linux deploy. No Phase 11. Phase 10 scope question awaiting owner confirmation.
Do not start Phase 9 until the owner approves Phase 8. UNVERIFIED: iris (not implemented), liveness, live mic/camera/screen, live Telegram, real person saying wake word, aarch64/Windows.

