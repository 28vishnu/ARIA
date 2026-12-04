# Duplicates and Dead Code
Method: for each root-level module, grep non-test importers (`^from|import <name>`).
| Root module | Authoritative counterpart | Non-test importers of root copy |
|---|---|---|
| memory_engine.py (actually a DocumentIntelligence class) | brain/memory/memory_engine.py (used by core/bootstrap.py L17) | 0 |
| conversation_manager.py | brain/conversation/conversation_manager.py | 0 |
| learning_engine.py | brain/knowledge/learning_engine.py | 0 |
| reasoning_engine.py | brain/reasoning/reasoning_engine.py | 0 |
| tool_manager.py | brain/tools/tool_manager.py | 0 |
| planner.py | brain/planning/planner.py, brain/planner/planner.py, brain/planner.py (3 copies) | 0 |
| knowledge_engine.py, reasoner.py, personality.py, personality_engine.py, agents.py | none checked yet | 0 |
Tests import root copies in: tests/test_final_reliability_fixes.py, tests/test_aria_core.py, tests/test_tool_manager.py.
=> Mark LEGACY; do not delete until those tests are re-pointed (rule: delete only after proof).
Other duplicates: requirements.txt lists motor twice. FinalAutonomousEngineer path has legacy compat shims (Phase1 logs).
Not yet analysed: duplicate knowledge engines inside brain/knowledge (36 files), second memory systems inside brain/ (NOT VERIFIED).
