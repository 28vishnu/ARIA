import asyncio
import importlib

import pytest

from core import llm_gate
from core.configuration import load_config


def run(c):
    return asyncio.run(c)


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    for n in ("ARIA_STRICT_NO_LLM", "JARVIS_LLM_DAILY_BUDGET", "GROQ_API_KEY", "GEMINI_API_KEY",
              "OPENROUTER_API_KEY", "MISTRAL_API_KEY"):
        monkeypatch.delenv(n, raising=False)
    llm_gate.USAGE.reset()
    llm_gate.USAGE._store = None
    yield
    llm_gate.USAGE.reset()
    llm_gate.USAGE._store = None


def test_default_is_strict_and_blocks():
    assert llm_gate.strict() is True
    assert llm_gate.try_consume("chat") is False
    assert llm_gate.USAGE.used_today() == 0
    assert "disabled" in llm_gate.status_line()


def test_budget_counts_and_exhausts(monkeypatch):
    monkeypatch.setenv("ARIA_STRICT_NO_LLM", "0")
    monkeypatch.setenv("JARVIS_LLM_DAILY_BUDGET", "2")
    assert [llm_gate.try_consume() for _ in range(4)] == [True, True, False, False]
    assert llm_gate.status_line() == "enabled, budget 2/2 calls today"


def test_zero_budget_and_bad_budget(monkeypatch):
    monkeypatch.setenv("ARIA_STRICT_NO_LLM", "0")
    monkeypatch.setenv("JARVIS_LLM_DAILY_BUDGET", "0")
    assert llm_gate.try_consume() is False
    monkeypatch.setenv("JARVIS_LLM_DAILY_BUDGET", "lots")
    assert llm_gate.daily_budget() == llm_gate.DEFAULT_BUDGET


def test_day_rollover_resets(monkeypatch):
    monkeypatch.setenv("ARIA_STRICT_NO_LLM", "0")
    monkeypatch.setenv("JARVIS_LLM_DAILY_BUDGET", "1")
    assert llm_gate.try_consume() and not llm_gate.try_consume()
    llm_gate.USAGE._day = "1999-01-01"
    assert llm_gate.try_consume() is True


def test_usage_survives_restart_via_store(tmp_path, monkeypatch):
    from storage.sqlite_store import SqliteStore
    monkeypatch.setenv("ARIA_STRICT_NO_LLM", "0")
    monkeypatch.setenv("JARVIS_LLM_DAILY_BUDGET", "3")
    st = SqliteStore(tmp_path / "u.db")
    llm_gate.USAGE.set_store(st)
    llm_gate.try_consume(); llm_gate.try_consume()
    llm_gate.USAGE.reset()                         # simulate process restart
    llm_gate.USAGE.set_store(SqliteStore(tmp_path / "u.db"))
    assert llm_gate.USAGE.used_today() == 2


# ---------------------------------------------------------------- the real router
def make_router(monkeypatch, strict):
    monkeypatch.setenv("ARIA_STRICT_NO_LLM", "1" if strict else "0")
    monkeypatch.setenv("GROQ_API_KEY", "gsk_test")
    from brain.llm.llm_router import LLMRouter
    r = LLMRouter(load_config())
    calls = []

    async def fake(*a, **k):
        calls.append(1)
        return "an answer"
    r._groq_chat = fake
    r._gemini_chat = r._openrouter_chat = r._mistral_chat = fake
    return r, calls


MSG = [{"role": "user", "content": "hello"}]


def test_router_never_calls_provider_when_strict(monkeypatch):
    r, calls = make_router(monkeypatch, strict=True)
    assert run(r.chat(MSG)) is None and calls == []


def test_router_respects_budget_and_cache(monkeypatch):
    monkeypatch.setenv("JARVIS_LLM_DAILY_BUDGET", "2")
    r, calls = make_router(monkeypatch, strict=False)
    first = run(r.chat(MSG, context={"brain_controlled": False}))
    again = run(r.chat(MSG, context={"brain_controlled": False}))       # identical -> cache, free
    assert first is not None and again == first and len(calls) == 1
    assert llm_gate.USAGE.used_today() == 1
    run(r.chat([{"role": "user", "content": "second"}]))
    assert llm_gate.USAGE.used_today() == 2
    assert run(r.chat([{"role": "user", "content": "third"}])) is None   # budget exhausted
    assert len(calls) == 2


# ---------------------------------------------------------------- other call sites
def test_vision_client_not_created_in_strict_mode(monkeypatch):
    import vision_engine
    monkeypatch.setattr(vision_engine.genai, "Client", lambda **k: pytest.fail("client must not be created"))
    eng = vision_engine.VisionEngine(api_key="AIza-test")
    assert eng.client is None


def test_vision_reply_explains_how_to_enable(monkeypatch):
    import inspect

    import vision_engine
    src = inspect.getsource(vision_engine)
    assert "ARIA_STRICT_NO_LLM=0" in src


def test_audio_engine_reports_voice_not_enabled(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "AIza-test")
    import audio_engine
    importlib.reload(audio_engine)
    eng = audio_engine.AudioEngine() if hasattr(audio_engine, "AudioEngine") else None
    assert eng is not None and eng.client is None
    assert "not enabled" in eng.unavailable_reason and "ARIA_STRICT_NO_LLM=0" in eng.unavailable_reason
