# JARVIS Runtime Flow (from code)
## Startup
main.py `lifespan` (L384) -> core.bootstrap.bootstrap_application() -> ServiceRegistry (registry.register(...)).
MongoDB only if config.mongodb_uri set (core/bootstrap.py L211); else log "MongoDB disabled" (L254).
MemoryEngine (brain/memory/memory_engine.py) is constructed only with Mongo (bootstrap L225); without it
MemoryConversationManager is "disabled because MemoryEngine is unavailable".
Then core.phase7_runtime.initialize_phase7_runtime; durable Mongo job queue only if available (main.py L394).
## Telegram message end-to-end
POST /telegram-webhook (main.py L1685): X-Telegram-Bot-Api-Secret-Token compared with hmac.compare_digest ONLY if
TELEGRAM_WEBHOOK_SECRET set -> parse JSON -> validation -> owner check -> claim_telegram_update (L284, dedup)
-> background task process_telegram_update (L2437): voice transcription, master approval/architecture/requirement/
development commands, then document/media handling, then build_request_context (L789) ->
brain.core.cognitive_core CognitiveCore.process (brain/core/cognitive_core.py L5496) called at main.py L987;
knowledge via cognitive_core._is_local_knowledge_instruction (main.py L918) and brain/knowledge/knowledge_hub.py.
Replies via http_client.post to Telegram; text split with brain.telegram.safe_formatting.split_telegram_text.
## Knowledge retrieval: brain/knowledge/knowledge_hub.py (SQLite, FTS5 table documents_fts) - ranking details NOT VERIFIED.
## Agent/action execution: brain/development/* Telegram approval interface; actions/ - NOT traced end to end.
## Shutdown: lifespan after yield: background_manager.shutdown, phase7_runtime.shutdown, scheduler.shutdown,
http_client.aclose, mongo_client.close (main.py L440-L500).
