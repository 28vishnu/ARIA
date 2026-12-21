"""Import-compatibility test: every legacy root-level module must remain importable."""
import importlib
import pytest

LEGACY_ROOT_MODULES = [
    "memory_engine",
    "reasoner",
    "reasoning_engine",
    "personality_engine",
    "planner",
    "knowledge_engine",
    "learning_engine",
    "profile_engine",
    "reflection_engine",
    "relationship_engine",
    "conversation_manager",
    "tool_manager",
    "agents",
    "workers",
]


@pytest.mark.parametrize("module_name", LEGACY_ROOT_MODULES)
def test_legacy_root_module_importable(module_name: str):
    # KI-013 resolved (Phase 5): brain.knowledge.embedder imports chromadb lazily, so `agents` imports without it.
    mod = importlib.import_module(module_name)
    assert mod is not None
