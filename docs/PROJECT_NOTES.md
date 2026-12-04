# JARVIS PROJECT NOTES (working memory)

## Current phase
Phases 0-3 done (Gate 3 re-verified: 600 tests, smoke 10/10). Phase 4 IN PROGRESS (engine+builder+seed+eval done; real corpus NOT built: no network to dumps). Then 3.5 delivery, webhook autoreg/polling, Render docs, LLM gate, snippets.

## Environment
- Work copy: /home/claude/ARIA-main (Linux container, Python 3.12.3), extracted from uploaded ARIA-main.zip.
- Upload had no .git history and no AGENTS.md; git initialised fresh on branch `jarvis-rewrite`.

## Completed
- P0: .gitignore hardened; staged-file scan found no secret files (only .env.example tracked).

## Decisions
- Ignored by rule (not in release zip): data/aria_open_knowledge.sqlite3, data/aria_proactive.sqlite3,
  aria_data/, aria_vectors/ (Chroma), uvicorn_*.txt logs. The knowledge sqlite is therefore NOT shipped;
  Phase 4 must ship a rebuildable seed corpus + ingestion pipeline instead.

## Failing gates / blockers
- none yet

## Phase 1 baseline (partial, measured)
- Lean venv (no torch/sentence-transformers/rapidocr/edge-tts): `import main` OK.
- `pytest -q`: 475 passed, 0 failed, 4.5s (existing suite; no config failures at baseline).
- Routes in main.py (4149 lines): POST /telegram-webhook (L1685), GET /health (L3875), GET /ready (L3889).
- Code size: brain/ 323 files ~163k lines; core 12 files; tests 90 files.
- Mongo/motor/pymongo referenced in 6 non-test modules.
- Knowledge DB (data/aria_open_knowledge.sqlite3, ignored by git): documents=215, FTS5 rows=215.
  Docs claim 20 domains / 378 topics / 787 entries; docs themselves say 787 is an acquisition candidate list,
  NOT corpus coverage. Actual ingested corpus = 215 documents.
- Requirements.txt lists motor twice and pulls torch/sentence-transformers (heavy) -> Phase 3 split needed.

## Phase 1 findings (done)
- Empty-env app: /health 200; /ready 503 (memory_engine requires Mongo). FinalAutonomousEngineer fails: unexpected kw 'persistent_runtime'.
- 11 root-level modules have 0 non-test importers (LEGACY); tests/test_aria_core.py, test_tool_manager.py, test_final_reliability_fixes.py still import some.
- Real brain = brain/core/cognitive_core.py (7682 lines); message path main.py L1685 -> L2437 -> cognitive_core.process L5496.
- Gate 0 re-verified, 475 passed again.

## Phase 2 (done): tests/characterization/
- Full suite: 486 passed, 2 xfailed (strict). Pass/xfail list:
  - PASS: owner accepted+scheduled; non-owner unauthorized; duplicate scheduled once; bad secret 401; good secret OK;
    owner env unset fails closed; invalid JSON not a 500; startup+/health OK with empty env; /ready 503 truth;
    owner message always gets clean non-empty reply; current-behavior internal-problem reply.
  - XFAIL(strict): test_ready_is_200_without_mongo; test_owner_message_gets_a_real_answer_without_mongo.
- ROOT CAUSE of both: `Service 'memory_engine' is not registered` (core/bootstrap.py L225 builds MemoryEngine only with Mongo).
  Every Telegram message without Mongo currently returns "I ran into an internal problem". Probed 6 gate questions: all fail identically.
- Finding: webhook dedup is an in-memory dict (main._telegram_update_cache); not restart-safe without Mongo -> Phase 3.2 processed_updates.
- Owner env var actually used by webhook: ALLOWED_TELEGRAM_USER_ID; token env: TELEGRAM_TOKEN.

## Phase 3 progress
- 3.1 DONE: core/configuration.py typed flags (use_mongo auto-unless JARVIS_USE_MONGO set, strict_no_llm, enable_web, db_path,
  telegram_mode), secrets masked in repr, bad values fall back w/ warning. tests/test_configuration_settings.py (6). Decision: unset
  JARVIS_USE_MONGO = auto (Mongo only when MONGODB_URI set) so existing Mongo deployments keep working.
- 3.2 DONE: storage/sqlite_store.py (WAL, schema_migrations, conversations, user_memory, kv_state, processed_updates, audit_log,
  backup()) + SqliteDatabase Mongo-compatible async shim so MemoryEngine/DocumentRepository run unchanged on SQLite. tests/test_sqlite_store.py (12).
- 3.3 PARTIAL: core/bootstrap.py builds SQLite-backed MemoryEngine+DocumentRepository when Mongo off. RESULT: /ready 200, messages answered.
  Characterization xfails converted to passing tests. Full suite: 505 passed.
- Gate-3 question probe (no Mongo, no LLM, SQLite): /start -> weak "clarify"; Hello -> OK; 2+2*5 -> 12 OK;
  determinant -> NOT handled; "What is binary search?" -> not in 215-doc corpus (honest fallback); "what did I ask previously" -> NOT handled.
- Test-double lesson: fake Telegram response needs is_success/headers (httpx.Response surface).

## NEW MASTER PROMPT (2nd version) adopted: Render FREE tier
Constraints: 512MB RAM/0.1CPU, ephemeral disk, webhook only, knowledge DB baked into image (read-only), external DB optional.
Memory measured: idle RSS 155 MB after startup (was 200), 187 MB after first sympy use; startup 1.0 s. Targets <250/<400 met.
- Chroma optional: JARVIS_ENABLE_VECTOR (default 0) + core/null_vector.py shim; chromadb import lazy (-~50MB). sympy lazy (-~30MB).
- tests/test_render_footprint.py guards: no torch/chromadb/sympy/pandas/onnxruntime loaded at startup.

## Phase 3 DONE (all commits)
- 3.3 FinalAutonomousEngineer fix: final_autonomous_engineer._build_orchestrator filtered kwargs by signature (+ regression test proven to fail without fix). Startup ERROR lines: 0.
- 3.4 durable dedup (processed_updates via main._durable_store), non-owner polite refusal rate-limited 600s/chat (asyncio task, never schedules processing).
- 3.6/3.8 brain/telegram/local_router.py: commands(/start /help /status /sources /clear /stop) -> math -> recall -> knowledge pack -> (None => legacy cognitive core). Wired by shim main._process_task_impl (original renamed _cognitive_process_impl); turns persisted to SQLite conversations; survives restart (tested).
- 3.7 brain/math_engine/local_math.py: own tokenizer/parser, no eval; sympy; size guards (exponent<=10000, factorial<=5000, input<=400 chars). tests/test_local_math.py incl. injection strings.
- scripts/e2e_telegram_smoke.py: 10/10 PASS (builds seed pack, real knowledge answer + follow-up + honest fallback + non-owner refusal + /ready 200).
- NOT DONE from 3.x: 3.5 delivery (retries/429/typing review), webhook auto-setWebhook + polling mode, /ready per-component ok/disabled/failed list, JARVIS_OWNER_IDS / LLM budget flags, per-chat rate limit.

## Phase 4 status
- brain/knowledge/pack.py = AUTHORITATIVE local Q&A engine (read-only FTS5 BM25, mode=ro, 4MB cache, 64MB mmap). IDF-weighted title coverage, abbreviation qualifiers, comparison answers, follow-up context (kv_state last_topic:<chat>), confidence+coverage thresholds, common-word guard, composer (definition/key points/example/source+licence).
- scripts/build_knowledge_pack.py: resumable, dedup by hash, license-aware (skips unlicensed), tier budgets core150MB/extended400MB, atomic output + .bak, SHA256 file, --dry-run plan, adapters seed/jsonl/wikipedia-xml, resumable download with >500MB refusal (--yes-large). Wikipedia/OpenStax/etc adapters are UNTESTED against real dumps (no network).
- data/seed_knowledge/seed_core.json: 62 original CC0 articles (CS, programming, maths, science) -> 0.14 MB pack. This is a SEED, not the large pack the owner wants.
- FINDING: existing data/aria_open_knowledge.sqlite3 (215 docs) = BBC news RSS items, license 'unknown'. Not knowledge, not redistributable; excluded. Legacy KnowledgeHub (brain/knowledge/knowledge_hub.py) stays for news/cache; pack is authoritative for Q&A. Do not delete (callers not proven).
- Eval (scripts/knowledge_eval.py): tuned set tests/knowledge_eval.json 109 cases = 100% (OPTIMISTIC: author wrote seed+questions and tuned on them). HELD-OUT tests/knowledge_eval_heldout.json 26 cases = 73.1% (13/20 answerable), out-of-scope 100% refused (no fabricated answers). Misses are lexical paraphrase gaps ("how do plants make food from sunlight"). Do NOT tune to held-out. p50 0.3 ms, p95 ~1 ms.
- Real-corpus work remaining (owner must run on PC): build Simple English Wikipedia etc. per docs/JARVIS_KNOWLEDGE_BUILD.md (to write), upload release asset.

## Render deployment artifacts DONE (commits: telegram setup, delivery, render)
- core/telegram_setup.py: auto setWebhook (bounded retries, 429 retry_after, token redacted), derived HMAC secret enforced only when RENDER_EXTERNAL_URL set, polling mode replays updates into the same /telegram-webhook route, JARVIS_OWNER_IDS alias (first id = owner), TELEGRAM_BOT_TOKEN alias.
- /ready now has per-component status (ok/disabled: reason/failed: reason) incl. memory_persistence warning on Render.
- brain/telegram/delivery.py = authoritative sender (split, plain retry on parse error, 429, bounded retries, never empty, typing). main.py final-reply path routed through it. ~19 other direct sendMessage calls in main.py (status/approval/dev flows) NOT migrated yet (listed as legacy).
- requirements.txt pinned+lean (no torch/chromadb/sentence-transformers/rapidocr/edge-tts); requirements-optional.txt; requirements-dev.txt. pymupdf 2.2 pulls onnxruntime (78MB disk, not imported at runtime).
- Dockerfile (python:3.12-slim, non-root, 1 worker, pack fetch with seed fallback), .dockerignore, render.yaml (free, /health, secrets sync:false), scripts/fetch_knowledge_pack.py, set_webhook.py, doctor.py. BUG FOUND+FIXED by test: builder failed when output dir missing (fallback path).
- DOCKER NOT AVAILABLE in sandbox: `docker build` UNVERIFIED. Equivalent steps verified in fresh venv.
- FRESH VENV (requirements-dev only): 641 passed; smoke 10/10.
- REAL PROCESS BENCH (empty env, seed pack): first /health 1.07 s; idle RSS 150 MB, peak 150 MB; /health 2 ms; /ready 200 with honest component list.

## Next
1) LLM gate audit (rule 2): where does the cognitive core call Groq/Gemini/etc? 2) snippet helper 4.6; 3) memory commands (Phase 5) on the single MemoryEngine; 4) tools/approval gate (Phase 6), 5) docs: DEPLOY_RENDER_FREE, KNOWLEDGE_BUILD, RENDER_FIT_ANALYSIS, KNOWLEDGE_STATUS, LICENSES, GOOGLE_GITHUB_SETUP; 6) CI, Android(BLOCKED likely), hardening (rate limit), FINAL_STATUS, release zips.

## SESSION 3 (prompt v3: R0-R12) - checkpoint
- R0 recovered: tree clean, branch jarvis-rewrite, last commit 0520934 (LLM gate). No 'cache-budget' code existed (LLMRouter._cache unbounded) => R2 is the next unfinished task.
- LLM gate DONE (core/llm_gate.py): strict default, JARVIS_LLM_DAILY_BUDGET (default 50 when enabled), persisted in kv_state, applied in LLMRouter.chat (after cache lookup), vision_engine, audio_engine (clients not even created in strict mode). tests/test_llm_gate.py (10).
- R1 GATE: 651 passed + 1 new; smoke 10/10; empty-env uvicorn: /ready 200, idle RSS 146 MB, warm start 1.3 s, cold no-bytecode 2.0 s (this CPU; assume ~10x slower on 0.1 CPU => 13-20 s, at/over the <15 s target: RISK). Docker unavailable => build UNVERIFIED.
- Dockerfile fixed: removed PYTHONDONTWRITEBYTECODE, added compileall at build (cold starts).
- Remaining LLM call sites NOT gated (flag, not yet proven reachable): brain/document_index.py (has strict refs), code_generation_router (strict refs), integrations/nvidia_nim (strict refs), interfaces/telegram_bot.py (0 importers = LEGACY).

## R2 DONE (profiles + budgets)
- core/profile.py: JARVIS_PROFILE=render-free|local-full (auto render-free on RENDER/RENDER_EXTERNAL_URL; invalid -> auto). render-free forces webhook mode + no vector (config enforcement). require_local_full() gives honest refusals; features() table with reasons shown in /status.
- core/cache_budget.py: ByteBudgetCache (LRU by bytes, entry cap, TTL, oversize rejection, registry, shrink) + MemoryGuard (soft 380/hard 450 MB; shrink 25% / drop all; rate-limited; called at webhook entry). Used by: LLMRouter answer cache (JARVIS_CACHE_LLM_KB=2048 default), retrieval cache (JARVIS_CACHE_RETRIEVAL_KB=1024, ttl 600s, negative results cached). OAuth/session cache: not built yet (R7) - must use ByteBudgetCache.
- Tests: tests/test_cache_budget_and_profile.py (18), memory budget enforced in tests/test_render_footprint.py (idle<250, peak<400).
- Totals: 671 tests; smoke 10/10.

## R3 (knowledge acquisition) - part 1+2 DONE
- scripts/knowledge_policy.py: licence allowlist/denylist (NC/ND/unknown/varies rejected), normalize_license, decisions for ALL 21 registry sources (11 INGEST_CANDIDATE, 3 METADATA_ONLY, 5 CATALOGUE_ONLY, 2 DENIED: who (NC), rss_feeds). All verified=False (owner must re-check live terms; not legal advice). classify_domain -> taxonomy ids.
- builder (scripts/build_knowledge_pack.py) schema v2: provenance (source_id,url,license text + license_id,attribution,retrieved,hash,trust_tier,simhash,etag,last_modified,fetch_state), licence enforcement at build, exact+near-dup (simhash LSH), polite HTTP adapter (robots.txt, rate limit, conditional GET, --update carries over unchanged pages), --policy-report, JARVIS_SEED_DIR. BUG FOUND+FIXED: `tier` shadowing wrote meta.tier='2'.
- engine: domain hints use taxonomy ids (renaming domains had silently dropped the domain boost: caught by eval).
- seed pack now 120 docs (62 core + 58 extended), original CC0 text, 19 taxonomy domains. NOT the large real-corpus pack: no network to dumps in sandbox; builder adapters for Wikipedia/OpenStax/etc untested on real dumps.
- Eval tests/knowledge_eval.json: 196 cases (155 answerable + 41 out-of-scope) = 95.9% (188/196), out-of-scope 100% (no fabricated answers). BEFORE (core-only pack, same eval) saved in tests/knowledge_eval_baseline.json. Optimistic: cases written beside the seed docs. HELD-OUT 26 cases: 69.2% (was 73.1% at 62 docs), 0 false answers. p50 0.2-0.5 ms, p95 ~1.5 ms.
- Remaining R3: medical safety framing, confidence label in answers, docs (KNOWLEDGE_BUILD, KNOWLEDGE_STATUS, LICENSES_AND_ATTRIBUTIONS).

## R3 DONE (knowledge acquisition) - gate: eval + benchmark recorded, unknown -> honest fallback
- brain/telegram/safety.py: urgent-symptom guidance (no diagnosis), crisis response (supportive, honest AI, NO invented numbers; JARVIS_HELPLINE_INFO / JARVIS_EMERGENCY_NUMBER owner-config only), dosing refusal, medical footer on medicine_health answers. Router order: commands -> emergency/crisis/dosing -> math -> recall -> knowledge. (R5 crisis handling is therefore ALREADY implemented; tone detection etc. still pending.)
- Answers show 'Confidence: high|good|moderate' + Source line (title, source, licence, url).
- scripts/export_attributions.py generates LICENSES_AND_ATTRIBUTIONS.md from the pack. docs/JARVIS_KNOWLEDGE_BUILD.md + JARVIS_KNOWLEDGE_STATUS.md written with measured numbers. Verified catalogue counts: taxonomy 20 domains/43 subjects/378 topics; core_topics 787 titles.
- Tests: 726 passed; smoke 10/10. Eval 188/196 (95.9%, optimistic), held-out 18/26 (69.2%), 0 false answers.
- NOT DONE in R3: real corpus build (needs owner's PC/network); medicine_health + culture_society have no content.
## Next: R4 memory with user control

## R4 BUILT (commit 'feat(memory)')
- UserMemory (brain/memory/user_memory.py) = authoritative user memory on the Mongo-style doc API (local SQLite shim or real Motor). Namespaces: memory_items / external_info / conversations / knowledge pack. /memory list|forget|forget all|correct|export; explicit remember saves; inferred facts proposed (yes/no, 10-min expiry); sensitive filter (secrets never stored, sensitive only after confirm); JARVIS_MEMORY_KEY Fernet encryption (core/crypto.py, fails closed). Legacy MemoryEngine silent auto-extraction GATED OFF (JARVIS_LEGACY_AUTO_MEMORY=0 default). Secrets typed in chat are withheld from conversation history.
- Docs: MASTER_PLAN.md and UNTESTED.md created. Fast checks green; existing suite 726 passed.

## R5 BUILT
- brain/telegram/dialogue.py, tutor.py; route() pipeline: commands(/memory,/level,/quiz stop) -> urgent/crisis -> active quiz -> memory -> level -> dosing -> tone/study -> math (+follow-ups via last_math kv) -> recall -> knowledge(level) -> proposal -> tone-only support. Fast checks green; existing suite 726 passed.

## X0/R6 unit 1 (reordered: governance primitives first because the approval gate and task runner depend on them)
- core/governance.py + scripts/fast_checks.py (3 fast checks in one command).
- R6 unit 2: approval gate + callback_query webhook branch + governance slash commands (kill switch persistent). /stop still audits legacy 'stop' row.
- X1 unit 1: tool registry + runner + 3 read-only built-ins; runner is the only execution path (policy -> approval -> timeout -> audit).
- R6 BUILT: tasks persisted in kv_state (local SQLite; external-DB gap remains). Planner is rule-based; Planner/TaskPlanner/AgentCoordinator are NOT wired yet (X2 will route through them).
- R7 unit 1: OAuth framework. GitHub uses a GitHub App user-token flow (classic OAuth scopes can write); read-only fine-grained token (GITHUB_READONLY_TOKEN) also supported. Env names: GOOGLE_OAUTH_CLIENT_ID/SECRET, GITHUB_OAUTH_CLIENT_ID/SECRET, JARVIS_TOKEN_KEY, JARVIS_PUBLIC_URL.
- R7 BUILT. Gmail bodies never persisted; no persistence opt-in feature exists (documented honestly). docs/GOOGLE_GITHUB_SETUP.md written.
- R8a: reminders + idempotent cron tick. BUG caught pre-commit: auth middleware blocked /internal/cron/tick and would have blocked OAuth callbacks; both now self-authenticated public paths.
- R8 BUILT. Briefing is delivered on the first tick after its time (tick interval = granularity). Triggers stay paused at L1 by design (X0).
- R9 BUILT (sandbox verified by hand; unshare available in the dev container, absent hosts refuse unless JARVIS_SANDBOX_ALLOW_NO_NETWORK_ISOLATION=1).
- R10 BUILT. Hard refusals run in route() before knowledge; osint tool registered as osint.cve.
- R11 BUILT. Android: BACKEND_URL via env JARVIS_BACKEND_URL (default = old URL). BLOCKED BY CONFIGURATION for assembleDebug.
- Oracle compat BUILT; X0 doc written. Remember: filter command output (app logs are huge).
- X1 BUILT (see PARTIAL list in MASTER_PLAN).
- X2 BUILT. Approved plan => owner's yes for read/low steps (TaskRunner plan_approved).
- X3 BUILT.
- SNAPSHOT: X4 built. TODO: DEVICE_HUB.md, X5 job queue, X6 learning, Q (critical tests, final docs, verified zip).
