"""Phase 4 tests: Router v2, policy modes, budgets, streaming, planner, context, verifier, capabilities.

All provider HTTP calls are mocked (live provider behavior is UNVERIFIED unless @pytest.mark.live runs).
"""
from __future__ import annotations

import asyncio
import os

import httpx
import pytest

from brain.context.budget_context import assemble_budgeted_context, summarize_conversation_hook
from brain.development.approval_manager import ApprovalManager, declare_action_level
from brain.development.code_generation_router import CodeGenerationRouter
from brain.llm.llm_router import LLMRouter
from brain.llm.router_v2 import RouterV2, resolve_llm_mode
from brain.planning.task_planner import BoundedTaskPlanner, PlanStep
from brain.verification.self_evaluator import verify_answer
from core.configuration import load_config
from integrations.jarvis_status import build_status


class _FakeResponse:
    def __init__(self, status_code: int, body: dict):
        self.status_code = status_code
        self._body = body
        self.request = httpx.Request("POST", "https://mock.local")

    def json(self):
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError("err", request=self.request, response=self)


class _FakeAsyncClient:
    def __init__(self, handler):
        self.handler = handler
        self.calls = []

    async def post(self, url, json=None, headers=None, timeout=None):
        self.calls.append((url, json))
        return self.handler(url, json)


def test_policy_modes_and_strict_alias(monkeypatch):
    monkeypatch.delenv("JARVIS_LLM_MODE", raising=False)
    monkeypatch.setenv("ARIA_STRICT_NO_LLM", "1")
    assert resolve_llm_mode() == "off"
    monkeypatch.setenv("ARIA_STRICT_NO_LLM", "0")
    assert resolve_llm_mode() == "budgeted"
    monkeypatch.setenv("JARVIS_LLM_MODE", "local_only")
    assert resolve_llm_mode() == "local_only"
    monkeypatch.setenv("JARVIS_LLM_MODE", "full")
    assert resolve_llm_mode() == "full"


def test_router_v2_class_routing_fallback_circuit_breaker_and_observability(monkeypatch):
    monkeypatch.setenv("JARVIS_LLM_MODE", "budgeted")
    monkeypatch.setenv("MISTRAL_API_KEY", "m-key")
    monkeypatch.setenv("GROQ_API_KEY", "g-key")

    def handler(url, payload):
        if "mistral.ai" in url:
            return _FakeResponse(429, {"error": "rate_limit"})
        return _FakeResponse(200, {"choices": [{"message": {"content": "from groq"}}], "usage": {"total_tokens": 18}})

    client = _FakeAsyncClient(handler)
    router = RouterV2(http_client=client)
    res = asyncio.run(router.complete([{"role": "user", "content": "UNIQUE_PROMPT_PAYLOAD_123"}], task_class="chat"))
    assert res.ok and res.provider == "groq" and res.content == "from groq"
    assert router.is_provider_in_cooldown("mistral")
    assert any(r.outcome == "ok" and r.provider == "groq" and r.task_class == "chat" for r in router.records)
    # Prompt text must not be stored in observability records.
    assert "UNIQUE_PROMPT_PAYLOAD_123" not in str([r.to_dict() for r in router.records])


def test_router_v2_budget_cutoff_and_notification(monkeypatch):
    monkeypatch.setenv("JARVIS_LLM_MODE", "budgeted")
    monkeypatch.setenv("GROQ_API_KEY", "g-key")
    notices = []
    client = _FakeAsyncClient(
        lambda u, p: _FakeResponse(200, {"choices": [{"message": {"content": "ok"}}], "usage": {"total_tokens": 10}})
    )
    router = RouterV2(http_client=client, notify_cb=notices.append)
    router.budget.set_caps(daily_requests=1)

    first = asyncio.run(router.complete([{"role": "user", "content": "one"}], task_class="cheap", use_cache=False))
    second = asyncio.run(router.complete([{"role": "user", "content": "two"}], task_class="cheap", use_cache=False))
    assert first.ok is True
    assert second.ok is False and second.error_reason == "daily_request_cap_exceeded"
    assert len(notices) == 1


def test_router_v2_local_only_skips_cloud_and_calls_ollama(monkeypatch):
    monkeypatch.setenv("JARVIS_LLM_MODE", "local_only")
    monkeypatch.setenv("GROQ_API_KEY", "g-key")
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434")

    client = _FakeAsyncClient(
        lambda u, p: _FakeResponse(200, {"message": {"content": "local-ok"}, "eval_count": 5, "prompt_eval_count": 3})
    )
    router = RouterV2(http_client=client)
    res = asyncio.run(router.complete([{"role": "user", "content": "code"}], task_class="code"))
    assert res.ok and res.provider == "ollama" and res.content == "local-ok"
    assert all("127.0.0.1:11434" in u for u, _ in client.calls)


def test_legacy_llm_router_and_codegen_backward_compat_and_streaming(monkeypatch):
    monkeypatch.setenv("JARVIS_LLM_MODE", "off")
    cfg = load_config()
    legacy = LLMRouter(cfg)
    assert asyncio.run(legacy.chat([{"role": "user", "content": "hello"}])) is None

    monkeypatch.setenv("JARVIS_LLM_MODE", "budgeted")
    monkeypatch.setenv("GROQ_API_KEY", "g-key")
    legacy2 = LLMRouter(cfg)
    legacy2.v2.http_client = _FakeAsyncClient(
        lambda u, p: _FakeResponse(200, {"choices": [{"message": {"content": "hello world stream"}}], "usage": {"total_tokens": 9}})
    )

    async def _collect():
        chunks = []
        async for ch in legacy2.stream([{"role": "user", "content": "hi"}], chunk_size=6):
            chunks.append(ch)
        return chunks

    chunks = asyncio.run(_collect())
    assert "".join(chunks) == "hello world stream"

    cg = CodeGenerationRouter(cfg)
    assert hasattr(cg, "chat")


def test_bounded_planner_enforces_bounds_and_phase3_approvals():
    declare_action_level("delete_prod", "DESTRUCTIVE")
    mgr = ApprovalManager()
    executed = []

    async def _exec(tool, args):
        executed.append(tool)
        return {"ok": True, "cost_usd": 0.01}

    planner = BoundedTaskPlanner(tool_executor=_exec, approval_manager=mgr, max_steps=2)

    # Blocked without approval
    blocked = asyncio.run(planner.run([PlanStep(step_id=1, tool="delete_prod", args={"target": "db"})]))
    assert not blocked.ok and "permission_blocked" in blocked.stop_reason
    assert executed == []

    # Approved with matching args succeeds; max_steps=2 bounds execution
    req = mgr.create_request(operation="delete_prod", reason="cleanup", risk_level="high", args={"target": "db"})
    mgr.approve(req.request_id, decided_by="424242", approver_channel="telegram")
    res = asyncio.run(
        planner.run(
            [
                PlanStep(step_id=1, tool="delete_prod", args={"target": "db"}, approval_id=req.request_id),
                PlanStep(step_id=2, tool="read_file", args={"path": "a"}),
                PlanStep(step_id=3, tool="read_file", args={"path": "b"}),
            ]
        )
    )
    assert res.ok and res.steps_executed == 2 and res.stop_reason == "max_steps_reached"


def test_context_budget_verifier_and_capability_registry(monkeypatch):
    ctx = assemble_budgeted_context(
        persona_prompt="You are JARVIS.",
        tone="concise",
        profile_context="Owner: developer",
        memory_hits=["Prefers Python"],
        conversation_window=[{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello"}],
        max_tokens=256,
    )
    assert "[TONE]: concise" in ctx["system_prompt"]
    assert len(ctx["conversation"]) == 2
    summary = asyncio.run(summarize_conversation_hook([{"role": "user", "content": "hello"}]))
    assert "hello" in summary

    v_low = asyncio.run(verify_answer("Q?", ""))
    assert not v_low.consistent and v_low.confidence == "low"
    v_med = asyncio.run(verify_answer("Q?", "I'm not sure about that."))
    assert v_med.confidence == "medium"

    monkeypatch.setenv("JARVIS_LLM_MODE", "off")
    st = build_status(db_path=":memory:", env={"JARVIS_LLM_MODE": "off"})
    assert st["capabilities"]["llm_mode"] == "off"
    assert st["capabilities"]["llm_enabled"] is False
    assert st["capabilities"]["voice_stt"] is False


@pytest.mark.live
def test_live_provider_smoke_opt_in():
    if not os.getenv("GROQ_API_KEY") or resolve_llm_mode() == "off":
        pytest.skip("Live provider keys not configured or JARVIS_LLM_MODE=off")
    router = RouterV2()
    res = asyncio.run(router.complete([{"role": "user", "content": "Reply with OK"}], task_class="cheap"))
    assert res.ok and res.content


def test_budget_persistence_across_restarts_and_corrupt_record(monkeypatch, tmp_path):
    from storage.sqlite_store import SqliteDatabase, SqliteStore

    monkeypatch.setenv("JARVIS_LLM_MODE", "budgeted")
    monkeypatch.setenv("GROQ_API_KEY", "g-key")
    store = SqliteStore(tmp_path / "budget.db")
    try:
        db = SqliteDatabase(store)
        client = _FakeAsyncClient(
            lambda u, p: _FakeResponse(200, {"choices": [{"message": {"content": "ok"}}], "usage": {"total_tokens": 120}})
        )
        r1 = RouterV2(db=db, http_client=client)
        r1.budget.set_caps(daily_requests=2, monthly_tokens=500, provider_daily={"groq": 2}, class_daily={"cheap": 2})
        res1 = asyncio.run(r1.complete([{"role": "user", "content": "p1"}], task_class="cheap", use_cache=False))
        assert res1.ok

        # Simulate restart with a brand-new RouterV2 sharing the same db
        r2 = RouterV2(db=db, http_client=client)
        r2.budget.set_caps(daily_requests=2, monthly_tokens=500, provider_daily={"groq": 1}, class_daily={"cheap": 2})
        res2 = asyncio.run(r2.complete([{"role": "user", "content": "p2"}], task_class="cheap", use_cache=False))
        assert not res2.ok and res2.error_reason == "provider_cap_exceeded:groq"

        # Monthly token cap across restarts
        r3 = RouterV2(db=db, http_client=client)
        r3.budget.set_caps(daily_requests=50, monthly_tokens=100)
        res3 = asyncio.run(r3.complete([{"role": "user", "content": "p3"}], task_class="chat", use_cache=False))
        assert not res3.ok and res3.error_reason == "monthly_token_cap_exceeded"

        # Class daily cap
        r4 = RouterV2(db=db, http_client=client)
        r4.budget.set_caps(daily_requests=50, monthly_tokens=50000, class_daily={"cheap": 1})
        res4 = asyncio.run(r4.complete([{"role": "user", "content": "p4"}], task_class="cheap", use_cache=False))
        assert not res4.ok and res4.error_reason == "class_cap_exceeded:cheap"

        # Corrupt record handled safely without crashing
        asyncio.run(db["llm_usage"].update_one({"_id": f"day:{r4.budget._day}"}, {"$set": {"daily_req": "corrupt"}}, upsert=True))
        r5 = RouterV2(db=db, http_client=client)
        assert asyncio.run(r5.budget.load_from_db()) is True
    finally:
        store.close()


def test_full_mode_bypasses_budget_and_legacy_alias_routes_via_v2(monkeypatch):
    monkeypatch.delenv("JARVIS_LLM_MODE", raising=False)
    monkeypatch.setenv("ARIA_STRICT_NO_LLM", "0")
    monkeypatch.setenv("GROQ_API_KEY", "g-key")
    cfg = load_config()
    legacy = LLMRouter(cfg)
    legacy.v2.http_client = _FakeAsyncClient(
        lambda u, p: _FakeResponse(200, {"choices": [{"message": {"content": "via-v2"}}], "usage": {"total_tokens": 5}})
    )
    out = asyncio.run(legacy.chat([{"role": "user", "content": "hello"}]))
    assert out == "via-v2"

    # full mode bypasses budget cap
    monkeypatch.setenv("JARVIS_LLM_MODE", "full")
    legacy.v2.budget.set_caps(daily_requests=0)
    out_full = asyncio.run(legacy.chat([{"role": "user", "content": "hello-full"}]))
    assert out_full == "via-v2"


def test_cache_hit_and_inflight_coalescing(monkeypatch):
    monkeypatch.setenv("JARVIS_LLM_MODE", "budgeted")
    monkeypatch.setenv("GROQ_API_KEY", "g-key")
    calls = 0

    class _SlowClient:
        async def post(self, url, json=None, headers=None, timeout=None):
            nonlocal calls
            calls += 1
            await asyncio.sleep(0.05)
            return _FakeResponse(200, {"choices": [{"message": {"content": "coalesced"}}], "usage": {"total_tokens": 7}})

    router = RouterV2(http_client=_SlowClient())

    async def _run():
        a, b, c = await asyncio.gather(
            router.complete([{"role": "user", "content": "same"}], task_class="cheap"),
            router.complete([{"role": "user", "content": "same"}], task_class="cheap"),
            router.complete([{"role": "user", "content": "same"}], task_class="cheap"),
        )
        d = await router.complete([{"role": "user", "content": "same"}], task_class="cheap")
        return a, b, c, d

    a, b, c, d = asyncio.run(_run())
    assert calls == 1
    assert a.content == b.content == c.content == d.content == "coalesced"
    assert d.cache_hit is True


def test_all_remaining_adapters_and_nvidia_codegen_policy(monkeypatch):
    monkeypatch.setenv("JARVIS_LLM_MODE", "budgeted")
    monkeypatch.setenv("GEMINI_API_KEY", "gem-key")
    monkeypatch.setenv("OPENROUTER_API_KEY", "or-key")
    monkeypatch.setenv("NVIDIA_API_KEY", "nv-key")
    monkeypatch.setenv("LOCAL_LLM_BASE_URL", "http://127.0.0.1:1234/v1")

    def handler(url, payload):
        if "generativelanguage.googleapis.com" in url:
            return _FakeResponse(200, {"candidates": [{"content": {"parts": [{"text": "gem-ok"}]}}], "usageMetadata": {"totalTokenCount": 4}})
        if "openrouter.ai" in url:
            return _FakeResponse(200, {"choices": [{"message": {"content": "or-ok"}}], "usage": {"total_tokens": 4}})
        if "integrate.api.nvidia.com" in url:
            return _FakeResponse(200, {"choices": [{"message": {"content": "nv-ok"}}], "usage": {"total_tokens": 4}})
        return _FakeResponse(200, {"choices": [{"message": {"content": "local-compat-ok"}}], "usage": {"total_tokens": 4}})

    router = RouterV2(http_client=_FakeAsyncClient(handler))
    assert asyncio.run(router.complete([{"role": "user", "content": "g"}], preferred_provider="gemini")).content == "gem-ok"
    assert asyncio.run(router.complete([{"role": "user", "content": "o"}], preferred_provider="openrouter")).content == "or-ok"
    assert asyncio.run(router.complete([{"role": "user", "content": "n"}], preferred_provider="nvidia")).content == "nv-ok"
    assert asyncio.run(router.complete([{"role": "user", "content": "l"}], preferred_provider="openai_compatible_local")).content == "local-compat-ok"

    # NVIDIA cloud_inference_allowed respects local_only
    from integrations import nvidia_nim
    assert not nvidia_nim.cloud_inference_allowed({"JARVIS_LLM_MODE": "local_only", "ARIA_ALLOW_CLOUD_LLM": "1"})

    # CodeGenerationRouter blocks when off
    monkeypatch.setenv("JARVIS_LLM_MODE", "off")
    cg = CodeGenerationRouter(load_config())
    with pytest.raises(RuntimeError):
        asyncio.run(cg._chat_gemini([{"role": "user", "content": "x"}], 0.1, 64))


def test_budget_notification_reaches_alert_manager_enqueue(monkeypatch, tmp_path):
    from integrations.alert_manager import AlertManager

    monkeypatch.setenv("JARVIS_LLM_MODE", "budgeted")
    monkeypatch.setenv("GROQ_API_KEY", "g-key")
    mgr = AlertManager(db_path=str(tmp_path / "alerts.sqlite3"))

    def _notify(msg: str) -> None:
        mgr.enqueue(
            source="llm_budget",
            title="JARVIS LLM Budget",
            body=msg,
            severity="important",
        )

    client = _FakeAsyncClient(
        lambda u, p: _FakeResponse(200, {"choices": [{"message": {"content": "ok"}}], "usage": {"total_tokens": 5}})
    )
    router = RouterV2(http_client=client, notify_cb=_notify)
    router.budget.set_caps(daily_requests=0)
    res = asyncio.run(router.complete([{"role": "user", "content": "hi"}], task_class="cheap", use_cache=False))
    assert not res.ok and res.error_reason == "daily_request_cap_exceeded"
    alerts = mgr.recent_alerts(limit=10)
    assert len(alerts) == 1
    assert alerts[0]["source"] == "llm_budget"
    assert alerts[0]["severity"] == "important"
    assert "daily request cap" in alerts[0]["body"].lower()


def test_nvidia_chat_uses_shared_router_v2_and_respects_budget(monkeypatch):
    from types import SimpleNamespace
    from fastapi import HTTPException
    from core.dependency_injection import ServiceRegistry
    from integrations import nvidia_nim

    monkeypatch.setenv("JARVIS_LLM_MODE", "budgeted")
    monkeypatch.setenv("ARIA_STRICT_NO_LLM", "0")
    monkeypatch.setenv("ARIA_ALLOW_CLOUD_LLM", "1")
    monkeypatch.setenv("NVIDIA_API_KEY", "nv-test-key")
    monkeypatch.setenv("NVIDIA_MODEL", "nvidia/nemotron-3.5-lightning-30b-a3b")

    shared_router = LLMRouter(load_config())
    shared_router.v2.budget.set_caps(daily_requests=1)
    registry = ServiceRegistry()
    registry.register("llm_router", shared_router)

    class _FakeHttpResp:
        status_code = 200

        @staticmethod
        def json():
            return {"choices": [{"message": {"content": "nv-shared-ok"}}], "usage": {"total_tokens": 11}}

    class _FakeHttpxClient:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, *a, **kw):
            return _FakeHttpResp()

    monkeypatch.setattr(nvidia_nim.httpx, "AsyncClient", _FakeHttpxClient)
    req = SimpleNamespace(
        state=SimpleNamespace(aria_owner="424242"),
        app=SimpleNamespace(state=SimpleNamespace(registry=registry)),
    )
    payload = nvidia_nim.NvidiaChatRequest(messages=[nvidia_nim.ChatMessage(role="user", content="hello")])

    first = asyncio.run(nvidia_nim.nvidia_chat(payload, req))
    assert first["response"] == "nv-shared-ok"
    assert any(r.provider == "nvidia" and r.tokens == 11 for r in shared_router.v2.records)

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(nvidia_nim.nvidia_chat(payload, req))
    assert exc_info.value.status_code == 429


def test_codegen_local_and_gemini_use_shared_router_v2(monkeypatch):
    monkeypatch.setenv("JARVIS_LLM_MODE", "budgeted")
    monkeypatch.setenv("GEMINI_API_KEY", "gem-key")
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434")

    def handler(url, payload):
        if "generativelanguage.googleapis.com" in url:
            return _FakeResponse(200, {"candidates": [{"content": {"parts": [{"text": "cg-gem-ok"}]}}], "usageMetadata": {"totalTokenCount": 7}})
        return _FakeResponse(200, {"message": {"content": "cg-local-ok"}, "eval_count": 4, "prompt_eval_count": 2})

    shared_v2 = RouterV2(http_client=_FakeAsyncClient(handler))
    cg = CodeGenerationRouter(load_config(), provider="ollama", router_v2=shared_v2)

    local_out = asyncio.run(cg._chat_local([{"role": "user", "content": "def f(): pass"}], 0.1, 64))
    gem_out = asyncio.run(cg._chat_gemini([{"role": "user", "content": "def g(): pass"}], 0.1, 64))
    assert local_out == "cg-local-ok"
    assert gem_out == "cg-gem-ok"
    assert len(shared_v2.records) == 2


