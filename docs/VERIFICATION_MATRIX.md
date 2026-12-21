# Feature Verification Matrix

Rule: A cell is marked **Yes** under **Runtime-verified** ONLY if personally executed in this session with the command shown in the Evidence column. Default is **No**.

Environment: Windows (`win32`), Python `3.13.5`, `.venv` with `requirements-dev.txt` (no API keys, no MongoDB, no Telegram token, no Android SDK, no Docker).  
Commands run:
- `pytest`: `.venv\Scripts\python.exe -m pytest -q` → `28 failed, 697 passed, 1 skipped, 10 warnings in 146.00s`
- `uvicorn`: `.venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 18080` → `GET /health` HTTP 200, `GET /ready` HTTP 200

| Feature | Implemented | Unit-tested | Integration-tested | Runtime-verified | Blocked-by | Evidence |
| --- | --- | --- | --- | --- | --- | --- |
| App startup (`/health`, `/ready`) | Yes | Yes | Yes | **Yes** | — | `uvicorn main:app` probed: `/health` 200 `{"live":true}`, `/ready` 200 `{"ready":true,"missing_required_services":[]}` |
| Chat (local / no-LLM pipeline) | Yes | Yes | Yes | No | Live LLM off by default (`ARIA_STRICT_NO_LLM=1`) | `tests/characterization/test_e2e_reply_characterization.py` passed in pytest; live `/chat` HTTP call not separately run |
| Telegram bot / webhook | Yes | Yes | No | No | `TELEGRAM_TOKEN`, `ALLOWED_TELEGRAM_USER_ID` | `/ready` reports `telegram: "disabled: no bot token configured"`; webhook unit tests passed |
| Memory (SQLite local) | Yes | Yes | Yes | **Yes** (init/readiness) | — | `/ready` reports `sqlite_store: "ok"`, `memory_engine: "ok"`; `test_sqlite_store.py` passed |
| Memory (MongoDB `aria_db`) | Yes | No | No | No | `MONGODB_URI` | `/ready` reports `mongodb_reachable: false` |
| Memory (ChromaDB vectors) | Yes | No | No | No | `JARVIS_ENABLE_VECTOR=0`, `chromadb` optional | `/ready` reports `vector_search: "disabled: JARVIS_ENABLE_VECTOR=0"` |
| Knowledge pack (SQLite FTS5) | Yes | Partial | No | No | Pack not built/fetched; 2 Windows `[WinError 32]` test failures | `/ready` reports `knowledge_pack: "disabled: pack file not found"`; `test_fetch_rejects_garbage_file` & `test_update_only_refetches_changed_pages` failed on Windows |
| LLM — Mistral | Yes | Yes (mocked) | No | No | `MISTRAL_API_KEY`, `JARVIS_LLM_MODE=off` | `brain/llm/router_v2.py` + `config/llm_routing.json`; `test_phase4_llm_and_brain.py` (14 passed, 1 skipped) mocked pass (live UNVERIFIED) |
| LLM — Groq | Yes | Yes (mocked) | No | No | `GROQ_API_KEY`, `JARVIS_LLM_MODE=off` | `brain/llm/router_v2.py` + `config/llm_routing.json`; `test_phase4_llm_and_brain.py` mocked pass + budget persistence/coalescing/alerts (live UNVERIFIED) |
| LLM — Gemini | Yes | Yes (mocked) | No | No | `GEMINI_API_KEY`, `JARVIS_LLM_MODE=off` | `brain/llm/router_v2.py` + `CodeGenerationRouter` mocked pass in `test_phase4_llm_and_brain.py` (live UNVERIFIED) |
| LLM — OpenRouter | Yes | Yes (mocked) | No | No | `OPENROUTER_API_KEY`, `JARVIS_LLM_MODE=off` | `brain/llm/router_v2.py` mocked pass in `test_phase4_llm_and_brain.py` (live UNVERIFIED) |
| LLM — NVIDIA NIM | Yes (shared `RouterV2`) | Yes (mocked) | No | No | `NVIDIA_API_KEY`, `ARIA_ALLOW_CLOUD_LLM`, `JARVIS_LLM_MODE=off` | `integrations/nvidia_nim.py` reuses app `llm_router.v2`; `test_nvidia_nim.py` (9 passed) + `test_phase4_llm_and_brain.py` (live UNVERIFIED) |
| LLM — Ollama (local) | Yes | Yes (mocked) | No | No | `OLLAMA_BASE_URL` / local Ollama server not present | `brain/llm/router_v2.py` + `CodeGenerationRouter` (`local_only` mode tested with mock HTTP; live UNVERIFIED) |
| Web research / search (Tavily/etc.) | Yes | Yes (mocked) | No | No | `TAVILY_API_KEY`, `JARVIS_ENABLE_WEB=0` | `/ready` reports `web_lookups: "disabled: JARVIS_ENABLE_WEB=0"` |
| STT (speech-to-text) | Partial (stub + Android) | No | No | No | `multimodal/voice/stt.py` is abstract stub; no audio device | `multimodal/voice/stt.py` (20 lines) |
| TTS (text-to-speech) | Partial (`edge-tts` optional) | No | No | No | `edge-tts` not in `requirements.txt` (in `requirements-optional.txt`) | `voice_engine.py:2` imports `edge_tts` |
| Vision / image OCR | Partial | No | No | No | `rapidocr-onnxruntime` optional; no vision LLM | `multimodal/image/analyzer.py` |
| Document analysis (PDF/DOCX/etc.) | Yes | Yes | No | No | — | `brain/documents/`, `api/upload.py`; unit tests passed |
| Coding agent (`brain/development/`) | Yes | Yes | No | No | No Docker/OS sandbox; live LLM off | `brain/development/`; unit tests passed |
| GitHub integration | Yes | Yes (mocked) | No | No | `GITHUB_TOKEN`, `GITHUB_WEBHOOK_SECRET` | `integrations/github_webhook.py`, `github_account_actions.py` |
| Google integrations (Gmail/Cal/Drive) | Yes | Yes (mocked) | No | No | Google OAuth credentials | `integrations/gmail_readonly.py`, `google_calendar_readonly.py`, `google_drive_readonly.py` |
| Scheduler / reminders / briefings | Yes | Partial (25 Windows fails) | No | **Yes** (loop running) | 25 `[WinError 32]` SQLite handle leaks on Windows; non-durable callbacks | `/ready` reports `scheduler_running: true`, `durable_job_queue_available: false` |
| Android app (`com.aria.assistant`) | Yes (WebView shell) | No | No | No | No Android SDK/Gradle/signing keystore | `android/` inspected; build **UNVERIFIED** |
| Windows desktop app | No | No | No | No | Not built (planned Phase 8) | No directory in repo |
| Standalone web app | No | No | No | No | Not built (planned Phase 7) | Only `android/app/src/main/assets/index.html` exists |
| Notifications | Partial | Partial | No | No | Alert tests failed on Windows `[WinError 32]`; no live push target | `integrations/alert_manager.py`, `AriaNotificationJobService.java` |
| Auth & permissions | Yes | Yes | Yes | No | Live MongoDB revocation untested | `test_phase3_security.py` + `test_auth_characterization.py` (5 passed) + `tests/security/test_phase3_hardening.py` (14 passed: all 52 route-snapshot protected routes, per-device revocation, rotation, lockout, approval expiry/args_hash, weak-secret refusal, redaction) |
| Backups & object store | Yes | Yes | Yes (SQLite Mongo-compat) | No | Live MongoDB Atlas & live S3 bucket untested | `storage/object_store.py`, `scripts/backup_restore.py`, `tests/persistence/test_persistence_and_backup.py` (4 passed: local & mocked S3 object store, `/ready` persistence gate, `backup -> wipe -> restore` round-trip) |

## Phase 5 additions (2026-12-20)

Environment: Linux, Python `3.12.3`, fresh venv from `requirements-dev.txt`; no API keys, MongoDB, Chroma, Telegram token, or network search. Baseline before changes: `777 passed, 2 skipped`. After: `819 passed, 1 skipped, 0 failed` (`python -m pytest -q`). Focused: `tests/test_phase5_memory_knowledge_research.py` = `40 passed`.

| Feature | Implemented | Unit-tested | Integration-tested | Runtime-verified | Blocked-by | Evidence |
| --- | --- | --- | --- | --- | --- | --- |
| Typed memory (SQLite, restart-persistent, dedup, TTL) | Yes | Yes | Yes (REST + Telegram cmds) | Local only | Mongo mirror path untested | `test_typed_memory_persists_across_instances_and_dedups`, `test_ttl_expiry_and_idempotent_consolidation`, `test_api_typed_memory_roundtrip` |
| Memory view/edit/forget/export, idempotent consolidation + summarization | Yes | Yes | Yes | Local only | - | `test_edit_forget_export_view`, `test_conversation_summary_is_idempotent`, `test_telegram_typed_commands` |
| Contextual retrieval with provenance | Yes (lexical IDF + context + recency) | Yes | No | Local only | Semantic/vector recall needs `chromadb` + `JARVIS_ENABLE_VECTOR=1` (UNVERIFIED) | `test_recall_with_provenance_and_context` |
| Knowledge graph link | Yes (`KnowledgeGraph.add_fact`) | Yes | No | Local only | Mongo persistence of graph untested | `test_knowledge_graph_integration` |
| Source ingestion: content-hash dedup, licence gate, resume | Yes (pre-existing builder, now abort-safe) | Yes | Yes | Local only | Real dumps / live sources untested | `test_ingestion_dedupes_skips_unlicensed_and_writes_manifest`, `test_ingestion_is_resumable` |
| Pack manifest + checksum verification | Yes | Yes | Yes | Local only | `KNOWLEDGE_PACK_URL` download untested (no network) | `test_ingestion_dedupes_skips_unlicensed_and_writes_manifest` (tamper -> `sha256_mismatch`) |
| `/knowledge/status` truthful readiness | Yes | Yes | Yes (auth-gated route) | Local only | Production-size pack not available here | `test_knowledge_status_is_truthful`, `test_readiness_states`, `test_phase5_memory_and_research_routes_require_owner_auth` |
| Safe web fetch (SSRF, redirects, size, content-type, injection) | Yes | Yes (mock transport) | No | No | DNS-rebinding between check and connect not pinned (residual risk); no live web | `test_ssrf_blocks`, `test_fetch_*` |
| Web research with citations + labels | Yes | Yes (mocked search/LLM) | Yes (REST) | No | `JARVIS_ENABLE_WEB=0` default, `TAVILY_API_KEY`, live search UNVERIFIED | `test_research_cites_and_labels`, `test_research_no_evidence_says_dont_know` |
| Unsupported-claim detection / answer verification | Yes (deterministic lexical support) | Yes | Yes (`ResponseVerifier`) | No | Lexical support is not proof of truth | `tests/test_phase5_memory_knowledge_research.py` claim tests, `test_response_verifier_flags_unsupported_statements` |

## Phase 6 additions (2026-12-21)

Environment: Linux, Python `3.12.3`; no Telegram token, Gmail, MongoDB, network. Before: `819 passed, 1 skipped`. After: `852 passed, 1 skipped, 0 failed` (`python -m pytest -q`). Focused: `tests/test_phase6_events.py` = `32 passed`.

| Feature | Implemented | Unit-tested | Integration-tested | Runtime-verified | Blocked-by | Evidence |
| --- | --- | --- | --- | --- | --- | --- |
| Event ingest, validation, sanitising, priority, ingest rate limit | Yes | Yes | Yes (REST) | Local only | - | `test_ingest_validation_and_sanitising`, `test_untrusted_cannot_claim_critical`, `test_ingest_rate_limit` |
| Deduplication (window, counts, reopen) | Yes | Yes | Yes (webhook) | Local only | Mongo concurrency (claim is insert-then-check) untested | `test_dedupe_window_and_counts`, `test_signed_webhook_becomes_deduplicated_event_and_notifies_once` |
| Owner rules (match, cooldown, enable, audit) | Yes | Yes | Yes (REST, Telegram) | Local only | - | `test_rule_validation_and_matching`, `test_rule_cooldown`, `test_events_api_roundtrip` |
| Notification gates: quiet hours, hourly budget, kill switch (defer, never drop) | Yes (reuses governance) | Yes | Yes (tick) | Local only | Real Telegram delivery UNVERIFIED | `test_quiet_hours_defer_not_drop`, `test_rate_limit_defers`, `test_kill_switch_stops_everything` |
| Digest + proactive insights | Yes | Yes | Yes (tick) | Local only | - | `test_digest_flush_threshold_and_age`, `test_insight_for_repeated_events` |
| Tool actions + owner approval (single-use, owner-only) | Yes (reuses `run_tool`/`ApprovalGate`) | Yes | Yes | Local only | Telegram button round-trip UNVERIFIED | `test_tool_rule_needs_approval_at_L1_then_runs_after_owner_approves`, `test_non_owner_cannot_approve_and_denial_cancels`, `test_tool_rule_runs_autonomously_at_L2_read_only` |
| Background lifecycle: retries/backoff, dead-letter, lease recovery, prune | Yes | Yes | Yes | Local only | Real process-kill recovery simulated by expired lease only | `test_failed_delivery_backs_off_then_dead_letters_with_insight`, `test_stale_processing_event_is_recovered`, `test_monitor_stale_lease_recovered`, `test_prune_old_events` |
| File monitor (authorized roots, metadata only, symlink escape ignored) | Yes (polling) | Yes | Yes | Local only | Not an OS file-watcher; granularity = monitor interval | `test_file_monitor_authorization`, `test_file_monitor_detects_changes_and_ignores_symlink_escape` |
| Application monitor (public URL health, down/recovered) | Yes | Yes (fake fetcher) | No | No | Live HTTP untested | `test_app_monitor_down_and_recovery_and_ssrf` |
| Email monitor (autonomy-gated, privacy-aware, no approval spam) | Yes | Yes (fake gmail tool) | No | No | Live Gmail UNVERIFIED | `test_email_monitor_paused_at_L1_without_approval_spam_then_runs_at_L2`, `test_email_monitor_respects_privacy_off` |
| Monitor failure handling (backoff, auto-disable + event) | Yes | Yes | No | Local only | - | `test_monitor_failure_backoff_disable_and_event` |
| Engine inside existing cron tick | Yes | Yes | Yes | Local only | Render sleep/wake + external cron timing UNVERIFIED | `test_engine_jobs_run_inside_the_existing_tick` |
| Owner-only API / commands | Yes | Yes | Yes | Local only | - | `test_phase6_event_routes_require_owner_auth`, `test_phase6_routes_are_owner_protected`, `test_telegram_event_commands` |

