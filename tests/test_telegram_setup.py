import asyncio
import logging

import pytest
from fastapi.testclient import TestClient

import main
from core import telegram_setup as ts

TOKEN = "123456:SECRET-TOKEN-VALUE"


def run(c):
    return asyncio.run(c)


class Resp:
    def __init__(self, code=200, body=None):
        self.status_code, self._b = code, body if body is not None else {"ok": True, "result": True}

    def json(self):
        return self._b


class Client:
    def __init__(self, responses):
        self.responses, self.calls = list(responses), []

    async def post(self, url, **kw):
        self.calls.append((url, kw))
        r = self.responses.pop(0) if self.responses else Resp()
        if isinstance(r, Exception):
            raise r
        return r


async def nosleep(_):
    return None


@pytest.fixture(autouse=True)
def env(monkeypatch):
    for n in ("TELEGRAM_TOKEN", "TELEGRAM_BOT_TOKEN", "RENDER_EXTERNAL_URL", "TELEGRAM_WEBHOOK_SECRET"):
        monkeypatch.delenv(n, raising=False)
    return monkeypatch


def test_token_aliases(env):
    env.setenv("TELEGRAM_BOT_TOKEN", TOKEN)
    assert ts.bot_token() == TOKEN
    from core.configuration import load_config
    assert load_config().telegram_token == TOKEN


def test_secret_derivation_is_stable_and_render_only(env):
    env.setenv("TELEGRAM_TOKEN", TOKEN)
    assert ts.webhook_secret() == ""                       # local: no secret enforced
    env.setenv("RENDER_EXTERNAL_URL", "https://jarvis.onrender.com")
    a = ts.webhook_secret()
    assert a and a == ts.webhook_secret() and TOKEN not in a and len(a) == 48
    env.setenv("TELEGRAM_WEBHOOK_SECRET", "explicit")
    assert ts.webhook_secret() == "explicit"               # explicit value wins


def test_registers_webhook_with_secret(env):
    env.setenv("TELEGRAM_TOKEN", TOKEN)
    env.setenv("RENDER_EXTERNAL_URL", "https://jarvis.onrender.com/")
    c, st = Client([Resp()]), {}
    assert run(ts.register_webhook(c, st, nosleep)) is True
    url, kw = c.calls[0]
    assert url.endswith("/setWebhook")
    assert kw["json"]["url"] == "https://jarvis.onrender.com/telegram-webhook"
    assert kw["json"]["secret_token"] == ts.webhook_secret()
    assert st["state"] == "registered"


@pytest.mark.parametrize("token,url,word", [("", "https://x.onrender.com", "token"), (TOKEN, "", "RENDER_EXTERNAL_URL")])
def test_disabled_when_not_configured(env, token, url, word):
    if token:
        env.setenv("TELEGRAM_TOKEN", token)
    if url:
        env.setenv("RENDER_EXTERNAL_URL", url)
    c, st = Client([]), {}
    assert run(ts.register_webhook(c, st, nosleep)) is False
    assert st["state"] == "disabled" and word in st["reason"] and c.calls == []


def test_honours_429_retry_after_then_succeeds(env):
    env.setenv("TELEGRAM_TOKEN", TOKEN)
    env.setenv("RENDER_EXTERNAL_URL", "https://x.onrender.com")
    waits = []

    async def sleep(s):
        waits.append(s)
    c = Client([Resp(429, {"ok": False, "parameters": {"retry_after": 7}}), Resp()])
    st = {}
    assert run(ts.register_webhook(c, st, sleep)) is True and 7.0 in waits and len(c.calls) == 2


def test_network_errors_are_bounded_logged_and_redacted(env, caplog):
    env.setenv("TELEGRAM_TOKEN", TOKEN)
    env.setenv("RENDER_EXTERNAL_URL", "https://x.onrender.com")
    c = Client([RuntimeError(f"boom calling /bot{TOKEN}/setWebhook")] * 10)
    st = {}
    with caplog.at_level(logging.INFO, logger="aria"):
        assert run(ts.register_webhook(c, st, nosleep)) is False
    assert len(c.calls) == ts.MAX_ATTEMPTS
    assert st["state"] == "failed" and TOKEN not in st["reason"] and "<token>" in st["reason"]
    assert TOKEN not in caplog.text


def test_bad_token_does_not_retry(env):
    env.setenv("TELEGRAM_TOKEN", TOKEN)
    env.setenv("RENDER_EXTERNAL_URL", "https://x.onrender.com")
    c = Client([Resp(401, {"ok": False, "description": "Unauthorized"})])
    st = {}
    assert run(ts.register_webhook(c, st, nosleep)) is False
    assert len(c.calls) == 1 and "401" in st["reason"]


# ---- the route enforces the derived secret on Render ----
def test_route_requires_derived_secret_on_render(env, monkeypatch):
    env.setenv("TELEGRAM_TOKEN", TOKEN)
    env.setenv("RENDER_EXTERNAL_URL", "https://x.onrender.com")
    env.setenv("ALLOWED_TELEGRAM_USER_ID", "424242")
    monkeypatch.setattr(main.background_manager, "schedule", lambda coro: coro.close())
    monkeypatch.setitem(main._telegram_update_cache, 990001, -1e12)
    body = {"update_id": 990001, "message": {"chat": {"id": 424242}, "from": {"id": 424242}, "text": "hi"}}
    c = TestClient(main.app)
    assert c.post("/telegram-webhook", json=body).status_code == 401
    ok = c.post("/telegram-webhook", json=body, headers={"X-Telegram-Bot-Api-Secret-Token": ts.webhook_secret()})
    assert ok.status_code == 200 and ok.json()["status"] == "accepted"


# ---- polling mode ----
def test_polling_replays_updates_into_local_route(env):
    env.setenv("TELEGRAM_TOKEN", TOKEN)
    upd = {"update_id": 5, "message": {"text": "hi"}}
    c = Client([Resp(), Resp(200, {"ok": True, "result": [upd]}), Resp()])
    st = {}
    run(ts.polling_loop(c, st, "http://127.0.0.1:8000", iterations=1, sleep=nosleep))
    urls = [u for u, _ in c.calls]
    assert urls[0].endswith("/deleteWebhook") and urls[1].endswith("/getUpdates")
    assert urls[2] == "http://127.0.0.1:8000/telegram-webhook" and c.calls[2][1]["json"] == upd
    assert st["state"] == "polling"


def test_polling_survives_errors(env):
    env.setenv("TELEGRAM_TOKEN", TOKEN)
    c = Client([Resp(), RuntimeError("network down"), Resp(200, {"ok": True, "result": []})])
    run(ts.polling_loop(c, {}, "http://x", iterations=2, sleep=nosleep))   # no exception


# ---- /ready reports components honestly ----
def test_ready_lists_components(env, tmp_path):
    env.setenv("JARVIS_DB_PATH", str(tmp_path / "r.db"))
    env.setenv("JARVIS_KNOWLEDGE_DB", str(tmp_path / "none.db"))
    env.delenv("MONGODB_URI", raising=False)
    with TestClient(main.app) as client:
        body = client.get("/ready").json()
    comp = body["components"]
    assert comp["sqlite_store"] == "ok" and comp["memory_engine"] == "ok"
    assert comp["mongodb"].startswith("disabled") and comp["knowledge_pack"].startswith("disabled")
    assert comp["external_llm"].startswith("disabled") and comp["vector_search"].startswith("disabled")
    assert comp["telegram"].startswith("disabled")
