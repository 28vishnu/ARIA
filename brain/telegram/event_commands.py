"""Owner Telegram commands for the Phase 6 event engine: /events, /rules, /monitor."""
from __future__ import annotations

from core.event_engine import PRIORITIES, EventEngine
from core.monitors import KINDS, MonitorRunner

NAMES = ("events", "rules", "monitor")
HELP = {
    "events": ("/events: status\n/events list [status]\n/events insights\n/events chat: send event notifications to this chat\n"
               "/events min <low|normal|high|critical>: lowest priority that notifies immediately\n"
               "/events quiet-critical on|off: let critical events break quiet hours"),
    "rules": ("/rules: list\n/rules add <name> <event_type|*> <notify|digest|tool:NAME> [min=<priority>]\n"
              "/rules on|off|remove <id>\nTool rules run under autonomy policy (L1 asks you first)."),
    "monitor": ("/monitor: list\n/monitor add file <folder> [pattern]\n/monitor add app <name> <https url>\n"
                "/monitor add email <name> [gmail query]\n/monitor pause|resume|remove <id>"),
}


async def handle(name: str, arg: str, chat_id: str, db, store, client=None) -> str:
    eng = EventEngine(db, store, client=client)
    mon = MonitorRunner(db, store, eng, client=client)
    parts = arg.split()
    sub = parts[0].lower() if parts else ""
    try:
        if name == "events":
            return await _events(eng, mon, sub, parts, chat_id)
        if name == "rules":
            return await _rules(eng, sub, parts, chat_id)
        return await _monitor(mon, sub, parts, arg, chat_id)
    except ValueError as exc:
        return f"I couldn't do that: {exc}"


async def _events(eng, mon, sub, parts, chat_id) -> str:
    if sub == "chat":
        await eng.set_settings(chat_id=str(chat_id))
        return "Event notifications will come to this chat."
    if sub == "min" and len(parts) == 2:
        await eng.set_settings(notify_min_priority=parts[1].lower())
        return f"Events of priority {parts[1].lower()} or higher notify immediately; the rest go to the digest."
    if sub == "quiet-critical" and len(parts) == 2 and parts[1] in ("on", "off"):
        await eng.set_settings(critical_breaks_quiet=parts[1] == "on")
        return f"Critical events {'may' if parts[1] == 'on' else 'may not'} break quiet hours."
    if sub == "insights":
        made = await eng.generate_insights()
        items = [e for e in await eng.list_events(None, 50) if e["type"].startswith("insight.")][:5]
        return "Insights:\n" + ("\n".join(f"• {e['title']}" for e in items) if items else "nothing notable yet.") + (f"\n({made} new)" if made else "")
    if sub == "list":
        items = await eng.list_events(parts[1].lower() if len(parts) > 1 else None, 10)
        return "\n".join(f"{e['id']} [{e['priority']}/{e['status']}] {e['title'][:70]}" for e in items) or "No events."
    if sub in ("", "status"):
        st = await eng.status()
        mons = await mon.list()
        return (f"Events: {st['total']} stored, {st['counts']}\nRules: {st['rules']} · Monitors: {len(mons)}"
                f" · Dead: {st['dead']} · Oldest queued: {st['oldest_queued_age_s']}s\n\n" + HELP["events"])
    return HELP["events"]


async def _rules(eng, sub, parts, chat_id) -> str:
    if sub in ("", "list"):
        rules = await eng.list_rules()
        return ("\n".join(f"{r['rid']} {'on' if r['enabled'] else 'off'} {r['name']}: {r['event_type']} (≥{r['min_priority']}) → "
                          f"{r['action']['kind']}{':' + r['action']['tool'] if r['action']['kind'] == 'tool' else ''}" for r in rules)
                or "No rules yet.\n" + HELP["rules"])
    if sub == "add" and len(parts) >= 4:
        act = parts[3]
        action = {"kind": "tool", "tool": act[5:]} if act.startswith("tool:") else {"kind": act}
        minp = next((p[4:] for p in parts[4:] if p.startswith("min=")), "low")
        rid = await eng.add_rule(parts[1], parts[2], action, min_priority=minp, chat_id=str(chat_id), by=str(chat_id))
        return f"Rule {rid} added."
    if sub in ("on", "off", "remove") and len(parts) == 2:
        ok = await (eng.remove_rule(parts[1]) if sub == "remove" else eng.set_rule_enabled(parts[1], sub == "on"))
        return "Done." if ok else "No rule with that id."
    return HELP["rules"]


async def _monitor(mon, sub, parts, arg, chat_id) -> str:
    if sub in ("", "list"):
        items = await mon.list()
        return ("\n".join(f"{m['mid']} {m['kind']} {'on' if m['enabled'] else 'OFF'} {m['name']}"
                          + (f" (paused: {m['state']['paused']})" if (m.get('state') or {}).get('paused') else "")
                          + (f" [{m['failures']} failures]" if m["failures"] else "") for m in items)
                or "No monitors yet.\n" + HELP["monitor"])
    if sub == "add" and len(parts) >= 3 and parts[1].lower() in KINDS:
        kind = parts[1].lower()
        if kind == "file":
            cfg, name = {"root": parts[2], "pattern": parts[3] if len(parts) > 3 else "*"}, f"files:{parts[2][-30:]}"
        elif kind == "app" and len(parts) >= 4:
            cfg, name = {"url": parts[3]}, parts[2]
        elif kind == "email":
            cfg, name = {"query": " ".join(parts[3:]) or "is:unread newer_than:1h"}, parts[2]
        else:
            return HELP["monitor"]
        mid = await mon.add(kind, name, cfg, chat_id=str(chat_id), by=str(chat_id))
        return f"Monitor {mid} created (read-only; events only)."
    if sub in ("pause", "resume", "remove") and len(parts) == 2:
        ok = await (mon.remove(parts[1], str(chat_id)) if sub == "remove" else mon.set_enabled(parts[1], sub == "resume", str(chat_id)))
        return "Done." if ok else "No monitor with that id."
    return HELP["monitor"]
