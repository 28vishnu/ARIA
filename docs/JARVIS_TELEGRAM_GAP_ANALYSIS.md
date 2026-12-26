# Telegram Gap Analysis vs plan (Phase 3)
| Plan item | Current | Gap |
|---|---|---|
| Secret check | present, only when env set | fine; test needed |
| Owner check, dedup (claim_telegram_update) | present | confirm storage backend without Mongo (NOT VERIFIED) |
| Fast 200 + background | present | ok |
| Polling mode | none found (not searched exhaustively) | add |
| /ready green without Mongo | 503 | memory_engine must have SQLite impl |
| Ordered router (commands->math->memory->knowledge) | routing lives inside 7682-line cognitive_core.process | needs characterization tests before touching |
| Deterministic math (sympy) | not verified | likely missing |
| Delivery: 4096 split, retries, 429 | split_telegram_text exists (brain/telegram/safe_formatting.py) | retries/429 NOT VERIFIED |
| Conversation persistence in SQLite | only via Mongo MemoryEngine | gap |
