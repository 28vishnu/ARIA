# Roadmap (P0 first)
P0-1 Fix /ready 503: SQLite-backed memory behind the existing MemoryEngine interface (brain/memory/memory_engine.py).
P0-2 Fix FinalAutonomousEngineer: drop/accept 'persistent_runtime' in AuthoritativeEngineeringOrchestrator call site.
P0-3 core/configuration.py typed settings (+JARVIS_USE_MONGO, JARVIS_DB_PATH, JARVIS_TELEGRAM_MODE).
P0-4 characterization tests (Phase 2) BEFORE refactor. P0-5 split requirements. Then Phases 3-10 as specified.
Risk: cognitive_core.py (7682 lines) and bootstrap.py (2759 lines) are monoliths; change via thin shims only.
