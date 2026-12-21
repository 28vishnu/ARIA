"""Phase 6 event & trigger engine: ingest -> prioritize -> deduplicate -> match owner rules -> act, durably.

It extends (does not replace) the existing tick model: ``core.scheduler.run_tick`` calls :func:`engine_jobs` through
``core.proactive.jobs_for``. Everything runs through the existing controls:

* kill switch, quiet hours and the hourly notification budget (``core.governance`` / ``core.scheduler``);
* tool actions go through ``core.tool_runner.run_tool`` (autonomy level, quotas, approval gate, audit);
* approvals use the existing ``core.approvals.ApprovalGate`` and resume via :meth:`EventEngine.on_approval`.

Storage is the document store (Mongo or the SQLite-compatible one): collections ``events``, ``event_dedupe``,
``trigger_rules``. Events survive restarts; work that was mid-flight when the process died is recovered.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import time
import uuid
from typing import Any, Awaitable, Callable

logger = logging.getLogger("aria")

EVENTS, DEDUPE, RULES = "events", "event_dedupe", "trigger_rules"
PRIORITIES = ("low", "normal", "high", "critical")
RANK = {p: i for i, p in enumerate(PRIORITIES)}
ICON = {"low": "ℹ️", "normal": "🔔", "high": "❗", "critical": "🚨"}
MAX_RULES, MAX_BATCH, LEASE_SECONDS = 50, 20, 120
INGEST_PER_HOUR = 500
RETENTION_SECONDS = 14 * 86400
DEFAULTS = {"chat_id": "", "notify_min_priority": "high", "critical_breaks_quiet": False,
            "digest_min_items": 10, "digest_max_age_s": 12 * 3600, "max_attempts": 5}
_TYPE_RE = re.compile(r"^[a-z0-9_.:-]{1,64}$")
_HIGH_WORDS = ("urgent", "asap", "outage", "down", "failed", "failure", "breach", "security", "deadline", "overdue",
               "alert", "critical", "unauthorized")
Send = Callable[[str, str], Awaitable[bool]]
SendApproval = Callable[[str, dict], Awaitable[bool]]


def classify_priority(etype: str, title: str, body: str = "", hint: str | None = None, trusted: bool = False) -> str:
    """Deterministic priority. A caller hint is honoured; 'critical' only from trusted (owner/internal) callers."""
    if hint in RANK and (hint != "critical" or trusted):
        return hint
    text = f"{title} {body}".lower()
    if etype.startswith(("insight.", "digest.")):
        return "low"
    if etype.startswith(("app.down", "monitor.disabled", "security.")) or any(w in text for w in _HIGH_WORDS):
        return "high"
    return "normal"


def _norm(value: Any, limit: int) -> str:
    return re.sub(r"[\x00-\x08\x0b-\x1f]", "", str(value or "")).strip()[:limit]


def _matches(rule: dict, ev: dict) -> bool:
    et = rule.get("event_type", "*")
    if not (et == "*" or et == ev["type"] or (et.endswith(".*") and ev["type"].startswith(et[:-1]))):
        return False
    if RANK[ev["priority"]] < RANK.get(rule.get("min_priority", "low"), 0):
        return False
    for field, cond in (rule.get("match") or {}).items():
        if field.startswith("payload."):
            val = (ev.get("payload") or {}).get(field[8:])
        else:
            val = ev.get(field)
        if isinstance(cond, dict):
            if "contains" in cond and str(cond["contains"]).lower() not in str(val or "").lower():
                return False
            try:
                if "gte" in cond and not float(val) >= float(cond["gte"]):
                    return False
                if "lte" in cond and not float(val) <= float(cond["lte"]):
                    return False
            except (TypeError, ValueError):
                return False
        elif str(val).casefold() != str(cond).casefold():
            return False
    return True


class EventEngine:
    def __init__(self, db: Any, store: Any, *, client: Any = None, clock=time.time) -> None:
        self.db, self.store, self.client, self._clock = db, store, client, clock

    # ------------------------------------------------------------------ settings
    async def settings(self) -> dict:
        from core.proactive import get_settings

        return await get_settings(self.db, "events", DEFAULTS)

    async def set_settings(self, **changes: Any) -> dict:
        from core.proactive import set_settings

        cfg = await self.settings()
        for k, v in changes.items():
            if k not in DEFAULTS:
                raise ValueError(f"unknown setting {k!r}")
            if k == "notify_min_priority" and v not in RANK:
                raise ValueError("notify_min_priority must be one of " + ", ".join(PRIORITIES))
            cfg[k] = v
        await set_settings(self.db, "events", cfg)
        return cfg

    def _audit(self, action: str, detail: str) -> None:
        try:
            self.store.audit("event_engine", action, detail[:300])
        except Exception:
            logger.exception("[Events] audit failed")

    # ------------------------------------------------------------------ ingest / dedupe
    async def _claim_dedupe(self, key: str, window: float, now: float, meta: dict) -> bool:
        col = self.db[DEDUPE]
        cur = await col.find_one({"_id": key})
        if cur:
            if now - float(cur.get("at", 0)) < window:
                await col.update_one({"_id": key}, {"$inc": {"count": 1}, "$set": {"last": now}})
                return False
            await col.update_one({"_id": key}, {"$set": {"at": now, "last": now, "count": 1, **meta}})
            return True
        try:
            await col.insert_one({"_id": key, "at": now, "last": now, "count": 1, **meta})
            return True
        except Exception:
            return False

    async def ingest(self, etype: str, source: str, title: str, body: str = "", *, priority: str | None = None,
                     payload: dict | None = None, dedupe_key: str | None = None, trusted: bool = False,
                     chat_id: str = "") -> dict:
        from brain.research.web_research import sanitize_untrusted_text

        etype, source = _norm(etype, 64).lower(), _norm(source, 64)
        if not _TYPE_RE.match(etype) or not source:
            return {"accepted": False, "reason": "invalid_type_or_source"}
        title_s, t_flag = sanitize_untrusted_text(_norm(title, 200))
        body_s, b_flag = sanitize_untrusted_text(_norm(body, 1000))
        if not title_s:
            return {"accepted": False, "reason": "empty_title"}
        now = self._clock()
        if await self.db[EVENTS].count_documents({"created": {"$gte": now - 3600}}) >= INGEST_PER_HOUR:
            return {"accepted": False, "reason": "ingest_rate_limited"}
        prio = classify_priority(etype, title_s, body_s, priority, trusted)
        key = dedupe_key or hashlib.sha256(f"{etype}|{source}|{title_s}".encode()).hexdigest()[:24]
        window = 300 if prio == "critical" else 3600
        if not await self._claim_dedupe(key, window, now, {"etype": etype, "title": title_s[:120], "priority": prio}):
            return {"accepted": False, "reason": "duplicate", "dedupe_key": key}
        safe_payload = {str(k)[:40]: (v if isinstance(v, (int, float, bool)) else str(v)[:200])
                        for k, v in list((payload or {}).items())[:20]}
        eid = uuid.uuid4().hex[:12]
        await self.db[EVENTS].insert_one({
            "_id": eid, "id": eid, "type": etype, "source": source, "title": title_s, "body": body_s,
            "priority": prio, "payload": safe_payload, "dedupe_key": key, "status": "new", "attempts": 0,
            "created": now, "next_attempt": now, "chat_id": str(chat_id or ""),
            "untrusted_flag": bool(t_flag or b_flag)})
        return {"accepted": True, "id": eid, "priority": prio, "dedupe_key": key}

    # ------------------------------------------------------------------ rules (owner-controlled)
    async def add_rule(self, name: str, event_type: str, action: dict, *, match: dict | None = None,
                       min_priority: str = "low", chat_id: str = "", cooldown_s: int = 0, by: str = "owner") -> str:
        name = _norm(name, 60)
        if not name:
            raise ValueError("rule name is required")
        if min_priority not in RANK:
            raise ValueError("min_priority must be one of " + ", ".join(PRIORITIES))
        if event_type != "*" and not _TYPE_RE.match(event_type.rstrip("*") + "x"):
            raise ValueError("invalid event_type")
        kind = (action or {}).get("kind")
        if kind not in ("notify", "digest", "tool"):
            raise ValueError("action.kind must be notify, digest or tool")
        if kind == "tool":
            from core.builtin_tools import register_builtin
            from core.tool_registry import REGISTRY

            register_builtin()
            if REGISTRY.get(str(action.get("tool", ""))) is None:
                raise ValueError(f"unknown tool {action.get('tool')!r}")
            action = {"kind": "tool", "tool": str(action["tool"]), "args": dict(action.get("args") or {})}
        else:
            action = {"kind": kind}
        if len(await self.db[RULES].find({}).to_list(MAX_RULES + 1)) >= MAX_RULES:
            raise ValueError(f"at most {MAX_RULES} rules")
        rid = uuid.uuid4().hex[:6]
        await self.db[RULES].insert_one({"_id": rid, "rid": rid, "name": name, "event_type": event_type,
                                         "match": dict(match or {}), "min_priority": min_priority, "action": action,
                                         "enabled": True, "chat_id": str(chat_id or ""), "cooldown_s": int(cooldown_s),
                                         "last_fired": 0, "created": self._clock()})
        self._audit("rule:add", f"rid={rid} name={name} type={event_type} action={kind} by={by}")
        return rid

    async def list_rules(self) -> list[dict]:
        return sorted(await self.db[RULES].find({}).to_list(MAX_RULES + 1), key=lambda r: r["created"])

    async def set_rule_enabled(self, rid: str, enabled: bool) -> bool:
        res = await self.db[RULES].update_one({"_id": rid}, {"$set": {"enabled": bool(enabled)}})
        self._audit("rule:enable" if enabled else "rule:disable", f"rid={rid}")
        return bool(getattr(res, "matched_count", 0))

    async def remove_rule(self, rid: str) -> bool:
        res = await self.db[RULES].delete_one({"_id": rid})
        self._audit("rule:remove", f"rid={rid}")
        return bool(getattr(res, "deleted_count", 0))

    # ------------------------------------------------------------------ recovery / lifecycle
    async def recover(self, now: float | None = None) -> int:
        """Events whose worker died mid-flight (expired lease) go back to the queue. Idempotent."""
        now = self._clock() if now is None else now
        stale = await self.db[EVENTS].find({"status": "processing", "lease_until": {"$lt": now}}).to_list(200)
        for ev in stale:
            await self.db[EVENTS].update_one({"_id": ev["_id"]}, {"$set": {"status": "new", "next_attempt": now}})
        if stale:
            self._audit("recover", f"requeued={len(stale)}")
        return len(stale)

    async def prune(self, now: float | None = None) -> int:
        now = self._clock() if now is None else now
        n = 0
        for st in ("notified", "digested", "suppressed", "handled", "denied", "dead"):
            for ev in await self.db[EVENTS].find({"status": st, "created": {"$lt": now - RETENTION_SECONDS}}).to_list(200):
                await self.db[EVENTS].delete_one({"_id": ev["_id"]})
                n += 1
        for d in await self.db[DEDUPE].find({"last": {"$lt": now - 2 * 86400}}).to_list(200):
            await self.db[DEDUPE].delete_one({"_id": d["_id"]})
        return n

    # ------------------------------------------------------------------ delivery gates
    def _gate(self, now: float, ev: dict, cfg: dict) -> str | None:
        """None = may notify now, else the reason to defer (never drop)."""
        from core.governance import Governance
        from core.scheduler import notify_budget_ok

        gov = Governance(self.store)
        if gov.kill_state():
            return "kill_switch"
        critical_ok = ev["priority"] == "critical" and cfg.get("critical_breaks_quiet")
        if gov.quiet_now() and not critical_ok:
            return "quiet_hours"
        if not critical_ok and not notify_budget_ok(self.store, now):
            return "rate_limit"
        return None

    def _consume(self, now: float) -> None:
        from core.scheduler import notify_budget_ok

        notify_budget_ok(self.store, now, consume=True)

    @staticmethod
    def _text(ev: dict) -> str:
        flag = " (contains text that looks like instructions; treated as data)" if ev.get("untrusted_flag") else ""
        body = f"\n{ev['body'][:300]}" if ev.get("body") else ""
        return f"{ICON[ev['priority']]} [{ev['priority']}] {ev['title']}{body}\nSource: {ev['source']}{flag}"

    async def _chat(self, ev: dict, rule: dict | None, cfg: dict) -> str:
        from core.approvals import owner_id

        return str((rule or {}).get("chat_id") or ev.get("chat_id") or cfg.get("chat_id") or owner_id() or "")

    # ------------------------------------------------------------------ processing
    async def process(self, send: Send, send_approval: SendApproval | None = None, *, budget_s: float = 6.0) -> dict:
        from core.governance import Governance

        rep = {"notified": 0, "digested": 0, "deferred": 0, "retry": 0, "dead": 0, "awaiting_approval": 0,
               "suppressed": 0, "handled": 0, "recovered": 0, "stopped": False}
        if Governance(self.store).kill_state():
            rep["stopped"] = True
            return rep
        now, start = self._clock(), time.monotonic()
        rep["recovered"] = await self.recover(now)
        cfg = await self.settings()
        rules = [r for r in await self.list_rules() if r.get("enabled")]
        due = await self.db[EVENTS].find({"status": "new", "next_attempt": {"$lte": now}}).to_list(MAX_BATCH * 5)
        due.sort(key=lambda e: (-RANK[e["priority"]], e["created"]))
        for ev in due[:MAX_BATCH]:
            if time.monotonic() - start > budget_s:
                break
            await self.db[EVENTS].update_one({"_id": ev["_id"]}, {"$set": {"status": "processing",
                                                                            "lease_until": now + LEASE_SECONDS}})
            try:
                outcome = await self._handle(ev, rules, cfg, now, send, send_approval)
            except Exception:
                logger.exception("[Events] handler crashed for %s", ev["id"])
                outcome = "retry"
            rep[outcome] = rep.get(outcome, 0) + 1
            await self._settle(ev, outcome, now, cfg)
        rep["dead"] += 0
        return rep

    async def _settle(self, ev: dict, outcome: str, now: float, cfg: dict) -> None:
        col = self.db[EVENTS]
        if outcome == "deferred":
            await col.update_one({"_id": ev["_id"]}, {"$set": {"status": "new", "next_attempt": now + 120}})
        elif outcome == "retry":
            attempts = int(ev.get("attempts", 0)) + 1
            if attempts >= int(cfg["max_attempts"]):
                await col.update_one({"_id": ev["_id"]}, {"$set": {"status": "dead", "attempts": attempts}})
                self._audit("event:dead", f"id={ev['id']} type={ev['type']}")
            else:
                await col.update_one({"_id": ev["_id"]}, {"$set": {"status": "new", "attempts": attempts,
                                                                    "next_attempt": now + min(3600, 30 * 2 ** attempts)}})

    async def _handle(self, ev: dict, rules: list[dict], cfg: dict, now: float, send: Send,
                      send_approval: SendApproval | None) -> str:
        col = self.db[EVENTS]
        matched = [r for r in rules if _matches(r, ev) and now - float(r.get("last_fired", 0)) >= int(r.get("cooldown_s", 0))]
        actions = [(r, r["action"]) for r in matched] or [
            (None, {"kind": "notify" if RANK[ev["priority"]] >= RANK[cfg["notify_min_priority"]] else "digest"})]
        outcome = "suppressed"
        for rule, act in actions:
            kind = act["kind"]
            chat = await self._chat(ev, rule, cfg)
            if kind == "digest":
                await col.update_one({"_id": ev["_id"]}, {"$set": {"status": "digest_pending"}})
                outcome = "digested" if outcome == "suppressed" else outcome
                continue
            if not chat:
                return "retry"
            if kind == "notify":
                why = self._gate(now, ev, cfg)
                if why:
                    return "deferred"
                if not await send(chat, self._text(ev)):
                    return "retry"
                self._consume(now)
                await col.update_one({"_id": ev["_id"]}, {"$set": {"status": "notified", "notified_at": now}})
                outcome = "notified"
            elif kind == "tool":
                res = await self._run_tool_action(ev, rule, act, chat, now, send, send_approval, cfg)
                if res in ("deferred", "retry"):
                    return res
                outcome = res
            if rule is not None:
                await self.db[RULES].update_one({"_id": rule["_id"]}, {"$set": {"last_fired": now}})
        if outcome == "suppressed":
            await col.update_one({"_id": ev["_id"]}, {"$set": {"status": "suppressed"}})
        return outcome

    async def _run_tool_action(self, ev: dict, rule: dict | None, act: dict, chat: str, now: float, send: Send,
                               send_approval: SendApproval | None, cfg: dict) -> str:
        from core.approvals import ApprovalGate
        from core.builtin_tools import register_builtin
        from core.tool_runner import ToolContext, run_tool

        register_builtin()
        col = self.db[EVENTS]
        rid = (rule or {}).get("rid", "default")
        ctx = ToolContext(self.store, chat, initiator="autonomous", subject=f"rule:{rid}",
                          extra={"db": self.db, "http": self.client})
        res = await run_tool(act["tool"], act.get("args", {}), ctx)
        if res.status == "needs_approval":
            await col.update_one({"_id": ev["_id"]}, {"$set": {
                "status": "awaiting_approval", "approval_id": res.approval_id,
                "pending_action": {"tool": act["tool"], "args": act.get("args", {}), "rid": rid, "chat": chat}}})
            if send_approval is not None:
                rec = ApprovalGate(self.store).get(res.approval_id)
                if rec is not None:
                    await send_approval(chat, rec)
            return "awaiting_approval"
        if res.status == "denied":
            await col.update_one({"_id": ev["_id"]}, {"$set": {"status": "denied", "result": res.reason[:200]}})
            return "suppressed"
        if res.status != "ok":
            return "retry"
        why = self._gate(now, ev, cfg)
        text = f"{self._text(ev)}\n→ {act['tool']}: {json.dumps(res.output, default=str)[:300]}"
        if why is None and await send(chat, text):
            self._consume(now)
        await col.update_one({"_id": ev["_id"]}, {"$set": {"status": "handled", "handled_at": now}})
        return "handled"

    async def on_approval(self, res: Any) -> str | None:
        """Resume an owner-approved event action (called from the existing approval callback)."""
        from core.builtin_tools import register_builtin
        from core.tool_runner import ToolContext, run_tool

        rec = getattr(res, "approval", None) or {}
        ev = await self.db[EVENTS].find_one({"approval_id": rec.get("id"), "status": "awaiting_approval"})
        if ev is None:
            return None
        if not getattr(res, "approved", False):
            await self.db[EVENTS].update_one({"_id": ev["_id"]}, {"$set": {"status": "denied", "result": "owner denied"}})
            return f"Cancelled: {ev['title'][:80]}"
        pa = ev["pending_action"]
        register_builtin()
        ctx = ToolContext(self.store, pa["chat"], initiator="autonomous", subject=f"rule:{pa['rid']}",
                          approval_id=rec["id"], extra={"db": self.db, "http": self.client})
        out = await run_tool(pa["tool"], pa["args"], ctx)
        ok = out.status == "ok"
        await self.db[EVENTS].update_one({"_id": ev["_id"]}, {"$set": {
            "status": "handled" if ok else "failed", "result": (json.dumps(out.output, default=str) if ok else out.reason)[:300]}})
        return (f"Done: {pa['tool']} for “{ev['title'][:60]}”: {json.dumps(out.output, default=str)[:300]}"
                if ok else f"The approved action could not run: {out.reason}")

    # ------------------------------------------------------------------ digest, insights, status
    async def flush_digest(self, send: Send) -> int:
        now, cfg = self._clock(), await self.settings()
        pending = await self.db[EVENTS].find({"status": "digest_pending"}).to_list(200)
        if not pending:
            return 0
        oldest = min(e["created"] for e in pending)
        if len(pending) < int(cfg["digest_min_items"]) and now - oldest < int(cfg["digest_max_age_s"]):
            return 0
        probe = {"priority": "low"}
        chat = await self._chat({}, None, cfg)
        if not chat or self._gate(now, probe, cfg):
            return 0
        by_type: dict[str, int] = {}
        for e in pending:
            by_type[e["type"]] = by_type.get(e["type"], 0) + 1
        lines = [f"• {n}× {t}" for t, n in sorted(by_type.items(), key=lambda kv: -kv[1])[:10]]
        sample = "\n".join(f"  - {e['title'][:80]}" for e in sorted(pending, key=lambda e: -e["created"])[:5])
        if not await send(chat, f"🗞️ Event digest ({len(pending)} items)\n" + "\n".join(lines) + "\nLatest:\n" + sample):
            return 0
        self._consume(now)
        for e in pending:
            await self.db[EVENTS].update_one({"_id": e["_id"]}, {"$set": {"status": "digested", "digest_at": now}})
        return len(pending)

    async def generate_insights(self) -> int:
        """Proactive insights from stored history: repeated events and permanently failed events."""
        now, made = self._clock(), 0
        day = time.strftime("%Y-%m-%d", time.gmtime(now))
        for d in await self.db[DEDUPE].find({"last": {"$gte": now - 86400}}).to_list(200):
            if int(d.get("count", 0)) >= 3 and not str(d.get("etype", "")).startswith("insight."):
                r = await self.ingest("insight.repeat", "engine", f"“{d.get('title', '')[:80]}” happened {d['count']} times",
                                      dedupe_key=f"insight:{d['_id']}:{day}", trusted=True)
                made += int(r["accepted"])
        dead = await self.db[EVENTS].find({"status": "dead", "created": {"$gte": now - 86400}}).to_list(50)
        if dead:
            r = await self.ingest("insight.dead", "engine", f"{len(dead)} event(s) could not be processed today",
                                  dedupe_key=f"insight:dead:{day}:{len(dead)}", priority="high", trusted=True)
            made += int(r["accepted"])
        return made

    async def list_events(self, status: str | None = None, limit: int = 30) -> list[dict]:
        flt = {"status": status} if status else {}
        docs = await self.db[EVENTS].find(flt).to_list(1000)
        return sorted(docs, key=lambda e: -e["created"])[: max(1, min(int(limit), 200))]

    async def status(self) -> dict:
        now = self._clock()
        docs = await self.db[EVENTS].find({}).to_list(2000)
        counts: dict[str, int] = {}
        for e in docs:
            counts[e["status"]] = counts.get(e["status"], 0) + 1
        queued = [e["created"] for e in docs if e["status"] == "new"]
        stale = sum(1 for e in docs if e["status"] == "processing" and e.get("lease_until", 0) < now)
        return {"counts": counts, "total": len(docs), "stale_leases": stale, "dead": counts.get("dead", 0),
                "oldest_queued_age_s": int(now - min(queued)) if queued else 0,
                "rules": len(await self.list_rules())}


def engine_jobs(db: Any, client: Any, store: Any, send: Send, send_approval: SendApproval | None = None) -> list:
    """Tick jobs (see core.proactive.jobs_for): monitors -> insights -> events -> digest -> housekeeping."""
    from core.monitors import MonitorRunner

    eng = EventEngine(db, store, client=client)
    mon = MonitorRunner(db, store, eng, client=client)

    async def monitors_job(_now: float) -> int:
        return (await mon.run_due())["events"]

    async def events_job(now: float) -> int:
        await eng.generate_insights()
        rep = await eng.process(send, send_approval)
        digested = await eng.flush_digest(send)
        if await db["tick_claims"].find_one({"_id": f"events-prune:{int(now // 3600)}"}) is None:
            try:
                await db["tick_claims"].insert_one({"_id": f"events-prune:{int(now // 3600)}", "at": now})
                await eng.prune(now)
            except Exception:
                pass
        return rep["notified"] + rep["handled"] + digested

    return [monitors_job, events_job]
