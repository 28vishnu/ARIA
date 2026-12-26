"""One owner message all the way to a Telegram reply. Telegram is faked, no LLM key exists."""
import asyncio

import pytest
from types import SimpleNamespace

from fastapi.testclient import TestClient

import main
from .conftest import update


class FakeResponse:
    status_code = 200
    text = "{}"
    is_success = True
    headers: dict = {}

    def json(self):
        return {"ok": True, "result": {"message_id": 1}}

    def raise_for_status(self):
        return None


class FakeTelegram:
    def __init__(self):
        self.calls = []

    async def post(self, url, **kw):
        self.calls.append((url, kw))
        return FakeResponse()

    async def get(self, url, **kw):
        self.calls.append((url, kw))
        return FakeResponse()

    async def aclose(self):
        return None


def _sent_texts(fake):
    out = []
    for url, kw in fake.calls:
        if url.endswith("/sendMessage"):
            body = kw.get("json") or kw.get("data") or {}
            out.append(str(body.get("text", "")))
    return out


def _run(clean_env, text, uid):
    clean_env.setenv("TELEGRAM_TOKEN", "000:TEST")
    with TestClient(main.app):
        registry = main.app.state.registry
        fake = FakeTelegram()
        if hasattr(registry, "_services"):
            registry._services["http_client"] = fake
        else:
            registry.register("http_client", fake)
        req = SimpleNamespace(app=main.app)
        asyncio.run(asyncio.wait_for(
            main.process_telegram_update(req, update(uid, text=text), f"req-{uid}"), 90))
    return _sent_texts(fake)


def test_owner_message_always_gets_a_clean_nonempty_reply(clean_env):
    """Current truth: a reply IS sent, never a traceback (but see the xfail below)."""
    texts = _run(clean_env, "Hello", 720001)
    assert texts
    assert all(t.strip() for t in texts)
    assert not any("Traceback" in t for t in texts)


def test_owner_message_gets_a_real_answer_without_mongo(clean_env):
    """Fixed in Phase 3 (was a strict xfail: memory_engine missing without Mongo)."""
    texts = _run(clean_env, "Hello", 720003)
    assert "internal problem" not in texts[-1].lower()


def test_existing_calculator_answers_arithmetic(clean_env):
    texts = _run(clean_env, "2+2*5", 720004)
    assert "12" in texts[-1]
