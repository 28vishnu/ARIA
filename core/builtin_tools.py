"""Built-in READ-ONLY tools (render-free safe): they only read the local knowledge pack, maths and the owner's memory."""
from __future__ import annotations

import asyncio

from core.tool_registry import REGISTRY, Tool


async def _knowledge_lookup(args: dict, ctx) -> dict:
    from brain.telegram.local_router import _pack

    pack = _pack(None)
    if not pack.available:
        return {"found": False, "reason": "no knowledge pack installed"}
    parts = await asyncio.to_thread(pack.structured, args["query"], None)
    if parts is None:
        return {"found": False, "reason": "not in my knowledge base"}
    return {"found": True, "title": parts["title"], "definition": parts["definition"], "points": parts["points"],
            "example": parts["example"], "source": parts["source"], "license": parts["license"], "url": parts["url"],
            "confidence": round(parts["confidence"], 2), "untrusted": False}


async def _math_solve(args: dict, ctx) -> dict:
    from brain.math_engine.local_math import solve_text

    out = solve_text(args["expression"])
    return {"solved": out is not None, "answer": out or "not a maths request"}


async def _memory_list(args: dict, ctx) -> dict:
    from brain.memory.user_memory import UserMemory
    from storage.sqlite_store import SqliteDatabase

    items = await UserMemory(SqliteDatabase(ctx.store)).list(ctx.chat_id)
    return {"count": len(items), "items": [i.text for i in items][: args.get("limit", 20)]}


def register_builtin(registry=REGISTRY) -> None:
    from core import devices as _devices
    from core.tool_adapters import load_http_tools

    _devices.register(registry)

    load_http_tools(registry)
    register_connected(registry)
    register_osint(registry)
    from core.sandbox import register as _reg_sandbox

    _reg_sandbox(registry)
    if registry.get("knowledge.lookup"):
        return
    registry.register(Tool("knowledge.lookup", "Look up an article in the local knowledge base", _knowledge_lookup,
                           {"type": "object", "required": ["query"], "additionalProperties": False,
                            "properties": {"query": {"type": "string", "maxLength": 300}}}, risk="read"))
    registry.register(Tool("math.solve", "Solve a maths/logic request deterministically", _math_solve,
                           {"type": "object", "required": ["expression"], "additionalProperties": False,
                            "properties": {"expression": {"type": "string", "maxLength": 400}}}, risk="read"))
    registry.register(Tool("memory.list", "List what the owner asked me to remember", _memory_list,
                           {"type": "object", "additionalProperties": False,
                            "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 100}}}, risk="read"))


# ---------------------------------------------------------------- connected (read-only) tools
def _connected(ctx):
    from core.google_github import Connected
    from core.oauth import OAuthManager
    from brain.memory.user_memory import UserMemory
    from storage.sqlite_store import SqliteDatabase

    db = ctx.extra.get("db") or SqliteDatabase(ctx.store)
    return Connected(OAuthManager(db, ctx.extra["http"]))


async def _gmail_search(args, ctx):
    return {"messages": await _connected(ctx).gmail_search(args.get("query", ""), args.get("limit", 10))}


async def _calendar(args, ctx):
    return {"events": await _connected(ctx).calendar_events(args["time_min"], args["time_max"], args.get("limit", 15))}


async def _drive(args, ctx):
    return {"files": await _connected(ctx).drive_files(args.get("query", ""), args.get("limit", 10))}


async def _gh_repos(args, ctx):
    return {"repos": await _connected(ctx).github_repos(args.get("limit", 10))}


async def _gh_issues(args, ctx):
    return {"issues": await _connected(ctx).github_issues(args["repo"], args.get("state", "open"), args.get("limit", 10))}


def register_connected(registry=REGISTRY) -> None:
    if registry.get("gmail.search"):
        return
    lim = {"type": "integer", "minimum": 1, "maximum": 25}
    g_env = ("GOOGLE_OAUTH_CLIENT_ID", "GOOGLE_OAUTH_CLIENT_SECRET", "JARVIS_TOKEN_KEY")
    for t in (
        Tool("gmail.search", "Search Gmail (read-only: sender, subject, date, snippet)", _gmail_search,
             {"type": "object", "additionalProperties": False, "properties": {"query": {"type": "string", "maxLength": 200}, "limit": lim}},
             risk="read", scopes=("gmail.readonly",), requires_env=g_env, timeout_s=25, source="google"),
        Tool("calendar.events", "List calendar events in a time range (read-only)", _calendar,
             {"type": "object", "required": ["time_min", "time_max"], "additionalProperties": False,
              "properties": {"time_min": {"type": "string", "maxLength": 40}, "time_max": {"type": "string", "maxLength": 40}, "limit": lim}},
             risk="read", scopes=("calendar.readonly",), requires_env=g_env, timeout_s=20, source="google"),
        Tool("drive.files", "List Drive file names and dates (metadata only, read-only)", _drive,
             {"type": "object", "additionalProperties": False, "properties": {"query": {"type": "string", "maxLength": 100}, "limit": lim}},
             risk="read", scopes=("drive.metadata.readonly",), requires_env=g_env, timeout_s=20, source="google"),
        Tool("github.repos", "List your GitHub repositories (read-only)", _gh_repos,
             {"type": "object", "additionalProperties": False, "properties": {"limit": lim}},
             risk="read", requires_env=("JARVIS_TOKEN_KEY",), timeout_s=20, source="github"),
        Tool("github.issues", "List issues and pull requests of a repository (read-only)", _gh_issues,
             {"type": "object", "required": ["repo"], "additionalProperties": False,
              "properties": {"repo": {"type": "string", "maxLength": 200}, "state": {"type": "string", "enum": ["open", "closed", "all"]}, "limit": lim}},
             risk="read", requires_env=("JARVIS_TOKEN_KEY",), timeout_s=20, source="github"),
    ):
        registry.register(t)


# ---------------------------------------------------------------- OSINT (public sources only)
async def _osint_cve(args, ctx):
    from core import osint

    return {"answer": await osint.cve_report(ctx.extra["http"], ctx.store, args["cve"])}


def register_osint(registry=REGISTRY) -> None:
    if registry.get("osint.cve"):
        return
    registry.register(Tool("osint.cve", "Public vulnerability research for a CVE id (NVD, CISA KEV, OSV)", _osint_cve,
                           {"type": "object", "required": ["cve"], "additionalProperties": False,
                            "properties": {"cve": {"type": "string", "maxLength": 20}}}, risk="read", timeout_s=40, source="osint"))
