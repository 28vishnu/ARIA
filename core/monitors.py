"""Phase 6 owner-authorized monitors: file, application (URL health) and email.

Monitors only OBSERVE and emit events into :class:`core.event_engine.EventEngine`; they never modify anything.

Authorization model
* A monitor exists only because the owner created it (REST/Telegram, audited with who created it).
* ``file``: the root must be inside an owner-allowed root (``JARVIS_MONITOR_FILE_ROOTS``, ``os.pathsep``-separated,
  plus ``<data_dir>/monitored``). Only metadata (name, size, mtime) is read; symlinks that escape the root are ignored.
* ``app``: public http(s) URLs only (same SSRF-safe fetcher as web research: no private/loopback/metadata hosts).
* ``email``: read-only ``gmail.search`` through ``core.tool_runner`` as autonomous subject ``monitor:<name>``, so the
  autonomy level, quotas, privacy settings and audit apply. At the default level L1 it stays paused (needs the owner's
  yes/no) exactly like the existing ``urgent_email`` trigger.

Lifecycle: per-monitor lease (a crashed run is recovered), exponential backoff on failure, automatic disable after
repeated failures with a ``monitor.disabled`` event, bounded files scanned and bounded run time.
"""
from __future__ import annotations

import asyncio
import fnmatch
import logging
import os
import time
import uuid
from pathlib import Path
from typing import Any, Awaitable, Callable

logger = logging.getLogger("aria")

MONITORS = "monitors"
KINDS = ("file", "app", "email")
MAX_MONITORS, MIN_INTERVAL, MAX_FILES, MAX_FAILURES = 20, 60, 500, 5
RUN_TIMEOUT, LEASE_SECONDS = 15.0, 60
Fetcher = Callable[[str], Awaitable[tuple[bool, str, str]]]


def allowed_file_roots() -> list[Path]:
    roots = [Path(p).expanduser() for p in os.getenv("JARVIS_MONITOR_FILE_ROOTS", "").split(os.pathsep) if p.strip()]
    try:
        from core import paths

        roots.append(paths.data_dir() / "monitored")
    except Exception:
        pass
    return [r.resolve() for r in roots]


def _under(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def validate_config(kind: str, config: dict) -> dict:
    """Return a normalized config or raise ValueError. Authorization is enforced here, not at run time only."""
    if kind == "file":
        root = Path(str(config.get("root", ""))).expanduser()
        if not str(config.get("root", "")).strip():
            raise ValueError("file monitor needs a root folder")
        if not any(_under(root, allowed) for allowed in allowed_file_roots()):
            raise ValueError("that folder is not an authorized monitor root; add it to JARVIS_MONITOR_FILE_ROOTS first")
        pattern = str(config.get("pattern", "*"))[:100] or "*"
        if "/" in pattern or "\\" in pattern or ".." in pattern:
            raise ValueError("pattern must be a simple file-name pattern such as *.pdf")
        return {"root": str(root.resolve()), "pattern": pattern}
    if kind == "app":
        from brain.research.web_research import validate_public_url

        url = str(config.get("url", "")).strip()
        ok, why = validate_public_url(url)
        if not ok:
            raise ValueError(f"url rejected: {why}")
        return {"url": url}
    if kind == "email":
        q = str(config.get("query") or "is:unread newer_than:1h")[:200]
        return {"query": q}
    raise ValueError("kind must be one of " + ", ".join(KINDS))


class MonitorRunner:
    def __init__(self, db: Any, store: Any, engine: Any, *, client: Any = None, fetcher: Fetcher | None = None,
                 clock=time.time) -> None:
        self.db, self.store, self.engine, self.client, self._clock = db, store, engine, client, clock
        self._fetcher = fetcher

    # ------------------------------------------------------------------ management (owner only)
    async def add(self, kind: str, name: str, config: dict, *, interval_s: int = 300, chat_id: str = "",
                  by: str) -> str:
        if not by:
            raise ValueError("a monitor must be authorized by the owner")
        name = " ".join(str(name or "").split())[:60]
        if not name:
            raise ValueError("monitor name is required")
        cfg = validate_config(kind, config)
        if len(await self.db[MONITORS].find({}).to_list(MAX_MONITORS + 1)) >= MAX_MONITORS:
            raise ValueError(f"at most {MAX_MONITORS} monitors")
        mid = uuid.uuid4().hex[:6]
        now = self._clock()
        await self.db[MONITORS].insert_one({
            "_id": mid, "mid": mid, "kind": kind, "name": name, "config": cfg,
            "interval_s": max(MIN_INTERVAL, int(interval_s)), "enabled": True, "chat_id": str(chat_id or ""),
            "state": {}, "failures": 0, "next_run": now, "lease_until": 0, "authorized_by": str(by), "created": now})
        self.store.audit(str(by), "monitor:add", f"mid={mid} kind={kind} name={name}")
        return mid

    async def list(self) -> list[dict]:
        return sorted(await self.db[MONITORS].find({}).to_list(MAX_MONITORS + 1), key=lambda m: m["created"])

    async def set_enabled(self, mid: str, enabled: bool, by: str) -> bool:
        res = await self.db[MONITORS].update_one({"_id": mid}, {"$set": {"enabled": bool(enabled), "failures": 0,
                                                                          "next_run": self._clock()}})
        self.store.audit(str(by), "monitor:enable" if enabled else "monitor:disable", f"mid={mid}")
        return bool(getattr(res, "matched_count", 0))

    async def remove(self, mid: str, by: str) -> bool:
        res = await self.db[MONITORS].delete_one({"_id": mid})
        self.store.audit(str(by), "monitor:remove", f"mid={mid}")
        return bool(getattr(res, "deleted_count", 0))

    # ------------------------------------------------------------------ execution
    async def run_due(self, *, force_id: str | None = None) -> dict:
        from core.governance import Governance

        rep = {"ran": 0, "events": 0, "failed": 0, "recovered": 0, "disabled": 0}
        if Governance(self.store).kill_state():
            return rep
        now = self._clock()
        for m in await self.db[MONITORS].find({}).to_list(MAX_MONITORS + 1):
            if m.get("lease_until", 0) and m["lease_until"] < now and m.get("running"):
                await self.db[MONITORS].update_one({"_id": m["_id"]}, {"$set": {"running": False, "lease_until": 0}})
                rep["recovered"] += 1
                m["running"] = False
            if force_id is not None and m["_id"] != force_id:
                continue
            due = m["enabled"] and not m.get("running") and m["next_run"] <= now
            if force_id is None and not due:
                continue
            await self.db[MONITORS].update_one({"_id": m["_id"]}, {"$set": {"running": True, "lease_until": now + LEASE_SECONDS}})
            try:
                emitted = await asyncio.wait_for(self._run_one(m, now), RUN_TIMEOUT)
                rep["events"] += emitted
                rep["ran"] += 1
                await self.db[MONITORS].update_one({"_id": m["_id"]}, {"$set": {
                    "running": False, "lease_until": 0, "failures": 0, "last_ok": now, "last_error": "",
                    "next_run": now + m["interval_s"]}})
            except Exception as exc:
                rep["failed"] += 1
                failures = int(m.get("failures", 0)) + 1
                disable = failures >= MAX_FAILURES
                await self.db[MONITORS].update_one({"_id": m["_id"]}, {"$set": {
                    "running": False, "lease_until": 0, "failures": failures, "last_error": exc.__class__.__name__,
                    "enabled": not disable, "next_run": now + m["interval_s"] * 2 ** min(failures, 5)}})
                logger.warning("[Monitor] %s failed (%s)", m["name"], exc.__class__.__name__)
                if disable:
                    rep["disabled"] += 1
                    await self.engine.ingest("monitor.disabled", "monitor", f"Monitor “{m['name']}” was disabled after "
                                             f"{failures} failures", f"Last error: {exc.__class__.__name__}",
                                             dedupe_key=f"monitor-disabled:{m['_id']}:{int(now // 86400)}", trusted=True,
                                             chat_id=m.get("chat_id", ""))
        return rep

    async def _run_one(self, m: dict, now: float) -> int:
        fn = {"file": self._file, "app": self._app, "email": self._email}[m["kind"]]
        state, events = await fn(m, now)
        await self.db[MONITORS].update_one({"_id": m["_id"]}, {"$set": {"state": state}})
        emitted = 0
        for ev in events:
            r = await self.engine.ingest(**ev, source=f"monitor:{m['name']}", trusted=True, chat_id=m.get("chat_id", ""))
            emitted += int(r["accepted"])
        return emitted

    # ---- file
    async def _file(self, m: dict, now: float) -> tuple[dict, list[dict]]:
        root = Path(m["config"]["root"])
        if not any(_under(root, a) for a in allowed_file_roots()):
            raise PermissionError("root no longer authorized")
        seen: dict[str, list[int]] = {}
        for entry in sorted(root.iterdir())[:MAX_FILES]:
            if not fnmatch.fnmatch(entry.name, m["config"]["pattern"]) or not entry.is_file() or not _under(entry, root):
                continue
            st = entry.stat()
            seen[entry.name] = [st.st_size, st.st_mtime_ns]
        prev = m.get("state", {}).get("files")
        events: list[dict] = []
        if prev is not None:                        # first run only records the baseline
            for name, sig in seen.items():
                if name not in prev:
                    events.append(dict(etype="file.created", title=f"New file: {name}", body=f"{sig[0]} bytes",
                                       dedupe_key=f"file:{m['_id']}:{name}:{sig[1]}", payload={"file": name, "size": sig[0]}))
                elif prev[name] != sig:
                    events.append(dict(etype="file.modified", title=f"File changed: {name}", body=f"{sig[0]} bytes",
                                       dedupe_key=f"file:{m['_id']}:{name}:{sig[1]}", payload={"file": name, "size": sig[0]}))
            for name in prev:
                if name not in seen:
                    events.append(dict(etype="file.deleted", title=f"File removed: {name}",
                                       dedupe_key=f"file:{m['_id']}:{name}:gone:{int(now // 60)}", payload={"file": name}))
        return {"files": seen}, events

    # ---- application
    async def _fetch(self, url: str) -> tuple[bool, str, str]:
        if self._fetcher is not None:
            return await self._fetcher(url)
        from brain.research.web_research import WebResearchService

        return await WebResearchService(http_client=self.client).safe_fetch(url)

    async def _app(self, m: dict, now: float) -> tuple[dict, list[dict]]:
        ok, _text, why = await self._fetch(m["config"]["url"])
        st = dict(m.get("state") or {})
        fails = 0 if ok else int(st.get("consecutive_failures", 0)) + 1
        was_down = bool(st.get("down"))
        down = was_down
        events: list[dict] = []
        if not ok and fails >= 2 and not was_down:
            down = True
            events.append(dict(etype="app.down", title=f"{m['name']} is not responding", body=f"Reason: {why}",
                               priority="high", dedupe_key=f"app-down:{m['_id']}:{int(now // 3600)}", payload={"reason": why}))
        elif ok and was_down:
            down = False
            events.append(dict(etype="app.recovered", title=f"{m['name']} is back up", priority="normal",
                               dedupe_key=f"app-up:{m['_id']}:{int(now // 60)}"))
        return {"consecutive_failures": fails, "down": down, "last_ok": ok}, events

    # ---- email
    async def _email(self, m: dict, now: float) -> tuple[dict, list[dict]]:
        from core import email_intel
        from core.builtin_tools import register_builtin
        from core.tool_runner import ToolContext, run_tool

        register_builtin()
        prefs = self.store.kv_get("privacy:services") or {}
        if prefs.get("gmail") is False or (self.store.kv_get("privacy:email") or {}).get("list") == "off":
            return {"paused": "email switched off in /privacy"}, []
        from core.governance import Governance

        decision = Governance(self.store).decide(f"monitor:{m['name']}", "gmail.search", "read", initiator="autonomous",
                                                 reversible=True, kind="tool")
        if not decision.allowed:       # paused, not erroring: never create an approval request on every run
            return {"paused": decision.reason[:120]}, []
        ctx = ToolContext(self.store, m.get("chat_id", ""), initiator="autonomous", subject=f"monitor:{m['name']}",
                          extra={"db": self.db, "http": self.client})
        res = await run_tool("gmail.search", {"query": m["config"]["query"], "limit": 10}, ctx)
        if res.status == "needs_approval" or res.status == "denied":
            return {"paused": res.reason[:120]}, []
        if res.status != "ok":
            raise RuntimeError(res.status)
        events = []
        for msg in res.output["messages"]:
            if email_intel.urgency(msg["subject"], msg["snippet"])[0] == "high":
                events.append(dict(etype="email.urgent", title=f"Urgent email: {msg['subject']}",
                                   body=f"From {msg['from'].split('<')[0].strip()}", priority="high",
                                   dedupe_key=f"email:{msg['id']}", payload={"message_id": msg["id"]}))
        return {"paused": ""}, events
