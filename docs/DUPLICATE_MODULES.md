# Duplicate & Legacy Root Modules Audit

Date: 2026-12-19 (Phase 2)  
Method: Scanned all 609 `.py` files with regex import matching (`^from <name>|import <name>`) and inspected each root module's public symbols directly.

> [!NOTE]
> **Why no root modules were blindly shimmed:** On source inspection, none of the root-level modules are drop-in identical supersets of their `brain/` or `personality/` counterparts — they have different class names, constructor signatures, or helper functions. Per Phase 2 rules ("If unsure, leave it and document why. Do NOT delete"), all 15 root modules are **retained intact** as legacy modules until callers/tests are migrated in later phases.

| Root Module | Lines | Public Symbol(s) | Canonical Counterpart | Non-Test Importers | Test Importers | Risk | Action Taken (Phase 2) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `memory_engine.py` | 149 | Legacy `DocumentIntelligence` helper | `brain/memory/memory_engine.py` & `brain/memory/jarvis_memory_system.py` | 0 | 0 | Low (unused) | Left intact; documented as LEGACY |
| `reasoner.py` | 47 | `async def reason(...)` | `brain/reasoning/reasoning_engine.py` | 0 | 0 | Low (different API; hardcoded name) | Left intact; documented as LEGACY |
| `reasoning_engine.py` | 33 | `CrossDocumentReasoner` | `brain/reasoning/reasoning_engine.py` | 0 | 0 | Medium (different class name/purpose) | Left intact; documented as LEGACY |
| `personality.py` | 27 | `BASE_PERSONALITY`, `assemble_system_prompt` | `personality/` package (shadows this file!) | 0 (package shadows file) | 0 | High confusion (shadowed by `personality/`) | Left intact; note package shadowing |
| `personality_engine.py` | 31 | `PersonalityEngine` | `personality/engine.py` | 0 | 0 | Low (different signature) | Left intact; documented as LEGACY |
| `planner.py` | 86 | Legacy planner | `brain/planning/`, `brain/planner/` | 0 | `tests/test_final_reliability_fixes.py` | High (imported by test) | Left intact; kept for test compat |
| `knowledge_engine.py` | 68 | `KnowledgeEngine` | `brain/knowledge/knowledge_manager.py` | 0 | 0 | Low (different constructor) | Left intact; documented as LEGACY |
| `learning_engine.py` | 34 | `LearningEngine(mongo_db, llm_router)` | `brain/knowledge/learning_engine.py` | 0 | 0 | Low (different constructor) | Left intact; documented as LEGACY |
| `profile_engine.py` | 35 | `ProfileEngine(db)` | Profile/memory in `brain/memory/` | 0 | 0 | Low (hardcoded default profile) | Left intact; documented as LEGACY |
| `reflection_engine.py` | 29 | `ReflectionEngine(chats_col, media_col)` | `brain/self_reflection/self_reflection.py` | 0 | 0 | Low (different API) | Left intact; documented as LEGACY |
| `relationship_engine.py` | 36 | `RelationshipEngine(mongo_db)` | Proactive/context in `autonomy/` | 0 | 0 | Low (unused) | Left intact; documented as LEGACY |
| `conversation_manager.py` | 33 | `ConversationManager(chats_collection)` | `brain/conversation/conversation_manager.py` | 0 | 0 | Low (different constructor) | Left intact; documented as LEGACY |
| `tool_manager.py` | 184 | Legacy `ToolManager` | `brain/tools/tool_manager.py` | 0 | `tests/test_aria_core.py`, `tests/test_tool_manager.py` | High (imported by 2 tests) | Left intact; kept for test compat |
| `agents.py` | 84 | `SpecialistAgentManager` | `brain/agents/agent_manager.py` | 0 | 0 | Low (different API) | Left intact; documented as LEGACY |
| `workers.py` | 160 | `BackgroundWorkers` | `autonomy/scheduler.py` & `integrations/briefing_*.py` | 0 | 0 | Low (hardcoded user data) | Left intact; documented in `BACKGROUND_JOBS.md` |

## Notes on Package Shadowing
- `personality.py` sits at repo root alongside the `personality/` directory. In Python, any `import personality` or `from personality.x import ...` resolves to the **`personality/` package**, never the root `personality.py` file.
