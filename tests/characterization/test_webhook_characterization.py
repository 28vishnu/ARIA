"""Characterization of CURRENT webhook behaviour (no registry, Telegram never contacted)."""
from fastapi.testclient import TestClient

import main
from .conftest import OWNER, update


def _capture(monkeypatch):
    scheduled = []

    def schedule(coro):
        scheduled.append(coro)
        coro.close()
        return object()

    monkeypatch.setattr(main.background_manager, "schedule", schedule)
    monkeypatch.setattr(main, "_mark_knowledge_activity", lambda: None)
    return scheduled


def _fresh(monkeypatch, uid):
    monkeypatch.setitem(main._telegram_update_cache, uid, -1e12)


def test_owner_update_is_accepted_and_scheduled(clean_env):
    sched = _capture(clean_env)
    _fresh(clean_env, 710001)
    r = TestClient(main.app).post("/telegram-webhook", json=update(710001))
    assert r.status_code == 200
    assert r.json() == {"status": "accepted", "update_id": 710001}
    assert len(sched) == 1


def test_non_owner_is_unauthorized_and_not_scheduled(clean_env):
    sched = _capture(clean_env)
    r = TestClient(main.app).post("/telegram-webhook", json=update(710002, user_id="999"))
    assert r.json() == {"status": "unauthorized"}
    assert sched == []


def test_duplicate_update_scheduled_once(clean_env):
    sched = _capture(clean_env)
    _fresh(clean_env, 710003)
    c = TestClient(main.app)
    a = c.post("/telegram-webhook", json=update(710003))
    b = c.post("/telegram-webhook", json=update(710003))
    assert a.json()["status"] == "accepted"
    assert b.json() == {"status": "duplicate_ignored", "update_id": 710003}
    assert len(sched) == 1


def test_bad_secret_rejected_with_401(clean_env):
    sched = _capture(clean_env)
    clean_env.setenv("TELEGRAM_WEBHOOK_SECRET", "right-secret")
    r = TestClient(main.app).post(
        "/telegram-webhook", json=update(710004),
        headers={"X-Telegram-Bot-Api-Secret-Token": "wrong"})
    assert r.status_code == 401
    assert sched == []


def test_good_secret_passes(clean_env):
    sched = _capture(clean_env)
    _fresh(clean_env, 710005)
    clean_env.setenv("TELEGRAM_WEBHOOK_SECRET", "right-secret")
    r = TestClient(main.app).post(
        "/telegram-webhook", json=update(710005),
        headers={"X-Telegram-Bot-Api-Secret-Token": "right-secret"})
    assert r.status_code == 200 and len(sched) == 1


def test_owner_unset_fails_closed(clean_env):
    sched = _capture(clean_env)
    clean_env.delenv("ALLOWED_TELEGRAM_USER_ID")
    r = TestClient(main.app).post("/telegram-webhook", json=update(710006))
    assert r.json() == {"status": "unauthorized"} and sched == []


def test_invalid_json_payload_is_not_a_500(clean_env):
    r = TestClient(main.app).post("/telegram-webhook", content=b"not json",
                                  headers={"content-type": "application/json"})
    assert r.status_code == 200 and r.json() == {"status": "invalid_payload"}
