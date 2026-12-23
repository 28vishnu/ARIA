"""Deterministic first stage of the Telegram pipeline (no LLM, no network).

Order: commands -> deterministic math -> conversation recall -> (None = continue to the
existing cognitive core: greetings, knowledge, tools, optional LLM, honest fallback).
The cognitive core stays the authoritative engine for everything this router does not own.
"""
from __future__ import annotations

import asyncio
import logging
import re
from pathlib import Path
from typing import Any


logger = logging.getLogger("aria")
_ROOT = Path(__file__).resolve().parents[2]

# Cheap pre-check so sympy (~30 MB) is only imported for requests that could be maths.
_MATHY = re.compile(
    r"\d|\[\[|\b(?:solve|derivative|differentiate|integral|integrate|limit|truth table|determinant|inverse|"
    r"transpose|rank|trace|mean|average|median|mode|variance|standard deviation|prime|gcd|hcf|lcm|factori[sz]e|"
    r"sqrt|convert)\b", re.I)

_CMD = re.compile(r"^/(\w+)(?:@\w+)?(?:\s+(.*))?$", re.S)
_RECALL = re.compile(
    r"\bwhat (?:did|have) i (?:ask|asked|say|said|tell|told)(?: you)?\b.*\b(?:previously|before|earlier|last|just now)\b"
    r"|\bwhat (?:was|is) my (?:last|previous|prior) (?:question|message|query)\b"
    r"|\bmy (?:previous|last) (?:question|message)\b"
    r"|\bwhat did i ask\b|\bwhat have i asked\b", re.I)

HELP_TEXT = (
    "I'm JARVIS. I work from deterministic maths and my local knowledge base, with no external AI needed.\n\n"
    "Commands: /start, /help, /status, /sources, /memory, /level, /plan, /lessons, /clear (forget this chat's context), /stop.\n"
    "Try: 2+2*5, determinant of [[1,2],[3,4]], solve x^2-5x+6=0, derivative of x^3, "
    "mean of 1,2,3, convert 10 km to mi, is 97 prime, truth table for p and q, "
    "or ask a question like \"What is binary search?\". Try \"quiz me on binary search\" or \"teach me recursion\". "
    "Ask \"what did I ask previously\" to recall this chat."
)


_NO_ENTRY = object()
_RETRIEVAL: Any = None


def _retrieval_cache():
    """Byte-budgeted retrieval cache (JARVIS_CACHE_RETRIEVAL_KB, default 1 MB, 10 min TTL)."""
    global _RETRIEVAL
    if _RETRIEVAL is None:
        from core.cache_budget import ByteBudgetCache, budget_from_env

        _RETRIEVAL = ByteBudgetCache("retrieval", budget_from_env("retrieval", 1024), max_entries=512, ttl=600.0)
    return _RETRIEVAL


def _pack(cfg: Any):
    from brain.knowledge.pack import get_pack
    from core.configuration import load_config

    cfg = cfg or load_config()
    path = Path(cfg.knowledge_db)
    if not path.is_absolute() and not path.exists():
        path = _ROOT / path
    return get_pack(str(path))


_FALLBACK_MEMSYS = None


class LocalRouter:
    async def route(self, text: str, chat_id: str, store: Any, app_state: Any = None) -> str | None:
        raw = (text or "").strip()
        if not raw:
            return None
        from brain.telegram import dialogue, memory_commands, safety, tutor

        m = _CMD.match(raw)
        mem = self._memory(store, app_state)
        if m:
            name = m.group(1).lower()
            if name == "memory":
                if mem is None:
                    return "My memory store isn't available right now."
                if memory_commands.is_typed_command(m.group(2) or ""):
                    return await memory_commands.typed_slash(m.group(2) or "", self._memory_system(app_state))
                return await memory_commands.slash(m.group(2) or "", chat_id, mem)
            if name in ("events", "rules", "monitor"):
                if mem is None or store is None:
                    return "This needs the memory store, which isn't available."
                from brain.telegram import event_commands

                reg = getattr(app_state, "registry", None)
                client = reg.get("http_client") if reg is not None and reg.has("http_client") else None
                return await event_commands.handle(name, (m.group(2) or "").strip(), chat_id, mem.db, store, client)
            if name in ("enroll", "verify", "identity", "vault", "doc", "perception"):
                from brain.telegram import identity_commands

                return await identity_commands.handle(name, (m.group(2) or "").strip(), chat_id, chat_id, store)
            if name == "plan":
                return await self._plan_goal((m.group(2) or "").strip(), chat_id, store, app_state, explicit=True) or ""
            if name == "lessons":
                return self._lessons_cmd((m.group(2) or "").strip(), chat_id, store)
            if name == "research":
                return await self._research_cmd((m.group(2) or "").strip(), app_state)
            if name == "osint":
                return await self._osint_cmd((m.group(2) or "").strip(), chat_id, store, mem, app_state)
            if name in ("review", "trace", "snippet", "scaffold", "repo", "sandbox"):
                return await self._code_cmd(name, (m.group(2) or "").strip(), chat_id, store, mem, app_state)
            if name in ("briefing", "triggers"):
                return await self._proactive_cmd(name, (m.group(2) or "").strip(), chat_id, store, mem, app_state)
            if name == "reminders":
                return await self._reminders_cmd((m.group(2) or "").strip(), chat_id, mem)
            if name in ("email", "privacy", "calendar", "drive", "github"):
                return await self._connected_cmd(name, (m.group(2) or "").strip(), chat_id, store, mem, app_state)
            if name in ("connect", "disconnect", "connections"):
                return await self._connections(name, (m.group(2) or "").strip().lower(), chat_id, mem, app_state)
            if name in ("devices", "device"):
                return await self._device_cmd(name, (m.group(2) or "").strip(), chat_id, store, app_state)
            if name == "simulate":
                from core import simulation as sim
                from core.governance import Governance

                if store is not None and Governance(store).kill_state():
                    return "The kill switch is engaged; simulations are halted. Send /resume."
                parts = (m.group(2) or "").split()
                if not parts or parts[0] == "list":
                    return "Models: " + ", ".join(sim.MODELS) + ". Example: /simulate projectile speed=30 angle=40 (add seed=7 for another run)."
                kv = dict(x.split("=", 1) for x in parts[1:] if "=" in x)
                seed = int(kv.pop("seed", 0)) if str(kv.get("seed", "0")).lstrip("-").isdigit() else 0
                return sim.render(await asyncio.to_thread(sim.simulate, parts[0], kv, seed))
            if name in ("agents", "agent", "trace"):
                return await self._agent_cmd(name, (m.group(2) or "").strip(), chat_id, store, app_state)
            if name in ("task", "tasks"):
                return await self._tasks(name, (m.group(2) or "").strip(), chat_id, store, app_state)
            if name == "plugins":
                from core import tool_adapters as ta

                parts = (m.group(2) or "").split()
                if len(parts) == 2 and parts[0] == "approve" and store is not None:
                    return ta.approve_plugin(parts[1], store)
                if len(parts) == 2 and parts[0] == "load" and store is not None:
                    return ta.load_plugin(parts[1], store)
                return "Plugins (local-full only): /plugins approve <name> then /plugins load <name>. A plugin needs a pinned SHA-256 in its manifest."
            if name == "tools" and (m.group(2) or "").split()[:1] in (["enable"], ["disable"]):
                from core.builtin_tools import register_builtin
                from core.tool_registry import REGISTRY

                register_builtin()
                act, _, tname = (m.group(2) or "").partition(" ")
                t = REGISTRY.get(tname.strip())
                if t is None:
                    return "No such tool."
                t.enabled = act == "enable"
                if store is not None:
                    store.audit(chat_id, f"tool:{act}", tname.strip())
                return f"Tool {tname.strip()} is now {'enabled (each call still needs your approval if it is medium/high risk)' if t.enabled else 'disabled'}."
            if name == "tools":
                from core.builtin_tools import register_builtin
                from core.profile import resolve_profile
                from core.tool_registry import REGISTRY

                register_builtin()
                return "Tools (on = usable now):\n" + "\n".join(REGISTRY.describe(resolve_profile()))
            if name in ("stop", "estop", "resume", "autonomy"):
                return self._governance_command(name, (m.group(2) or "").strip(), chat_id, store)
            if name == "level":
                return await self._set_level(m.group(2) or "", chat_id, mem)
            if name == "quiz" and (m.group(2) or "").strip().lower() in ("stop", "end", "quit"):
                if tutor.active(store, chat_id):
                    return tutor.handle_answer(store, chat_id, "stop quiz")
                return "There's no quiz running."
            return self._command(name, chat_id, store, app_state)
        urgent = safety.urgent_medical(raw)
        if urgent:
            return urgent
        if safety.crisis_signal(raw):
            return safety.crisis_response()
        from core import osint as _osint

        refused = _osint.refusal(raw)
        if refused:
            if store is not None:
                store.audit(chat_id, "osint:refused", "hard-refused request class")
            return refused
        if store is not None and tutor.active(store, chat_id):          # answers to a running quiz
            replied = tutor.handle_answer(store, chat_id, raw)
            if replied is not None:
                return replied
        if mem is not None:
            replied = await memory_commands.handle(raw, chat_id, mem)
            if replied is not None:
                return replied
        remind = re.match(r"^\s*(?:please\s+)?(?:remind me|set (?:a )?reminder|remember to)\b(.*)$", raw, re.I | re.S)
        if remind and mem is not None:
            return await self._add_reminder(raw, chat_id, mem)
        lvl = dialogue.parse_level_command(raw)
        if lvl:
            return await self._set_level(lvl, chat_id, mem)
        if safety.dosing_request(raw):
            return safety.dosing_refusal()
        tone = dialogue.detect_tone(raw)
        prefix = f"{tone[1]}\n\n" if tone else ""
        study = tutor.topic_of(raw)
        if study is not None:
            return prefix + await self._study(study, chat_id, store)
        if store is not None:
            corrected = self._maybe_correction(raw, chat_id, store)
            if corrected:
                return prefix + corrected
            if len(raw) <= 600 and self._looks_multistep(raw):
                planned = await self._plan_goal(raw, chat_id, store, app_state, explicit=False)
                if planned:
                    return prefix + planned
        text_for_math = raw
        if store is not None:
            resolved = dialogue.resolve_math_followup(raw, store.kv_get(f"last_math:{chat_id}"))
            if resolved:
                text_for_math = resolved
        if _MATHY.search(text_for_math):
            from brain.math_engine.local_math import solve_text  # lazy: heavy import

            math = solve_text(text_for_math)
            if math is not None:
                if store is not None:
                    num = dialogue.numeric_result(math)
                    if num is not None:
                        store.kv_set(f"last_math:{chat_id}", num)
                return math
        if _RECALL.search(raw):
            return self._recall(chat_id, store)
        level = await self._level(chat_id, mem)
        question = dialogue.strip_tone(raw) if tone else raw
        answer = await self._knowledge(question, chat_id, store, level) if question else None
        if answer is not None:
            return prefix + answer
        if mem is not None:
            proposal = await memory_commands.maybe_propose(raw, chat_id, mem)
            if proposal is not None:
                return proposal
        if tone is not None and "?" not in raw:       # feelings shared, no question: acknowledge and offer help
            return (f"{tone[1]}\n\nI'm an AI assistant, so I can't feel what you feel, but I can help: want me to explain "
                    "a topic step by step, or quiz you on it?")
        return None

    async def _level(self, chat_id: str, mem: Any) -> str:
        if mem is None:
            return "intermediate"
        from brain.telegram import dialogue

        return dialogue.level_from_items([i.text for i in await mem.list(chat_id)])

    async def _set_level(self, arg: str, chat_id: str, mem: Any) -> str:
        from brain.telegram import dialogue

        arg = (arg or "").strip().lower()
        arg = dialogue._ALIASES.get(arg, arg)
        if arg not in dialogue.LEVELS:
            cur = await self._level(chat_id, mem)
            return f"Your explanation level is {cur}. Choose with /level beginner, /level intermediate or /level advanced."
        if mem is None:
            return "I can't save preferences right now."
        await mem.forget(chat_id, "-level explanations")
        await mem.add(chat_id, dialogue.level_item(arg), source="explicit")
        article = "an" if arg[0] in "aeiou" else "a"
        return f"Done. I'll explain things at {article} {arg} level. Change it any time with /level."

    async def _study(self, study: tuple[str, str], chat_id: str, store: Any) -> str:
        from brain.telegram import tutor

        kind, topic = study
        pack = _pack(None)
        if not pack.available or store is None:
            return "I don't have a knowledge base installed, so I can't build lessons or quizzes yet."
        parts = await asyncio.to_thread(pack.structured, topic, None)
        if parts is None:
            return (f"I don't have “{topic}” in my knowledge base, so I won't invent questions about it. "
                    "Try a topic from /sources, for example “quiz me on binary search”.")
        return tutor.start_quiz(store, chat_id, parts) if kind == "quiz" else tutor.teach(parts)

    async def _add_reminder(self, raw: str, chat_id: str, mem: Any) -> str:
        from datetime import timezone

        from core.scheduler import Scheduler
        from core.timeparse import now_local, parse_when

        now = now_local()
        when, task, err = parse_when(raw, now)
        if when is None:
            return err if "remind" in raw.lower() or err else "When should I remind you?"
        if not task:
            return "What should I remind you about? For example: remind me to call mom at 5pm."
        rid = await Scheduler(mem.db).add_reminder(chat_id, task, when.astimezone(timezone.utc).timestamp())
        if rid is None:
            return "You have too many pending reminders. Cancel some with /reminders cancel <id>."
        note = ""
        import os
        if os.getenv("RENDER") or os.getenv("RENDER_EXTERNAL_URL"):
            note = "\n(On free hosting I only wake up when the external scheduler pings me, so delivery can be a few minutes late.)"
        return f"Okay, I'll remind you on {when.strftime('%a %d %b %H:%M')} ({when.tzname() or 'local time'}): {task}. (id {rid}){note}"

    async def _osint_cmd(self, arg: str, chat_id: str, store: Any, mem: Any, app_state: Any) -> str:
        from core import osint as o
        from core.governance import Governance

        registry = getattr(app_state, "registry", None)
        http = registry.get("http_client") if registry is not None and registry.has("http_client") else None
        refused = o.refusal(arg)
        if refused:
            store.audit(chat_id, "osint:refused", "hard-refused request class") if store is not None else None
            return refused
        parts = arg.split()
        sub = parts[0].lower() if parts else ""
        help_text = ("OSINT (public, sourced, privacy-respecting; needs JARVIS_ENABLE_WEB=1):\n/osint cve CVE-2024-3094\n"
                     "/osint vuln <package> <ecosystem> [version]\n/osint company <legal name>\n/osint handles add|list|remove <your handle>\n"
                     "/osint footprint (checks only YOUR registered handles, asks to confirm)\n/osint assets add|verify <your domain>\n"
                     "/osint vt <hash|domain|ip>  and  /osint shodan <your ip> (only with your own API keys)\n"
                     "Never: tracking people, finding home addresses, doxxing, leaked-credential searches, unauthorized scanning.")
        if not sub or sub == "help" or mem is None or store is None or http is None:
            return help_text if sub in ("", "help") else "OSINT needs the memory store and web client, which aren't available."
        if sub == "cve" and len(parts) == 2:
            return await o.cve_report(http, store, parts[1])
        if sub == "vuln" and len(parts) in (3, 4):
            return await o.package_vulns(http, store, parts[1], parts[2], parts[3] if len(parts) == 4 else "")
        if sub == "company" and len(parts) > 1:
            return await o.company_report(http, store, " ".join(parts[1:]))
        if sub == "handles":
            col = mem.db["osint_handles"]
            act = parts[1].lower() if len(parts) > 1 else "list"
            if act == "add" and len(parts) == 3 and o.HANDLE_RX.match(parts[2]):
                await col.update_one({"chat_id": chat_id, "handle": parts[2]}, {"$set": {"chat_id": chat_id, "handle": parts[2]}}, upsert=True)
                store.audit(chat_id, "osint:handle_added", "owner handle registered")
                return f"Registered “{parts[2]}” as YOUR handle. I only ever check handles you register yourself. Send /osint footprint."
            if act == "remove" and len(parts) == 3:
                await col.delete_many({"chat_id": chat_id, "handle": parts[2]})
                return "Removed."
            hs = [d["handle"] for d in await col.find({"chat_id": chat_id}).to_list(20)]
            return "Your registered handles: " + (", ".join(hs) if hs else "none. Add one with /osint handles add <handle>.")
        if sub == "footprint":
            hs = [d["handle"] for d in await mem.db["osint_handles"].find({"chat_id": chat_id}).to_list(5)]
            if not hs:
                return "Register your own handle first: /osint handles add <handle>."
            if len(parts) < 2 or parts[1].lower() != "confirm":
                return (f"This will request public profile pages for your {len(hs)} registered handle(s) on {len(o.PROFILE_PATTERNS)} sites "
                        "(about 1 request per second, robots.txt respected). Only your own handles. Send /osint footprint confirm to proceed.")
            return await o.footprint_report(http, store, hs)
        if sub == "assets" and len(parts) == 3:
            return await (o.assets_start(mem.db, parts[2]) if parts[1] == "add" else o.assets_verify(mem.db, http, parts[2]))
        if sub == "vt" and len(parts) == 2:
            return await o.virustotal_lookup(http, store, parts[1], Governance(store))
        if sub == "shodan" and len(parts) == 2:
            return await o.shodan_lookup(http, store, mem.db, parts[1], Governance(store))
        return help_text

    async def _code_cmd(self, name: str, arg: str, chat_id: str, store: Any, mem: Any, app_state: Any) -> str:
        """Coding help. render-free: explain/review/trace/snippets/scaffolds only (no code is ever executed).
        local-full: /sandbox runs tests in an isolated workspace, always behind approval."""
        from core import code_review, snippets

        if name == "review":
            fence = re.match(r"^```(\w*)\n?(.*?)```?\s*$", arg, re.S)
            code, hint = (fence.group(2), fence.group(1)) if fence else (arg, "")
            return code_review.render_review(code_review.review(code, hint)) if code.strip() else \
                "Send /review followed by your code (a fenced ```python block works best)."
        if name == "trace":
            return code_review.explain_trace(arg, _pack(None)) if arg else "Send /trace followed by the stack trace or log lines."
        if name == "snippet":
            sn = snippets.find(arg)
            return snippets.render(sn) if sn else ("I don't have a snippet for that. Try: python read file, java http client, "
                                                    "sql group by, javascript fetch, kotlin data class, c linked list.")
        if name == "scaffold":
            parts = arg.split()
            if len(parts) != 2 or parts[0] not in snippets.TEMPLATES:
                return "Usage: /scaffold <template> <name>. Templates: " + ", ".join(snippets.TEMPLATES)
            made = snippets.scaffold_zip(parts[0], parts[1])
            if made is None:
                return "The project name may use letters, digits, - and _ (max 41 characters)."
            registry = getattr(app_state, "registry", None)
            if registry is None or not registry.has("http_client"):
                return "I can't send files from here."
            from brain.telegram.delivery import send_document
            from core.configuration import load_config

            ok = await send_document(registry.get("http_client"), load_config().telegram_token, chat_id, made[0], made[1],
                                     f"{parts[0]} project scaffold. Nothing was run; review it before use.")
            return f"Sent {made[0]}." if ok else "I couldn't send the file. Check the bot token and try again."
        if name == "repo":
            from core import repo_index
            from core.google_github import Connected
            from core.oauth import OAuthError, OAuthManager

            repo, _, question = arg.partition(" ")
            registry = getattr(app_state, "registry", None)
            if not repo or not question.strip() or mem is None or registry is None or not registry.has("http_client"):
                return "Usage: /repo owner/name <question> (read-only GitHub; connect with /connect github first)."
            try:
                return await repo_index.ask(Connected(OAuthManager(mem.db, registry.get("http_client"))), repo, question)
            except OAuthError as exc:
                return str(exc)
        from core.sandbox import handle_command

        return await handle_command(arg, chat_id, store, app_state)

    async def _proactive_cmd(self, name: str, arg: str, chat_id: str, store: Any, mem: Any, app_state: Any) -> str:
        from core import proactive

        if mem is None or store is None:
            return "This needs the memory store, which isn't available."
        parts = arg.lower().split()
        if name == "triggers":
            cfg = await proactive.get_settings(mem.db, "triggers", {"calendar_soon": False, "urgent_email": False, "chat_id": ""})
            if len(parts) == 2 and parts[0] in proactive.TRIGGERS and parts[1] in ("on", "off"):
                cfg[parts[0]], cfg["chat_id"] = parts[1] == "on", chat_id
                await proactive.set_settings(mem.db, "triggers", cfg)
                store.audit(chat_id, "trigger", f"{parts[0]} {parts[1]}")
                extra = (f" At the default autonomy level L1 it stays paused until you allow it: /autonomy trigger:{parts[0]} 2."
                         if parts[1] == "on" else "")
                return f"Trigger {parts[0]} is {parts[1]} (read-only).{extra}"
            return ("Read-only triggers (they only notify): calendar_soon, urgent_email.\n"
                    + "\n".join(f"- {t}: {'on' if cfg.get(t) else 'off'}" for t in proactive.TRIGGERS)
                    + "\nSet with /triggers calendar_soon on|off. They need the external scheduler ping and your autonomy level L2.")
        cfg = await proactive.get_settings(mem.db, "briefing", proactive.BRIEFING_DEFAULT)
        if parts and parts[0] == "now":
            return await proactive.build_briefing(mem.db, getattr(app_state, "registry").get("http_client"), store, chat_id, cfg["sections"])
        if parts and parts[0] == "on":
            import re as _re

            t = parts[1] if len(parts) > 1 else cfg["time"]
            if not _re.fullmatch(r"([01]?\d|2[0-3]):[0-5]\d", t):
                return "Use a 24-hour time like /briefing on 08:00."
            cfg.update(enabled=True, time=t if len(t) == 5 else "0" + t, chat_id=chat_id)
        elif parts and parts[0] == "off":
            cfg["enabled"] = False
        elif len(parts) == 2 and parts[0] == "days" and parts[1] in ("daily", "weekdays"):
            cfg["days"] = parts[1]
        elif len(parts) == 2 and parts[0] == "sections":
            wanted = [x for x in parts[1].split(",") if x in proactive.SECTIONS]
            if not wanted:
                return "Sections: reminders, calendar, email. Example: /briefing sections calendar,reminders"
            cfg["sections"] = wanted
        elif len(parts) == 2 and parts[0] == "quiet":
            import re as _re

            if parts[1] == "off":
                store.kv_set("settings:quiet", "")
            elif _re.fullmatch(r"\d{1,2}:\d{2}-\d{1,2}:\d{2}", parts[1]):
                store.kv_set("settings:quiet", parts[1])
            else:
                return "Use /briefing quiet 22:00-07:00 or /briefing quiet off."
            return f"Quiet hours: {store.kv_get('settings:quiet') or 'off'} (notifications are deferred, not dropped)."
        else:
            q = store.kv_get("settings:quiet") or "off"
            import os
            return (f"Briefing: {'on' if cfg['enabled'] else 'off'} at {cfg['time']} ({os.getenv('JARVIS_TIMEZONE', 'UTC')}), {cfg['days']}, "
                    f"sections: {', '.join(cfg['sections'])}. Quiet hours: {q}.\n"
                    "Commands: /briefing on 08:00, /briefing off, /briefing days weekdays, /briefing sections calendar,email,reminders, "
                    "/briefing quiet 22:00-07:00, /briefing now. It is sent on the first external-scheduler tick after that time.")
        await proactive.set_settings(mem.db, "briefing", cfg)
        store.audit(chat_id, "briefing", f"enabled={cfg['enabled']} {cfg['time']}")
        return f"Briefing {'on at ' + cfg['time'] if cfg['enabled'] else 'off'}, {cfg['days']}; sections: {', '.join(cfg['sections'])}."

    async def _reminders_cmd(self, arg: str, chat_id: str, mem: Any) -> str:
        from datetime import datetime

        from core.scheduler import Scheduler
        from core.timeparse import tz

        if mem is None:
            return "Reminders need the memory store, which isn't available."
        sc = Scheduler(mem.db)
        parts = arg.split()
        if len(parts) == 2 and parts[0].lower() == "cancel":
            return "Cancelled." if await sc.cancel(chat_id, parts[1]) else "I couldn't find a pending reminder with that id."
        items = await sc.list(chat_id)
        if not items:
            return "You have no pending reminders. Try: remind me to drink water in 2 hours."
        return "Pending reminders:\n" + "\n".join(
            f"{d['rid']}: {datetime.fromtimestamp(d['when'], tz()).strftime('%a %d %b %H:%M')}: {d['text']}" for d in items)

    async def _connected_cmd(self, name: str, arg: str, chat_id: str, store: Any, mem: Any, app_state: Any) -> str:
        """/email inbox|search <words>|read <id>|reply <id> <accept|confirm|decline|more_time|info>; /calendar; /drive; /github;
        /privacy. Read-only: nothing here can send, delete, label or change anything."""
        from datetime import datetime, timedelta, timezone

        from core import email_intel as ei
        from core.builtin_tools import register_builtin
        from core.tool_registry import REGISTRY
        from core.tool_runner import ToolContext, run_tool

        if name == "privacy":
            return self._privacy(arg, store)
        registry = getattr(app_state, "registry", None)
        if mem is None or registry is None or not registry.has("http_client") or store is None:
            return "Connections need the memory store and the web client, which aren't available here."
        register_builtin()
        prefs = store.kv_get("privacy:services") or {}
        svc = {"email": "gmail", "calendar": "calendar", "drive": "drive", "github": "github"}[name]
        if prefs.get(svc) is False:
            return f"{svc.title()} access is switched off in /privacy. Send /privacy {svc} on to allow it."
        ctx = ToolContext(store, chat_id, extra={"db": mem.db, "http": registry.get("http_client")})

        async def call(tool: str, args: dict):
            res = await run_tool(tool, args, ctx)
            if res.status != "ok":
                return None, (res.reason or res.status)
            return res.output, ""
        parts = arg.split(None, 1)
        sub, rest = (parts[0].lower() if parts else ""), (parts[1] if len(parts) > 1 else "")
        if name == "calendar":
            now = datetime.now(timezone.utc)
            out, err = await call("calendar.events", {"time_min": now.isoformat(), "time_max": (now + timedelta(days=7)).isoformat()})
            if err:
                return err
            ev = out["events"]
            return "Next 7 days:\n" + "\n".join(f"• {e['start'][:16]} {e['title']}" + (f" ({e['location']})" if e["location"] else "") for e in ev) if ev else "Nothing on your calendar for the next 7 days."
        if name == "drive":
            out, err = await call("drive.files", {"query": arg[:100]})
            return err or ("Recent files (names only):\n" + "\n".join(f"• {f['name']} ({f['modified'][:10]})" for f in out["files"]) if out["files"] else "No matching files.")
        if name == "github":
            if sub == "issues" and rest:
                out, err = await call("github.issues", {"repo": rest.split()[0]})
                return err or ("\n".join(f"#{i['number']} {'PR' if i['pull_request'] else 'issue'}: {i['title']}" for i in out["issues"]) or "None open.")
            out, err = await call("github.repos", {})
            return err or ("Your repositories:\n" + "\n".join(f"• {r['name']}{' (private)' if r['private'] else ''}: {r['description'][:60]}" for r in out["repos"]))
        # ---- email
        if sub in ("", "inbox", "unread"):
            out, err = await call("gmail.search", {"query": "is:unread" if sub == "unread" else "newer_than:7d", "limit": 10})
        elif sub == "search":
            out, err = await call("gmail.search", {"query": ei.build_query(rest), "limit": 10})
        elif sub in ("read", "reply"):
            from core.google_github import Connected
            from core.oauth import OAuthError, OAuthManager

            mid, _, intent = rest.partition(" ")
            try:
                msg = await Connected(OAuthManager(mem.db, registry.get("http_client"))).gmail_body(mid.strip())
            except OAuthError as exc:
                return str(exc)
            a = ei.analyze(msg)
            return ei.render_analysis(a) if sub == "read" else ei.draft_reply(a, intent.strip().lower() or "confirm")
        else:
            return "Email (read-only): /email inbox, /email unread, /email search from alice about invoice, /email read <id>, /email reply <id> <accept|confirm|decline|more_time|info> (drafts text only)."
        if err:
            return err
        msgs = out["messages"]
        if not msgs:
            return "No matching emails."
        mode = (store.kv_get("privacy:email") or {}).get("list", "subjects")
        lines = []
        for m in msgs:
            lvl, _ = ei.urgency(m["subject"], m["snippet"])
            line = f"{'❗' if lvl == 'high' else '•'} {m['subject']} — {m['from'].split('<')[0].strip()} [{m['id']}]"
            lines.append(line + (f"\n   {m['snippet'][:100]}" if mode == "summaries" else ""))
        return "\n".join(lines) + "\n\n/email read <id> for a summary."

    @staticmethod
    def _privacy(arg: str, store: Any) -> str:
        if store is None:
            return "Privacy settings need the local database."
        svc = store.kv_get("privacy:services") or {}
        email = store.kv_get("privacy:email") or {}
        parts = arg.lower().split()
        if len(parts) == 2 and parts[0] in ("gmail", "calendar", "drive", "github") and parts[1] in ("on", "off"):
            svc[parts[0]] = parts[1] == "on"
            store.kv_set("privacy:services", svc)
            store.audit("owner", "privacy", f"{parts[0]} {parts[1]}")
            return f"{parts[0].title()} access is now {parts[1]}."
        if len(parts) == 2 and parts[0] == "email" and parts[1] in ("subjects", "summaries", "off"):
            email["list"] = parts[1]
            store.kv_set("privacy:email", email)
            store.audit("owner", "privacy", f"email list {parts[1]}")
            return f"Email in lists and briefings: {parts[1]}."
        return ("Privacy (defaults: everything on, email shown as subjects only):\n"
                + "\n".join(f"- {k}: {'on' if svc.get(k, True) else 'off'}" for k in ("gmail", "calendar", "drive", "github"))
                + f"\n- email lists/briefings: {email.get('list', 'subjects')}\n"
                "Change: /privacy gmail off, /privacy email summaries|subjects|off. Email bodies are fetched on demand, "
                "processed in memory and never stored.")

    async def _connections(self, name: str, arg: str, chat_id: str, mem: Any, app_state: Any) -> str:
        from core.oauth import PROVIDERS, OAuthError, OAuthManager

        registry = getattr(app_state, "registry", None)
        if mem is None or registry is None or not registry.has("http_client"):
            return "Connections need the memory store and the web client, which aren't available here."
        mgr = OAuthManager(mem.db, registry.get("http_client"))
        provider, *opts = arg.split()[:3] if arg else [""]
        if name == "connections":
            return "Connections (all read-only):\n" + "\n".join(await mgr.status_lines())
        if provider not in PROVIDERS:
            return f"Use /{name} google or /{name} github."
        if name == "disconnect":
            return await mgr.disconnect(provider)
        try:
            url = await mgr.start(provider, chat_id, opts)
        except OAuthError as exc:
            return str(exc)
        note = ""
        if provider == "google":
            note = ("\n\nRead-only access: Gmail, Calendar and Drive file metadata" + (" and contacts" if "contacts" in opts else "")
                    + ". If your Google app is in “Testing” status, Google may expire the permission after about a week "
                      "(check current Google documentation); /connections will then say it needs re-authorization and "
                      "/connect google fixes it.")
        return f"Open this link to sign in (valid for 10 minutes, only you should use it):\n{url}{note}"

    async def _device_cmd(self, name: str, arg: str, chat_id: str, store: Any, app_state: Any) -> str:
        """/devices, /devices allow|deny <id>, /device read <id>, /device <id> <command> key=value (approval always)."""
        from core.builtin_tools import register_builtin
        from core.devices import DOUBLE_CONFIRM, REFUSED, DeviceHub
        from core.tasks import TaskRunner

        if store is None:
            return "Devices need the local database."
        register_builtin()
        registry = getattr(app_state, "registry", None)
        hub = DeviceHub(store, registry.get("http_client") if registry is not None and registry.has("http_client") else None)
        parts = arg.split()
        if name == "devices":
            if len(parts) == 2 and parts[0] in ("allow", "deny"):
                ok = hub.set_allowed(parts[1], parts[0] == "allow", chat_id)
                return (f"Device {parts[1]} is now {'allowed' if parts[0] == 'allow' else 'blocked'}." if ok
                        else "Unknown device, or a class JARVIS never controls.")
            lines = ["Devices (deny by default; simulated unless the manifest says otherwise):"]
            for d in hub.manifests.values():
                tag = "NEVER CONTROLLED" if d["class"] in REFUSED else ("double confirmation" if d["class"] in DOUBLE_CONFIRM else "approval per command" if d["risk"] != "read" else "read-only")
                lines.append(f"- {d['id']} ({d['type']}, {d['adapter']}): {'allowed' if hub.allowed(d['id']) else 'blocked'}; {tag}")
            return "\n".join(lines) + "\n/estop blocks every device command until /resume."
        if parts[:1] == ["read"] and len(parts) == 2:
            r = hub.read(parts[1])
            return f"{parts[1]}: {r['state']}" if r["ok"] else r["reason"]
        if len(parts) < 2 or parts[0] not in hub.manifests:
            return "Usage: /device <id> <command> key=value ... or /device read <id>. See /devices."
        did, cmd = parts[0], parts[1]
        try:
            args = {k: float(v) if re.fullmatch(r"-?\d+(\.\d+)?", v) else v for k, v in (x.split("=", 1) for x in parts[2:] if "=" in x)}
        except ValueError:
            return "Give arguments as key=value."
        if not hub.allowed(did):
            return f"{did} is blocked (deny by default). Allow it first with /devices allow {did}."
        if hub.manifests[did]["class"] in REFUSED:
            return "JARVIS never controls that class of device."
        pred = hub.dry_run(did, cmd, args) if cmd in hub.manifests[did].get("commands", {}) else {"ok": False, "violations": [f"unknown command {cmd}"]}
        if not pred["ok"]:
            return "Dry-run refused: " + "; ".join(pred["violations"])
        runner = TaskRunner(store)
        t = runner.create(chat_id, f"device {did} {cmd}", steps=[{"label": f"{cmd} on {did} (dry-run predicts {pred['state']})", "tool": "device.command",
                          "args": {"device": did, "command": cmd, "args": args}, "alt_args": [], "expect": [{"kind": "key_true", "key": "ok"}]}])
        t = await runner.run(t["id"])
        if t["status"] == "awaiting_approval":
            await self._send_approval(t, app_state, store)
            return f"Dry-run OK (predicted state {pred['state']}). Approval needed: I've sent Approve/Deny buttons."
        return runner.summary(t)

    @staticmethod
    def _looks_multistep(raw: str) -> bool:
        """Cheap, side-effect-free check: every sub-goal of a compound request is plannable (>= 2 steps)."""
        from core.planner import plan_goal

        res = plan_goal(raw)
        return len(res.subgoals) >= 2 and not res.unplanned and len(res.steps) >= 2

    @staticmethod
    def _progress_sender(chat_id: str, app_state: Any):
        from brain.telegram.delivery import send_text
        from core.configuration import load_config

        reg = getattr(app_state, "registry", None)
        token = load_config().telegram_token
        if reg is None or not reg.has("http_client") or not token:
            return None

        async def send(text: str) -> None:
            await send_text(reg.get("http_client"), token, chat_id, text)

        return send

    async def _plan_goal(self, goal: str, chat_id: str, store: Any, app_state: Any, explicit: bool) -> str | None:
        """Plan and (if autonomy allows) run a multi-step goal. Returns None only for non-explicit non-matches."""
        from core.agents import AgentOrchestrator
        from core.builtin_tools import register_builtin
        from core.governance import Governance

        if store is None:
            return "Planning needs the local database, which isn't available." if explicit else None
        if not goal:
            return "Tell me the goal, for example: /plan research binary search, then compare stack and queue"
        if Governance(store).kill_state():
            return "The kill switch is engaged, so I won't plan or run anything. Send /resume first."
        try:
            register_builtin()
            orch = AgentOrchestrator(store)
            t, err = orch.prepare_goal(chat_id, goal)
            if t is None:
                return err if explicit else None
            store.kv_set(f"last_task:{chat_id}", t["id"])
            progress = self._progress_sender(chat_id, app_state) if len(t["steps"]) >= 3 else None
            state, payload = await orch.start(t, progress=progress)
            if state == "done":
                return payload
            await self._send_approval({**t, "approval_id": payload}, app_state, store)
            return orch.plan_text(t) + "\n\nThis plan needs your approval before anything runs. I've sent Approve/Deny buttons."
        except Exception:
            logger.exception("[Plan] failed for chat %s", chat_id)
            return "I hit a problem while planning that, so nothing was run. You can try /plan again or split it into smaller steps."

    @staticmethod
    def _maybe_correction(raw: str, chat_id: str, store: Any) -> str | None:
        m = re.match(r"^\s*(?:no[,.]?\s+)?(?:that(?:'s| is| was) (?:wrong|incorrect|not right)|correction|actually)\s*[:,\-]\s*(.+)$", raw, re.I | re.S)
        last = store.kv_get(f"last_task:{chat_id}")
        if not m or not last:
            return None
        from core.workflow_learning import WorkflowLearning

        rec = WorkflowLearning(store).add_correction(chat_id, m.group(1).strip(), last)
        return (f"Thanks, I've noted that against task {last}. I'm treating it as what you told me, not as a verified fact, "
                f"so I'll flag it in future plans rather than relying on it. ({rec['id']})")

    @staticmethod
    def _lessons_cmd(arg: str, chat_id: str, store: Any) -> str:
        if store is None:
            return "Learning notes need the local database."
        from core.workflow_learning import WorkflowLearning

        wl = WorkflowLearning(store)
        if arg.lower().startswith("correct "):
            rec = wl.add_correction(chat_id, arg[8:].strip(), store.kv_get(f"last_task:{chat_id}") or "")
            return f"Noted ({rec['id']}) as your statement, not a verified fact."
        st = wl.stats()
        lines = [f"What I've learned from verified task outcomes: {st['lessons']} step pattern(s), {st['verified_ok']} passed, "
                 f"{st['failures']} failed, {st['preferred_args']} with better arguments remembered."]
        lines += [f"⚠ {w}" for w in st["warnings"]]
        corr = wl.corrections(chat_id)[-5:]
        if corr:
            lines.append("Your corrections (owner-stated, unverified):\n" + "\n".join(f"• {c['text']}" for c in corr))
        lines.append("I only learn from results that passed their checks; I never train a model.")
        return "\n".join(lines)

    async def _agent_cmd(self, name: str, arg: str, chat_id: str, store: Any, app_state: Any) -> str:
        from core.agents import AGENTS, AgentOrchestrator
        from core.builtin_tools import register_builtin
        from core.governance import Governance

        if store is None:
            return "Agents need the local database."
        register_builtin()
        orch = AgentOrchestrator(store)
        if name == "agents":
            g = Governance(store)
            return "Specialist agents (workflows over tools; default autonomy L1):\n" + "\n".join(
                f"- {a.name} [L{g.level('agent:' + a.name)}]: {a.role}. Tools: {', '.join(a.tools) or 'none'}" for a in AGENTS.values())
        if name == "trace":
            return orch.trace(chat_id, arg) if arg else "Usage: /trace <task id>"
        if not arg:
            return "Usage: /agent <goal>, for example /agent research binary search"
        t, err = orch.prepare(chat_id, arg)
        if t is None:
            return err
        state, payload = await orch.start(t)
        if state == "done":
            return payload
        await self._send_approval({**t, "approval_id": payload}, app_state, store)
        return orch.plan_text(t) + "\n\nThe plan needs your approval. I've sent Approve/Deny buttons."

    async def _tasks(self, name: str, arg: str, chat_id: str, store: Any, app_state: Any) -> str:
        from core.builtin_tools import register_builtin
        from core.tasks import TaskRunner

        if store is None:
            return "Tasks need the local database, which isn't available."
        register_builtin()
        runner = TaskRunner(store)
        if name == "tasks":
            if arg:
                t = runner.get(arg)
                return runner.summary(t) if t and t["chat_id"] == str(chat_id) else "I couldn't find that task."
            ts = runner.list(chat_id)
            if not ts:
                return "No tasks yet. Try: /task research binary search"
            return "Your recent tasks:\n" + "\n".join(f"{t['id']} [{t['status']}] {t['goal']}" for t in ts) + "\n/tasks <id> shows details."
        t = runner.create(chat_id, arg)
        if t is None:
            return ("I can plan tasks like: research <topic>, compare <A> and <B>, calculate <expression>, "
                    "or what have you saved. Example: /task compare stack and queue")
        t = await runner.run(t["id"])
        if t["status"] == "awaiting_approval":
            await self._send_approval(t, app_state, store)
            return "I need your approval to continue. I've sent Approve/Deny buttons."
        return runner.summary(t)

    @staticmethod
    async def _send_approval(t: dict, app_state: Any, store: Any) -> None:
        from core.approvals import ApprovalGate, send_prompt
        from core.configuration import load_config

        gate = ApprovalGate(store)
        rec = gate.get(t["approval_id"])
        registry = getattr(app_state, "registry", None)
        if rec is None or registry is None or not registry.has("http_client"):
            return
        rec["task_id"] = t["id"]
        store.kv_set(f"approval:{rec['id']}", rec)
        await send_prompt(registry.get("http_client"), load_config().telegram_token, t["chat_id"], rec, gate)

    @staticmethod
    def _governance_command(name: str, arg: str, chat_id: str, store: Any) -> str:
        """/stop and /estop engage the persistent kill switch; /resume clears it; /autonomy shows or sets levels."""
        from core.governance import Governance

        if store is None:
            return "Governance needs the local database, which isn't available."
        g = Governance(store)
        if name in ("stop", "estop"):
            store.audit(chat_id, "stop", f"/{name} requested")
            g.engage_kill(chat_id, scope=name, reason="owner command")
            return ("Everything is stopped: agents, task queues, simulations and device commands are halted, and this "
                    "survives restarts. Send /resume when you want me to continue." if name == "estop" else
                    "Stopped: running tasks, agents and queues are halted and no new actions will run until you send /resume.")
        if name == "resume":
            was = g.resume(chat_id)
            return "Resumed. Actions can run again under your autonomy levels." if was else "The kill switch wasn't engaged."
        parts = arg.split()
        if len(parts) == 2 and parts[1].lstrip("Ll").isdigit():
            lvl = int(parts[1].lstrip("Ll"))
            if lvl not in (0, 1, 2, 3):
                return "Autonomy levels are L0 (observe), L1 (you approve each action), L2 (act within policy), L3 (bounded writes)."
            g.set_level(parts[0], lvl, chat_id)
            return f"{parts[0]} is now at autonomy level L{lvl} (audited). L1 is the safe default."
        ks = g.kill_state()
        return ("Autonomy: L0 observe, L1 you approve every action (default), L2 act within policy (read-only/reversible), "
                "L3 bounded writes (never destructive, deployments or sending). Set with /autonomy <name> <0-3>.\n"
                + ("Kill switch: ENGAGED, send /resume." if ks else "Kill switch: off."))

    @staticmethod
    def _memory_system(app_state: Any):
        registry = getattr(app_state, "registry", None)
        if registry is not None and registry.has("jarvis_memory_system"):
            return registry.get("jarvis_memory_system")
        from api.memory_research import JarvisMemorySystem  # standalone typed store fallback
        global _FALLBACK_MEMSYS
        if _FALLBACK_MEMSYS is None:
            _FALLBACK_MEMSYS = JarvisMemorySystem()
        return _FALLBACK_MEMSYS

    @staticmethod
    async def _research_cmd(query: str, app_state: Any) -> str:
        if not query:
            return "Usage: /research <question>. Needs JARVIS_ENABLE_WEB=1 and a search provider key."
        from brain.research.web_research import get_research_service

        out = await get_research_service().research(query)
        lines = [f"[{out.evidence_label}] {out.answer}"]
        for i, src in enumerate(out.sources, 1):
            lines.append(f"[{i}] {src.title} - {src.url}")
        return "\n".join(lines)

    @staticmethod
    def _memory(store: Any, app_state: Any):
        """The registered UserMemory (external DB when configured), else one on the local SQLite store."""
        registry = getattr(app_state, "registry", None)
        if registry is not None and registry.has("user_memory"):
            return registry.get("user_memory")
        if store is None:
            return None
        from brain.memory.user_memory import UserMemory
        from storage.sqlite_store import SqliteDatabase

        return UserMemory(SqliteDatabase(store))

    # ------------------------------------------------------------------
    def _command(self, name: str, chat_id: str, store: Any, app_state: Any) -> str | None:
        if name == "start":
            return ("Hello, I'm JARVIS, your private assistant. I can calculate, answer from my local "
                    "knowledge base and remember this conversation. Send /help to see what I can do.")
        if name == "help":
            return HELP_TEXT
        if name == "clear":
            n = store.clear_conversation(chat_id) if store else 0
            return (f"Done, I cleared this chat's context ({n} messages). "
                    "Anything you asked me to remember is untouched.")
        if name == "stop":
            if store:
                store.audit(chat_id, "stop", "kill switch requested")
            return "Stopped. Nothing is running in the background for this chat right now."
        if name == "status":
            return self._status(store, app_state)
        if name == "sources":
            return self._sources()
        return None  # unknown command: let the cognitive core decide

    def _status(self, store: Any, app_state: Any) -> str:
        from core.configuration import load_config
        cfg = load_config()
        lines = ["JARVIS status"]
        lines.append(f"- Local database: {'ok' if store and store.check() else 'unavailable'}"
                     + (f" (schema {store.schema_version()})" if store else ""))
        from core import llm_gate

        from core.cache_budget import MEMORY_GUARD
        from core.profile import features

        lines.append(f"- Profile: {cfg.profile}; mode: {cfg.telegram_mode}")
        for f in features(cfg):
            lines.append(f"  {f.line()}")
        g = MEMORY_GUARD.status()
        lines.append(f"- Memory: {g['rss_mb']:.0f} MB used (limit {g['hard_mb']:.0f}); caches {g['cache_bytes'] // 1024} KB")
        lines.append(f"- MongoDB: {'enabled' if cfg.use_mongo else 'disabled (using local SQLite)'}")
        from core import paths as _paths

        d = _paths.describe()
        lines.append(f"- Data directory: {d['data_dir']} ({d['source']}; writable {'yes' if d['writable'] else 'no'}; "
                     f"persistent {d['persistent']}; free {d['free_mb']} MB)")
        if d["ephemeral_notice"]:
            lines.append("  Note: this storage may not survive restarts, so saved memory and reminders can be lost "
                         "(use an external database or a persistent disk).")
        lines.append(f"- Platform: {cfg.platform}")
        lines.append(f"- Web fallback for questions: {'on (rate-limited, never shown raw)' if cfg.enable_web else 'off'}")
        st = _pack(cfg).stats()
        lines.append(f"- Knowledge pack: {st['docs']} articles ({st.get('tier', '?')} tier)" if st.get("available")
                     else "- Knowledge pack: not installed")
        return "\n".join(x for x in lines if x)

    def _sources(self) -> str:
        pack = _pack(None)
        rows = pack.sources_summary()
        if not rows:
            return "No knowledge pack is installed, so I have no sources to list yet."
        lines = ["My knowledge comes from these sources:"]
        for r in rows:
            lines.append(f"- {r['name']}: {r['docs']} articles, licence {r['license']}")
            if r["attribution"]:
                lines.append(f"  {r['attribution']}")
        return "\n".join(lines)

    async def _knowledge(self, raw: str, chat_id: str, store: Any, level: str = "intermediate") -> str | None:
        """Answer from the local pack, or None so the caller can fall back honestly."""
        pack = _pack(None)
        if not pack.available:
            return None
        topic = None
        if store is not None:
            try:
                topic = store.kv_get(f"last_topic:{chat_id}")
            except Exception:
                logger.exception("[Knowledge] could not read conversation topic")
        key = (pack.path, raw.lower().strip(), topic or "", level)
        cached = _retrieval_cache().get(key, _NO_ENTRY)
        if cached is not _NO_ENTRY:
            ans = cached
        else:
            try:
                ans = await asyncio.to_thread(pack.answer, raw, topic, level)
            except Exception:
                logger.exception("[Knowledge] pack query failed")
                return None
            _retrieval_cache().put(key, ans)   # negative results (None) are cached too
        if ans is None:
            return None
        if store is not None:
            try:
                store.kv_set(f"last_topic:{chat_id}", ans.topic)
            except Exception:
                logger.exception("[Knowledge] could not save conversation topic")
        if ans.domain == "medicine_health":
            from brain.telegram.safety import FOOTER

            return f"{ans.text}\n\n{FOOTER}"
        if ans.domain == "medicine_health":
            from brain.telegram.safety import FOOTER

            return f"{ans.text}\n\n{FOOTER}"
        return ans.text

    def _recall(self, chat_id: str, store: Any) -> str:
        if not store:
            return "I can't read my conversation history right now."
        past = [m["content"] for m in store.recent_messages(chat_id, 40) if m["role"] == "user"
                and not _RECALL.search(m["content"]) and not m["content"].startswith("/")]
        if not past:
            return "I don't have any earlier questions from you in this conversation."
        last = past[-5:]
        if len(last) == 1:
            return f"Your previous message was: {last[0]}"
        return "Your recent messages, oldest first:\n" + "\n".join(f"{i}. {q}" for i, q in enumerate(last, 1))


LOCAL_ROUTER = LocalRouter()
