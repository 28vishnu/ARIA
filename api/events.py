"""Owner-authenticated event, rule, monitor and proactive-status endpoints (Phase 6).

All routes are private (behind the app's owner-session middleware); none is in the public allowlist.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from core.event_engine import DEFAULTS, PRIORITIES, EventEngine
from core.monitors import KINDS, MonitorRunner

router = APIRouter(tags=["JARVIS events"])


def _ctx(request: Request):
    registry = getattr(request.app.state, "registry", None)
    if registry is None or not registry.has("user_memory") or not registry.has("sqlite_store"):
        raise HTTPException(503, "event storage is unavailable")
    client = registry.get("http_client") if registry.has("http_client") else None
    return registry.get("user_memory").db, registry.get("sqlite_store"), client


def _engine(request: Request) -> EventEngine:
    db, store, client = _ctx(request)
    return EventEngine(db, store, client=client)


def _owner(request: Request) -> str:
    return str(getattr(request.state, "aria_owner", "") or "owner")


class EventIn(BaseModel):
    type: str = Field(min_length=1, max_length=64)
    source: str = Field(default="api", min_length=1, max_length=64)
    title: str = Field(min_length=1, max_length=200)
    body: str = Field(default="", max_length=1000)
    priority: str | None = None
    payload: dict[str, Any] = {}
    dedupe_key: str | None = Field(default=None, max_length=80)


class RuleIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    event_type: str = "*"
    action: dict[str, Any]
    match: dict[str, Any] = {}
    min_priority: str = "low"
    cooldown_s: int = Field(default=0, ge=0, le=86400)


class MonitorIn(BaseModel):
    kind: str
    name: str = Field(min_length=1, max_length=60)
    config: dict[str, Any]
    interval_s: int = Field(default=300, ge=60, le=86400)


class SettingsIn(BaseModel):
    notify_min_priority: str | None = None
    critical_breaks_quiet: bool | None = None
    digest_min_items: int | None = Field(default=None, ge=1, le=100)
    digest_max_age_s: int | None = Field(default=None, ge=600, le=7 * 86400)
    max_attempts: int | None = Field(default=None, ge=1, le=10)


@router.post("/events/ingest")
async def ingest(body: EventIn, request: Request):
    if body.priority is not None and body.priority not in PRIORITIES:
        raise HTTPException(400, f"priority must be one of {list(PRIORITIES)}")
    res = await _engine(request).ingest(body.type, body.source, body.title, body.body, priority=body.priority,
                                        payload=body.payload, dedupe_key=body.dedupe_key, trusted=True)
    if not res["accepted"] and res["reason"] != "duplicate":
        raise HTTPException(422, res["reason"])
    return res


@router.get("/events")
async def list_events(request: Request, status: str | None = None, limit: int = 30):
    return {"items": await _engine(request).list_events(status, limit)}


@router.get("/events/status")
async def events_status(request: Request):
    eng = _engine(request)
    db, store, client = _ctx(request)
    mons = await MonitorRunner(db, store, eng, client=client).list()
    return {**await eng.status(), "settings": await eng.settings(), "defaults": DEFAULTS,
            "monitors": [{"id": m["_id"], "kind": m["kind"], "name": m["name"], "enabled": m["enabled"],
                          "failures": m["failures"], "last_error": m.get("last_error", ""),
                          "paused": (m.get("state") or {}).get("paused", "")} for m in mons]}


@router.post("/events/process")
async def process_now(request: Request):
    """Run one engine pass now (same code as the cron tick). Delivery needs a configured Telegram token."""
    from brain.telegram.delivery import send_text
    from core.configuration import load_config

    eng = _engine(request)
    db, store, client = _ctx(request)
    token = load_config().telegram_token

    async def send(chat: str, text: str) -> bool:
        return bool(token) and (await send_text(client, token, chat, text)).ok

    mon = await MonitorRunner(db, store, eng, client=client).run_due()
    return {"monitors": mon, "events": await eng.process(send)}


@router.get("/events/insights")
async def insights(request: Request):
    eng = _engine(request)
    made = await eng.generate_insights()
    return {"generated": made, "items": [e for e in await eng.list_events(None, 50) if e["type"].startswith("insight.")]}


@router.put("/events/settings")
async def update_settings(body: SettingsIn, request: Request):
    changes = {k: v for k, v in body.model_dump().items() if v is not None}
    try:
        return await _engine(request).set_settings(**changes)
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@router.get("/events/rules")
async def list_rules(request: Request):
    return {"items": await _engine(request).list_rules()}


@router.post("/events/rules")
async def add_rule(body: RuleIn, request: Request):
    try:
        rid = await _engine(request).add_rule(body.name, body.event_type, body.action, match=body.match,
                                              min_priority=body.min_priority, cooldown_s=body.cooldown_s, by=_owner(request))
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return {"id": rid}


@router.patch("/events/rules/{rid}")
async def toggle_rule(rid: str, enabled: bool, request: Request):
    if not await _engine(request).set_rule_enabled(rid, enabled):
        raise HTTPException(404, "rule not found")
    return {"id": rid, "enabled": enabled}


@router.delete("/events/rules/{rid}")
async def delete_rule(rid: str, request: Request):
    if not await _engine(request).remove_rule(rid):
        raise HTTPException(404, "rule not found")
    return {"deleted": rid}


@router.get("/events/monitors")
async def list_monitors(request: Request):
    db, store, client = _ctx(request)
    return {"kinds": list(KINDS), "items": await MonitorRunner(db, store, _engine(request), client=client).list()}


@router.post("/events/monitors")
async def add_monitor(body: MonitorIn, request: Request):
    db, store, client = _ctx(request)
    try:
        mid = await MonitorRunner(db, store, _engine(request), client=client).add(
            body.kind, body.name, body.config, interval_s=body.interval_s, by=_owner(request))
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return {"id": mid}


@router.patch("/events/monitors/{mid}")
async def toggle_monitor(mid: str, enabled: bool, request: Request):
    db, store, client = _ctx(request)
    if not await MonitorRunner(db, store, _engine(request), client=client).set_enabled(mid, enabled, _owner(request)):
        raise HTTPException(404, "monitor not found")
    return {"id": mid, "enabled": enabled}


@router.delete("/events/monitors/{mid}")
async def delete_monitor(mid: str, request: Request):
    db, store, client = _ctx(request)
    if not await MonitorRunner(db, store, _engine(request), client=client).remove(mid, _owner(request)):
        raise HTTPException(404, "monitor not found")
    return {"deleted": mid}
