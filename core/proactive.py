"""Proactive jobs run on each cron tick: daily briefing and owner-enabled READ-ONLY triggers.

* Briefing: time / days / sections are configured by the owner (/briefing). Only configured and connected sources
  are used; everything skipped is listed with the reason. Email follows the privacy setting (subjects by default).
* Triggers (calendar event soon, urgent email) are read-only and run under the autonomy policy: at the default
  level L1 they do NOT run on their own (every action needs the owner's yes/no); the owner raises the level with
  /autonomy trigger:<name> 2. All sends respect quiet hours and the hourly notification limit.
* Every job is idempotent (claim keys) so repeated or overlapping ticks never send twice.
"""
from __future__ import annotations

import hashlib
import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from core import email_intel
from core.governance import Governance
from core.scheduler import Scheduler, notify_budget_ok
from core.timeparse import now_local, tz

logger = logging.getLogger("aria")
SETTINGS = "settings"
SECTIONS = ("reminders", "calendar", "email")
TRIGGERS = ("calendar_soon", "urgent_email")


async def get_settings(db: Any, name: str, default: dict) -> dict:
    d = await db[SETTINGS].find_one({"name": name})
    return {**default, **(d or {}).get("value", {})}


async def set_settings(db: Any, name: str, value: dict) -> None:
    await db[SETTINGS].update_one({"name": name}, {"$set": {"name": name, "value": value}}, upsert=True)


BRIEFING_DEFAULT = {"enabled": False, "time": "08:00", "days": "daily", "sections": list(SECTIONS), "chat_id": ""}


async def build_briefing(db: Any, client: Any, store: Any, chat_id: str, sections: list[str]) -> str:
    from core.builtin_tools import register_builtin
    from core.tool_runner import ToolContext, run_tool

    register_builtin()
    ctx = ToolContext(store, chat_id, extra={"db": db, "http": client})
    prefs = store.kv_get("privacy:services") or {}
    email_mode = (store.kv_get("privacy:email") or {}).get("list", "subjects")
    now = now_local()
    lines, skipped = [f"Good morning. Your briefing for {now.strftime('%A %d %B')}:"], []
    if "reminders" in sections:
        day_end = (now.replace(hour=23, minute=59)).astimezone(timezone.utc).timestamp()
        items = [r for r in await Scheduler(db).list(chat_id) if r["when"] <= day_end]
        lines.append("Reminders today:\n" + "\n".join(f"• {datetime.fromtimestamp(r['when'], tz()).strftime('%H:%M')} {r['text']}" for r in items)
                     if items else "Reminders today: none.")
    if "calendar" in sections:
        if prefs.get("calendar") is False:
            skipped.append("calendar (switched off in /privacy)")
        else:
            res = await run_tool("calendar.events", {"time_min": now.astimezone(timezone.utc).isoformat(),
                                                     "time_max": (now + timedelta(hours=24)).astimezone(timezone.utc).isoformat()}, ctx)
            if res.status == "ok":
                ev = res.output["events"]
                lines.append("Calendar, next 24 hours:\n" + "\n".join(f"• {e['start'][11:16] or 'all day'} {e['title']}" for e in ev) if ev
                             else "Calendar, next 24 hours: nothing scheduled.")
            else:
                skipped.append(f"calendar ({res.reason})")
    if "email" in sections:
        if prefs.get("gmail") is False or email_mode == "off":
            skipped.append("email (switched off in /privacy)")
        else:
            res = await run_tool("gmail.search", {"query": "is:unread newer_than:1d", "limit": 10}, ctx)
            if res.status == "ok":
                msgs = res.output["messages"]
                urgent = [m for m in msgs if email_intel.urgency(m["subject"], m["snippet"])[0] == "high"]
                head = f"Email: {len(msgs)} unread in the last day" + (f", {len(urgent)} look urgent" if urgent else "") + "."
                body = "\n".join(f"{'❗' if m in urgent else '•'} {m['subject']} ({m['from'].split('<')[0].strip()})"
                                 + (f"\n   {m['snippet'][:90]}" if email_mode == "summaries" else "") for m in msgs[:6])
                lines.append(head + ("\n" + body if body else ""))
            else:
                skipped.append(f"email ({res.reason})")
    if skipped:
        lines.append("Skipped: " + "; ".join(skipped) + ".")
    return "\n\n".join(lines)


def _due_today(cfg: dict, now: datetime) -> bool:
    if cfg["days"] == "weekdays" and now.weekday() >= 5:
        return False
    try:
        h, m = (int(x) for x in cfg["time"].split(":"))
    except ValueError:
        return False
    return (now.hour, now.minute) >= (h, m)


def jobs_for(db: Any, client: Any, store: Any, send) -> list:
    sched = Scheduler(db)
    gov = Governance(store)

    async def briefing(now_ts: float) -> int:
        cfg = await get_settings(db, "briefing", BRIEFING_DEFAULT)
        if not cfg["enabled"] or not cfg["chat_id"]:
            return 0
        now = now_local(now_ts)
        if not _due_today(cfg, now) or gov.quiet_now() or not notify_budget_ok(store, now_ts):
            return 0
        if not await sched.claim(f"briefing:{now.date().isoformat()}"):
            return 0
        text = await build_briefing(db, client, store, cfg["chat_id"], cfg["sections"])
        if await send(cfg["chat_id"], text):
            notify_budget_ok(store, now_ts, consume=True)
            return 1
        await db["tick_claims"].delete_one({"_id": f"briefing:{now.date().isoformat()}"})
        return 0

    async def triggers(now_ts: float) -> int:
        cfg = await get_settings(db, "triggers", {"calendar_soon": False, "urgent_email": False, "chat_id": ""})
        chat = cfg.get("chat_id")
        if not chat or not any(cfg.get(t) for t in TRIGGERS):
            return 0
        sent = 0
        from core.builtin_tools import register_builtin
        from core.tool_runner import ToolContext, run_tool

        register_builtin()
        for name in TRIGGERS:
            if not cfg.get(name):
                continue
            subject = f"trigger:{name}"
            decision = gov.decide(subject, "gmail.search" if name == "urgent_email" else "calendar.events", "read",
                                  initiator="autonomous", reversible=True, kind="tool")
            if not decision.allowed:
                day = datetime.fromtimestamp(now_ts, timezone.utc).strftime("%Y-%m-%d")
                if await sched.claim(f"trigger-hint:{name}:{day}") and notify_budget_ok(store, now_ts) and not gov.quiet_now():
                    await send(chat, f"The “{name}” trigger is enabled but paused: {decision.reason}. Send "
                                     f"/autonomy {subject} 2 to let it run on its own (read-only), or /triggers {name} off.")
                    notify_budget_ok(store, now_ts, consume=True)
                continue
            if gov.quiet_now() or not notify_budget_ok(store, now_ts):
                continue
            ctx = ToolContext(store, chat, initiator="autonomous", subject=subject, extra={"db": db, "http": client})
            if name == "calendar_soon":
                res = await run_tool("calendar.events", {"time_min": datetime.fromtimestamp(now_ts, timezone.utc).isoformat(),
                                                         "time_max": datetime.fromtimestamp(now_ts + 1800, timezone.utc).isoformat()}, ctx)
                for e in (res.output["events"] if res.status == "ok" else []):
                    key = "calsoon:" + hashlib.sha256(f"{e['start']}{e['title']}".encode()).hexdigest()[:16]
                    if await sched.claim(key) and await send(chat, f"📅 Starting soon: {e['title']} at {e['start'][11:16]}"):
                        notify_budget_ok(store, now_ts, consume=True)
                        sent += 1
            else:
                res = await run_tool("gmail.search", {"query": "is:unread newer_than:1h", "limit": 10}, ctx)
                for m in (res.output["messages"] if res.status == "ok" else []):
                    if email_intel.urgency(m["subject"], m["snippet"])[0] == "high" and await sched.claim(f"urgentmail:{m['id']}"):
                        if await send(chat, f"❗ Urgent email from {m['from'].split('<')[0].strip()}: {m['subject']}"):
                            notify_budget_ok(store, now_ts, consume=True)
                            sent += 1
        return sent

    jobs = [briefing, triggers]
    try:     # Phase 6: owner-authorized monitors + event engine (rules, dedupe, digest, insights, recovery)
        from core.approvals import ApprovalGate, send_prompt
        from core.configuration import load_config
        from core.event_engine import engine_jobs

        token = load_config().telegram_token

        async def send_approval(chat: str, rec: dict) -> bool:
            return bool(token) and await send_prompt(client, token, chat, rec, ApprovalGate(store))

        jobs += engine_jobs(db, client, store, send, send_approval)
    except Exception:
        logger.exception("[Proactive] event engine jobs unavailable")
    return jobs
