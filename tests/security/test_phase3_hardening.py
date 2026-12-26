"""Phase 3 security tests: auth, Telegram, approvals, secrets, CORS, redaction, audit log."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import main
from brain.development.approval_manager import (
    APPROVAL_REQUIRED_LEVELS,
    PERMISSION_LEVELS,
    ApprovalManager,
    declare_action_level,
    get_action_level,
)
from core.audit_log import AppendOnlyAuditLog
from core.configuration import parse_allowed_origins, validate_production_secrets
from core.logging_config import JSONFormatter, SensitiveLogFilter, reset_request_id, set_request_id

OWNER_ID = "424242"
TOKEN_SECRET = "phase3-security-signing-secret-32chars!"
SNAPSHOT_PATH = Path(__file__).resolve().parents[1] / "characterization" / "route_snapshot_baseline.json"


class FakeSecurityCollection:
    def __init__(self, record: dict | None = None):
        self.record = dict(record or {})

    async def find_one(self, query):
        if not self.record or query.get("_id") != self.record.get("_id"):
            return None
        return dict(self.record)

    async def update_one(self, query, update, upsert=False):
        if not self.record and upsert:
            self.record = {"_id": query.get("_id")}
        for k, v in (update.get("$set") or {}).items():
            if k.startswith("devices."):
                parts = k.split(".")
                dev_map = self.record.setdefault("devices", {})
                if len(parts) == 2:
                    dev_map[parts[1]] = v
                elif len(parts) == 3:
                    dev_map.setdefault(parts[1], {})[parts[2]] = v
            else:
                self.record[k] = v


@pytest.fixture(autouse=True)
def _reset_state(monkeypatch):
    main._login_failures.clear()
    main._telegram_update_cache.clear()
    yield
    main._login_failures.clear()
    main._telegram_update_cache.clear()


def test_every_protected_route_from_snapshot_rejects_unauthenticated():
    routes = json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))
    client = TestClient(main.app)
    for item in routes:
        if item["auth"] == "owner_protected":
            path = item["path"].replace("{file_id}", "1").replace("{owner}", "o").replace("{repo}", "r").replace("{task_id}", "1").replace("{workflow_id}", "1")
            resp = client.request(item["method"], path)
            assert resp.status_code in (401, 403), f"{item['method']} {path} -> {resp.status_code}"


def test_forged_and_missing_telegram_secret_rejected_in_production(monkeypatch):
    monkeypatch.setenv("JARVIS_ENV", "production")
    monkeypatch.setenv("JARVIS_SECURITY_STRICT", "1")
    monkeypatch.setenv("ALLOWED_TELEGRAM_USER_ID", OWNER_ID)
    monkeypatch.delenv("TELEGRAM_WEBHOOK_SECRET", raising=False)
    monkeypatch.delenv("TELEGRAM_TOKEN", raising=False)

    client = TestClient(main.app)
    body = {"update_id": 88001, "message": {"chat": {"id": 424242}, "from": {"id": 424242}, "text": "hi"}}
    assert client.post("/telegram-webhook", json=body).status_code == 401

    monkeypatch.setenv("TELEGRAM_WEBHOOK_SECRET", "top-secret-webhook")
    assert client.post("/telegram-webhook", json=body, headers={"X-Telegram-Bot-Api-Secret-Token": "wrong"}).status_code == 401


@pytest.mark.parametrize(
    "payload",
    [
        {"update_id": 88002, "message": {"chat": {"id": 999}, "from": {"id": 999}, "text": "hi"}},
        {"update_id": 88003, "edited_message": {"chat": {"id": 999}, "from": {"id": 999}, "text": "edit"}},
        {"update_id": 88004, "callback_query": {"from": {"id": 999}, "message": {"chat": {"id": 999}}, "data": "x"}},
        {"update_id": 88005, "inline_query": {"from": {"id": 999}, "query": "test"}},
    ],
)
def test_telegram_rejects_wrong_owner_across_all_update_types(monkeypatch, payload):
    monkeypatch.setenv("ALLOWED_TELEGRAM_USER_ID", OWNER_ID)
    monkeypatch.delenv("TELEGRAM_WEBHOOK_SECRET", raising=False)
    monkeypatch.delenv("TELEGRAM_TOKEN", raising=False)
    monkeypatch.setenv("JARVIS_ENV", "development")

    resp = TestClient(main.app).post("/telegram-webhook", json=payload)
    assert resp.status_code == 200
    assert resp.json()["status"] == "unauthorized"


def test_telegram_rejects_unsupported_update_without_logging_content(monkeypatch, caplog):
    monkeypatch.setenv("ALLOWED_TELEGRAM_USER_ID", OWNER_ID)
    monkeypatch.setenv("JARVIS_ENV", "development")
    secret_text = "ULTRA_SENSITIVE_CHANNEL_CONTENT"
    payload = {"update_id": 88006, "channel_post": {"chat": {"id": 1}, "text": secret_text}}
    with caplog.at_level(logging.WARNING, logger="aria"):
        resp = TestClient(main.app).post("/telegram-webhook", json=payload)
    assert resp.status_code == 200
    assert resp.json()["status"] == "rejected_unsupported_type"
    assert secret_text not in caplog.text


def test_telegram_replay_protection_blocks_duplicate_update(monkeypatch):
    monkeypatch.setenv("ALLOWED_TELEGRAM_USER_ID", OWNER_ID)
    monkeypatch.setenv("JARVIS_ENV", "development")
    monkeypatch.setattr(main.background_manager, "schedule", lambda coro: coro.close())
    monkeypatch.setattr(main, "_mark_knowledge_activity", lambda: None)

    client = TestClient(main.app)
    body = {"update_id": 88007, "message": {"chat": {"id": 424242}, "from": {"id": 424242}, "text": "hi"}}
    first = client.post("/telegram-webhook", json=body)
    second = client.post("/telegram-webhook", json=body)
    assert first.json()["status"] == "accepted"
    assert second.json()["status"] == "duplicate_ignored"


def test_tampered_expired_and_per_device_revoked_tokens_and_rotation(monkeypatch):
    fake_col = FakeSecurityCollection({"_id": OWNER_ID, "token_version": 1})
    monkeypatch.setenv(main.OWNER_ID_ENV, OWNER_ID)
    monkeypatch.setenv(main.OWNER_SECRET_ENV, "initial-pass-123")
    monkeypatch.setenv(main.TOKEN_SECRET_ENV, TOKEN_SECRET)
    monkeypatch.setattr(main, "_security_collection", lambda req: fake_col)

    client = TestClient(main.app)
    tok_a = client.post("/app/login", json={"telegram_id": OWNER_ID, "secret": "initial-pass-123", "device_id": "android-1"}).json()["access_token"]
    tok_b = client.post("/app/login", json={"telegram_id": OWNER_ID, "secret": "initial-pass-123", "device_id": "windows-1"}).json()["access_token"]

    # Tampered token
    assert client.get("/app/notifications", headers={"Authorization": f"Bearer {tok_a}tampered"}).status_code == 401

    # Expired token
    exp_payload = main._b64url(f"{OWNER_ID}|android-1|{int(time.time()) - 5}|1".encode())
    exp_sig = main._b64url(hmac.new(TOKEN_SECRET.encode(), exp_payload.encode(), hashlib.sha256).digest())
    assert client.get("/app/notifications", headers={"Authorization": f"Bearer {exp_payload}.{exp_sig}"}).status_code == 401

    # Revoke only device A; device B still works
    rev = client.post("/app/devices/revoke", json={"device_id": "android-1"}, headers={"Authorization": f"Bearer {tok_b}"})
    assert rev.status_code == 200
    assert client.get("/app/notifications", headers={"Authorization": f"Bearer {tok_a}"}).status_code == 401
    assert client.get("/app/notifications", headers={"Authorization": f"Bearer {tok_b}"}).status_code == 200

    # Token rotation invalidates tok_b and issues a working new token
    rot = client.post("/app/token/rotate", headers={"Authorization": f"Bearer {tok_b}"})
    assert rot.status_code == 200
    new_tok = rot.json()["access_token"]
    assert client.get("/app/notifications", headers={"Authorization": f"Bearer {tok_b}"}).status_code == 401
    assert client.get("/app/notifications", headers={"Authorization": f"Bearer {new_tok}"}).status_code == 200


def test_login_lockout_backoff(monkeypatch):
    fake_col = FakeSecurityCollection({"_id": OWNER_ID, "token_version": 1})
    monkeypatch.setenv(main.OWNER_ID_ENV, OWNER_ID)
    monkeypatch.setenv(main.OWNER_SECRET_ENV, "initial-pass-123")
    monkeypatch.setenv(main.TOKEN_SECRET_ENV, TOKEN_SECRET)
    monkeypatch.setattr(main, "_security_collection", lambda req: fake_col)

    client = TestClient(main.app)
    for _ in range(main.LOGIN_MAX_FAILURES):
        r = client.post("/app/login", json={"telegram_id": OWNER_ID, "secret": "wrong", "device_id": "dev-x"})
        assert r.status_code == 401
    locked = client.post("/app/login", json={"telegram_id": OWNER_ID, "secret": "wrong", "device_id": "dev-x"})
    assert locked.status_code == 429
    assert int(locked.headers["Retry-After"]) >= 1


def test_log_redaction_and_json_request_id():
    filt = SensitiveLogFilter()
    fmt = JSONFormatter()
    tok = set_request_id("req-abc-123")
    try:
        rec = logging.LogRecord(
            name="aria", level=logging.INFO, pathname="x.py", lineno=10,
            msg="token=supersecret123 https://api.telegram.org/bot999:REALBOTSECRET/getMe sk-abcdefghijklmnopqrstuvwx",
            args=(), exc_info=None,
        )
        filt.filter(rec)
        out = json.loads(fmt.format(rec))
    finally:
        reset_request_id(tok)
    assert out["request_id"] == "req-abc-123"
    assert "supersecret123" not in out["message"]
    assert "REALBOTSECRET" not in out["message"]
    assert "sk-abcdefghijklmnopqrstuvwx" not in out["message"]


def test_approval_levels_expiry_and_args_hash_mismatch():
    assert set(PERMISSION_LEVELS) == {"READ", "WRITE_FILES", "EXEC", "NETWORK", "DESTRUCTIVE", "DEPLOY", "CREDENTIALS"}
    assert APPROVAL_REQUIRED_LEVELS == {"DESTRUCTIVE", "DEPLOY", "CREDENTIALS"}
    declare_action_level("deploy_render", "DEPLOY")
    assert get_action_level("deploy_render") == "DEPLOY"

    mgr = ApprovalManager(request_timeout_seconds=60.0)
    req = mgr.create_request(
        operation="deploy_render",
        reason="Deploy production",
        risk_level="high",
        args={"env": "prod", "tag": "v1"},
        ttl_seconds=60.0,
        permission_level="DEPLOY",
    )
    dec = mgr.approve(req.request_id, decided_by="424242", approver_channel="telegram")
    assert dec.approver_channel == "telegram"

    ok, why = mgr.verify_approval(req.request_id, action="deploy_render", args={"env": "prod", "tag": "v1"})
    assert ok and why == "ok"

    bad_args, why_args = mgr.verify_approval(req.request_id, action="deploy_render", args={"env": "prod", "tag": "v2"})
    assert not bad_args and why_args == "args_hash_mismatch"

    expired, why_exp = mgr.verify_approval(
        req.request_id,
        action="deploy_render",
        args={"env": "prod", "tag": "v1"},
        now=datetime.now(timezone.utc) + timedelta(minutes=5),
    )
    assert not expired and why_exp == "approval_expired"


def test_weak_secret_startup_refusal_and_cors_wildcard_rejected(monkeypatch):
    monkeypatch.setenv("JARVIS_ENV", "production")
    monkeypatch.setenv("JARVIS_SECURITY_STRICT", "1")
    monkeypatch.setenv("ARIA_APP_TOKEN_SECRET", "too-short")
    with pytest.raises(RuntimeError, match="at least 32 characters"):
        validate_production_secrets()

    origins = parse_allowed_origins("*, https://jarvis.example.com")
    assert "*" not in origins
    assert origins == ("https://jarvis.example.com",)


def test_append_only_audit_log_redacts_secrets():
    audit = AppendOnlyAuditLog()
    entry = asyncio.run(
        audit.record(
            "login",
            actor="424242",
            action="app_login",
            outcome="success",
            channel="app",
            details={"password": "my-raw-password", "note": "Bearer secret-jwt-token"},
        )
    )
    assert entry["details"]["password"] == "[REDACTED]"
    assert "secret-jwt-token" not in entry["details"]["note"]
