"""Owner-only approval gate with Telegram inline Approve/Deny buttons.

* An approval is created by the policy engine's "approve" outcome (never by a tool or agent on its own).
* Buttons carry only an opaque id: callback_data = "appr:<id>:y|n". The payload stays in the store.
* Only the configured owner can resolve; anyone else is refused and audited. Requests expire after 10 min.
* Every create / approve / deny / expire / refused attempt is written to the append-only audit_log.
* Resolution is single-use: a second tap reports "already decided".
"""
from __future__ import annotations

import logging
import os
import secrets
import time
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger("aria")
TTL_SECONDS = 600.0
MAX_PENDING = 20


@dataclass
class Resolution:
    status: str            # ok | expired | not_found | not_owner | already_decided
    approval: dict | None = None
    approved: bool = False


def owner_id() -> str:
    return os.getenv("ALLOWED_TELEGRAM_USER_ID", "").strip()


class ApprovalGate:
    def __init__(self, store: Any, clock=time.time) -> None:
        self.store, self._clock = store, clock

    def _audit(self, actor: str, action: str, detail: str) -> None:
        try:
            self.store.audit(actor, action, detail)
        except Exception:
            logger.exception("[Approvals] audit write failed")

    def _index(self) -> list[str]:
        return self.store.kv_get("approval:index") or []

    def create(self, chat_id: str, tool: str, summary: str, payload: dict | None = None, task_id: str = "",
               ttl: float = TTL_SECONDS) -> str:
        ids = [i for i in self._index() if self.get(i) and self.get(i)["status"] == "pending"]
        if len(ids) >= MAX_PENDING:
            raise RuntimeError("too many pending approvals; decide or wait for expiry")
        aid = secrets.token_hex(4)
        now = self._clock()
        self.store.kv_set(f"approval:{aid}", {"id": aid, "status": "pending", "chat_id": str(chat_id), "tool": tool,
                                              "summary": summary[:300], "payload": payload or {}, "task_id": task_id,
                                              "created": now, "expires": now + ttl})
        self.store.kv_set("approval:index", (ids + [aid])[-100:])
        self._audit("system", "approval:created", f"id={aid} tool={tool}")
        return aid

    def get(self, aid: str) -> dict | None:
        rec = self.store.kv_get(f"approval:{aid}")
        if rec and rec["status"] == "pending" and rec["expires"] < self._clock():
            rec["status"] = "expired"
            self.store.kv_set(f"approval:{aid}", rec)
            self._audit("system", "approval:expired", f"id={aid} tool={rec['tool']}")
        return rec

    def pending(self) -> list[dict]:
        out = [self.get(i) for i in self._index()]
        return [r for r in out if r and r["status"] == "pending"]

    def resolve(self, aid: str, approve: bool, by_user: str) -> Resolution:
        rec = self.get(aid)
        if rec is None:
            return Resolution("not_found")
        if not owner_id() or str(by_user) != owner_id():
            self._audit(str(by_user), "approval:refused_non_owner", f"id={aid}")
            return Resolution("not_owner", rec)
        if rec["status"] == "expired":
            return Resolution("expired", rec)
        if rec["status"] != "pending":
            return Resolution("already_decided", rec)
        rec["status"] = "approved" if approve else "denied"
        rec["resolved_by"], rec["resolved_at"] = str(by_user), self._clock()
        self.store.kv_set(f"approval:{aid}", rec)
        self._audit(str(by_user), f"approval:{rec['status']}", f"id={aid} tool={rec['tool']}")
        return Resolution("ok", rec, approve)

    @staticmethod
    def keyboard(aid: str) -> dict:
        return {"inline_keyboard": [[{"text": "✅ Approve", "callback_data": f"appr:{aid}:y"},
                                     {"text": "❌ Deny", "callback_data": f"appr:{aid}:n"}]]}

    @staticmethod
    def prompt_text(rec: dict) -> str:
        mins = int(TTL_SECONDS // 60)
        return (f"Approval needed ({rec['tool']}):\n{rec['summary']}\n\n"
                f"This request expires in {mins} minutes. Only you can approve it.")


def parse_callback(data: str) -> tuple[str, bool] | None:
    parts = (data or "").split(":")
    if len(parts) == 3 and parts[0] == "appr" and parts[1].isalnum() and parts[2] in ("y", "n"):
        return parts[1], parts[2] == "y"
    return None


async def send_prompt(client: Any, token: str, chat_id: Any, rec: dict, gate: ApprovalGate) -> bool:
    """Send the approval message with inline buttons. Returns True if Telegram accepted it."""
    from brain.telegram.delivery import API, _post_with_retries

    async def nosleep(_):
        return None
    resp = await _post_with_retries(client, f"{API}/bot{token}/sendMessage",
                                    {"chat_id": chat_id, "text": gate.prompt_text(rec),
                                     "reply_markup": gate.keyboard(rec["id"])}, __import__("asyncio").sleep)
    return bool(resp is not None and resp.is_success)


async def handle_callback(client: Any, token: str, update: dict, gate: ApprovalGate, on_decision=None) -> str:
    """Process a callback_query update. Always answers the callback so the button stops spinning."""
    from brain.telegram.delivery import API

    cq = update.get("callback_query") or {}
    parsed = parse_callback(cq.get("data", ""))
    user = str((cq.get("from") or {}).get("id", ""))
    msg = cq.get("message") or {}
    status, note = "ignored", ""
    if parsed:
        res = gate.resolve(parsed[0], parsed[1], user)
        status = res.status
        note = {"ok": "Approved." if res.approved else "Denied.", "expired": "This request expired.",
                "not_found": "Unknown request.", "not_owner": "Only the owner can decide.",
                "already_decided": "Already decided."}[res.status]
        if res.status == "ok" and on_decision is not None:
            try:
                await on_decision(res)
            except Exception:
                logger.exception("[Approvals] decision callback failed")
    try:
        await client.post(f"{API}/bot{token}/answerCallbackQuery",
                          json={"callback_query_id": cq.get("id"), "text": note or "Not recognised."}, timeout=8.0)
        if status in ("ok", "expired", "already_decided") and msg.get("chat", {}).get("id") is not None:
            await client.post(f"{API}/bot{token}/editMessageReplyMarkup",
                              json={"chat_id": msg["chat"]["id"], "message_id": msg.get("message_id"),
                                    "reply_markup": {"inline_keyboard": []}}, timeout=8.0)
    except Exception:
        logger.warning("[Approvals] could not answer callback")
    return status
