"""Reminders + tick-driven proactive work for a sleeping free-tier service.

Render free spins down when idle, so nothing runs by itself. An external scheduler (cron-job.org, UptimeRobot,
GitHub Actions cron) calls POST /internal/cron/tick with the header X-Cron-Secret. Each tick:
  * is idempotent (every due item is claimed with a unique key before it is sent, so repeated ticks never double-send),
  * is fast (bounded item count and time budget),
  * respects quiet hours (deferred, never dropped), a per-hour notification limit, and the kill switch.
Data lives in the document store (external MongoDB when configured, otherwise ephemeral SQLite: /status warns).
"""
from __future__ import annotations

import logging
import secrets
import time
from typing import Any, Awaitable, Callable

logger = logging.getLogger("aria")
REMINDERS, CLAIMS = "reminders", "tick_claims"
MAX_PER_TICK = 20
TICK_BUDGET_SECONDS = 8.0
MAX_REMINDERS_PER_CHAT = 50


class Scheduler:
    def __init__(self, db: Any, clock=time.time) -> None:
        self.db, self._clock = db, clock

    async def add_reminder(self, chat_id: str, text: str, when_ts: float) -> str | None:
        if await self.db[REMINDERS].count_documents({"chat_id": str(chat_id), "status": "pending"}) >= MAX_REMINDERS_PER_CHAT:
            return None
        rid = secrets.token_hex(3)
        await self.db[REMINDERS].insert_one({"rid": rid, "chat_id": str(chat_id), "text": text[:300], "when": when_ts,
                                             "status": "pending", "created": self._clock()})
        return rid

    async def list(self, chat_id: str) -> list[dict]:
        docs = await self.db[REMINDERS].find({"chat_id": str(chat_id), "status": "pending"}).to_list(100)
        return sorted(docs, key=lambda d: d["when"])

    async def cancel(self, chat_id: str, rid: str) -> bool:
        d = await self.db[REMINDERS].find_one({"chat_id": str(chat_id), "rid": rid, "status": "pending"})
        if not d:
            return False
        await self.db[REMINDERS].update_one({"_id": d["_id"]}, {"$set": {"status": "cancelled"}})
        return True

    async def due(self, now: float) -> list[dict]:
        docs = await self.db[REMINDERS].find({"status": "pending", "when": {"$lte": now}}).to_list(MAX_PER_TICK * 2)
        return sorted(docs, key=lambda d: d["when"])[:MAX_PER_TICK]

    async def claim(self, key: str) -> bool:
        """Atomic-enough single claim: the second insert of the same _id fails (duplicate key)."""
        try:
            await self.db[CLAIMS].insert_one({"_id": key, "at": self._clock()})
            return True
        except Exception:
            return False


Send = Callable[[str, str], Awaitable[bool]]


def notify_budget_ok(store: Any, now: float, consume: bool = False) -> bool:
    """Per-hour Telegram notification limit (JARVIS_NOTIFY_PER_HOUR, default 6), shared by every proactive sender."""
    import os

    key = f"notify:{int(now // 3600)}"
    used = store.kv_get(key) or 0
    if used >= int(os.getenv("JARVIS_NOTIFY_PER_HOUR", "6") or 6):
        return False
    if consume:
        store.kv_set(key, used + 1)
    return True


async def run_tick(sched: Scheduler, send: Send, store: Any, extra_jobs: list | None = None) -> dict:
    """One idempotent tick. Returns counts only (no content)."""
    from core.governance import Governance

    gov = Governance(store)
    now, start = sched._clock(), time.monotonic()
    rep = {"sent": 0, "deferred_quiet": 0, "deferred_rate": 0, "already_claimed": 0, "failed": 0, "stopped": False, "jobs": 0}
    if gov.kill_state():
        rep["stopped"] = True
        return rep
    if gov.quiet_now():
        rep["deferred_quiet"] = len(await sched.due(now))
    else:
        for r in await sched.due(now):
            if time.monotonic() - start > TICK_BUDGET_SECONDS:
                break
            if not notify_budget_ok(store, now):
                rep["deferred_rate"] += 1
                continue
            if not await sched.claim(f"reminder:{r['rid']}:{int(r['when'])}"):
                rep["already_claimed"] += 1
                continue
            ok = await send(r["chat_id"], f"⏰ Reminder: {r['text']}")
            if ok:
                await sched.db[REMINDERS].update_one({"_id": r["_id"]}, {"$set": {"status": "sent", "sent_at": now}})
                notify_budget_ok(store, now, consume=True)
                rep["sent"] += 1
            else:
                await sched.db[CLAIMS].delete_one({"_id": f"reminder:{r['rid']}:{int(r['when'])}"})   # retry next tick
                rep["failed"] += 1
    for job in extra_jobs or []:          # briefings and triggers (R8b) plug in here
        if time.monotonic() - start > TICK_BUDGET_SECONDS:
            break
        try:
            rep["jobs"] += int(await job(now) or 0)
        except Exception:
            logger.exception("[Scheduler] job failed")
    gov.audit("scheduler", "tick", f"sent={rep['sent']} quiet={rep['deferred_quiet']} rate={rep['deferred_rate']}")
    return rep
