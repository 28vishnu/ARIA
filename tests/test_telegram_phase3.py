import asyncio
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import main
from brain.telegram.local_router import LOCAL_ROUTER
from storage.sqlite_store import SqliteStore


def run(c):
    return asyncio.run(c)


# ---------------- durable dedup ----------------
def test_dedup_survives_restart(tmp_path, monkeypatch):
    path = tmp_path / "d.db"
    monkeypatch.setattr(main, "_durable_store", SqliteStore(path))
    monkeypatch.setitem(main._telegram_update_cache, 880001, -1e12)
    assert run(main.claim_telegram_update(880001)) is True
    # simulate process restart: in-memory cache gone, durable store reopened
    main._telegram_update_cache.pop(880001, None)
    monkeypatch.setattr(main, "_durable_store", SqliteStore(path))
    assert run(main.claim_telegram_update(880001)) is False


def test_dedup_falls_back_to_memory_when_store_breaks(monkeypatch):
    class Broken:
        def claim_update(self, *_):
            raise RuntimeError("db down")
    monkeypatch.setattr(main, "_durable_store", Broken())
    monkeypatch.setitem(main._telegram_update_cache, 880002, -1e12)
    assert run(main.claim_telegram_update(880002)) is True
    assert run(main.claim_telegram_update(880002)) is False


# ---------------- non-owner refusal ----------------
class _Http:
    def __init__(self):
        self.posts = []

    async def post(self, url, **kw):
        self.posts.append((url, kw))


class _Reg:
    def __init__(self, http):
        self._h = http

    def has(self, n):
        return n == "http_client"

    def get(self, n):
        return self._h


def test_non_owner_refusal_is_polite_and_rate_limited(monkeypatch):
    monkeypatch.setenv("TELEGRAM_TOKEN", "1:T")
    monkeypatch.setattr(main, "_refusal_last_sent", {})
    http = _Http()
    app = SimpleNamespace(state=SimpleNamespace(registry=_Reg(http)))

    async def go():
        await main._send_non_owner_refusal(app, 777)
        await main._send_non_owner_refusal(app, 777)  # within interval: suppressed
        await main._send_non_owner_refusal(app, 888)  # different chat: allowed
    run(go())
    assert [kw["json"]["chat_id"] for _, kw in http.posts] == [777, 888]
    assert "private assistant" in http.posts[0][1]["json"]["text"]


def test_refusal_never_raises_without_config(monkeypatch):
    monkeypatch.delenv("TELEGRAM_TOKEN", raising=False)
    app = SimpleNamespace(state=SimpleNamespace())
    run(main._send_non_owner_refusal(app, 1))  # no exception


# ---------------- router ----------------
@pytest.fixture
def store(tmp_path):
    s = SqliteStore(tmp_path / "r.db")
    yield s
    s.close()


def route(text, store, chat="c1"):
    return run(LOCAL_ROUTER.route(text, chat, store, None))


def test_commands(store):
    assert "JARVIS" in route("/start", store)
    assert "/clear" in route("/help", store)
    assert "Local database: ok" in route("/status", store)
    assert "MongoDB" in route("/status", store)
    assert route("/start@MyBot", store).startswith("Hello")
    assert route("/unknowncmd", store) is None   # falls through to the cognitive core


def test_clear_only_touches_this_chat(store):
    store.add_message("c1", "user", "a")
    store.add_message("c2", "user", "b")
    store.remember("c1", "color", "teal")
    assert "cleared" in route("/clear", store)
    assert store.recent_messages("c1") == [] and len(store.recent_messages("c2")) == 1
    assert store.recall("c1") == {"color": "teal"}     # /clear is session-only


def test_math_before_knowledge(store):
    assert route("2+2*5", store) == "12"
    assert route("determinant of [[1,2],[3,4]]", store) == "det = -2"
    assert route("What is binary search?", store) is None


def test_recall_previous_questions(store):
    assert "don't have any earlier" in route("what did I ask previously", store)
    store.add_message("c1", "user", "What is binary search?")
    store.add_message("c1", "assistant", "...")
    store.add_message("c1", "user", "2+2*5")
    out = route("what did I ask previously", store)
    assert "What is binary search?" in out and "2+2*5" in out
    assert route("what did I ask previously", store, chat="other").startswith("I don't have")


def test_recall_ignores_commands_and_itself(store):
    store.add_message("c1", "user", "/help")
    store.add_message("c1", "user", "what did I ask previously")
    assert route("what did I ask previously", store).startswith("I don't have")


def test_stop_is_audited(store):
    assert "Stopped" in route("/stop", store)
    assert store.query("SELECT action FROM audit_log")[0]["action"] == "stop"


# ---------------- pipeline: persistence across restart ----------------
def test_conversation_survives_restart_through_the_pipeline(tmp_path, monkeypatch):
    for n in ("MONGODB_URI", "TELEGRAM_WEBHOOK_SECRET"):
        monkeypatch.delenv(n, raising=False)
    db = tmp_path / "jarvis.db"
    monkeypatch.setenv("JARVIS_DB_PATH", str(db))
    monkeypatch.setenv("ARIA_STRICT_NO_LLM", "1")

    async def ask(text):
        return await main.process_task(text, "chat-9", "rid", main.app.state)

    with TestClient(main.app):
        assert run(ask("2+2*5")) == "12"
        assert run(ask("determinant of [[1,2],[3,4]]")) == "det = -2"
    # --- "restart": brand-new app lifespan, same database file ---
    with TestClient(main.app):
        out = run(ask("what did I ask previously"))
    assert "2+2*5" in out and "determinant" in out
