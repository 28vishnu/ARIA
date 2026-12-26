"""OAuth callback, external cron tick, and signed inbound webhook routes extracted from main.py."""
from __future__ import annotations

import hashlib
import hmac
import logging
import os

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse

from core.configuration import load_config

logger = logging.getLogger("aria")

router = APIRouter(tags=["JARVIS webhooks"])


@router.get("/oauth/callback/{provider}")
async def oauth_callback(provider: str, req: Request, code: str = "", state: str = "", error: str = ""):
    """OAuth redirect target (Render URL). Generic pages only: never echoes codes, tokens or provider errors."""

    def page(msg: str, status: int = 200):
        return HTMLResponse(
            f"<html><body style='font-family:sans-serif;margin:3em'><h3>JARVIS</h3><p>{msg}</p></body></html>",
            status,
        )

    from core.oauth import PROVIDERS, OAuthError, OAuthManager

    if provider not in PROVIDERS or error or not code or not state:
        return page(
            "The sign-in was cancelled or the link is invalid. You can close this tab and send /connect again.",
            400,
        )
    try:
        registry = req.app.state.registry
        mem = registry.get("user_memory")
        mgr = OAuthManager(mem.db, registry.get("http_client"))
        chat_id = await mgr.complete(provider, code, state)
    except OAuthError as exc:
        return page(str(exc), 400)
    except Exception:
        logger.exception("[OAuth] callback failed")
        return page("Something went wrong. Please try /connect again.", 500)
    try:
        from brain.telegram.delivery import send_text

        await send_text(
            registry.get("http_client"),
            load_config().telegram_token,
            chat_id,
            f"{provider.title()} is connected (read-only). Send /connections to see the details, /disconnect {provider} to revoke.",
        )
    except Exception:
        logger.exception("[OAuth] could not notify owner")
    return page(f"{provider.title()} is connected. You can close this tab and return to Telegram.")


@router.post("/internal/cron/tick")
async def cron_tick(req: Request):
    """Called by an external scheduler to wake the service and run due work. Secret header, constant-time compare."""
    secret = os.getenv("JARVIS_CRON_SECRET", "").strip()
    if not secret:
        return JSONResponse(
            status_code=503,
            content={"status": "disabled", "reason": "JARVIS_CRON_SECRET is not set"},
        )
    if not hmac.compare_digest(req.headers.get("X-Cron-Secret", "").encode(), secret.encode()):
        logger.warning("[Cron] rejected tick with a bad secret")
        return JSONResponse(status_code=401, content={"status": "unauthorized"})
    try:
        from brain.telegram.delivery import send_text
        from core.proactive import jobs_for
        from core.scheduler import Scheduler, run_tick

        registry = req.app.state.registry
        store, mem, client = registry.get("sqlite_store"), registry.get("user_memory"), registry.get("http_client")
        token = load_config().telegram_token

        async def send(chat: str, text: str) -> bool:
            if not token:
                return False
            return (await send_text(client, token, chat, text)).ok

        report = await run_tick(Scheduler(mem.db), send, store, jobs_for(mem.db, client, store, send))
        return {"status": "ok", **report}
    except Exception:
        logger.exception("[Cron] tick failed")
        return JSONResponse(status_code=500, content={"status": "error"})


@router.post("/webhooks/{name}")
async def inbound_webhook(name: str, req: Request):
    """Signed inbound webhook: HMAC-SHA256 over '<timestamp>.<body>', 5-minute window, single-use signature."""
    body = (await req.body())[:20_000]
    registry = req.app.state.registry
    mem = registry.get("user_memory")
    from core.tool_adapters import verify_webhook, wrap_untrusted

    ok, why = await verify_webhook(name, {k.lower(): v for k, v in req.headers.items()}, body, mem.db["tick_claims"])
    if not ok:
        logger.warning("[Webhook] rejected %s: %s", name[:20], why)
        return JSONResponse(status_code=401, content={"status": "rejected", "reason": why})
    owner = os.getenv("ALLOWED_TELEGRAM_USER_ID", "").strip()
    token = load_config().telegram_token
    text_body = body.decode("utf-8", "ignore")
    try:        # Phase 6: signed webhooks become prioritized, de-duplicated events (processed immediately, durable)
        from brain.telegram.delivery import send_text
        from core.event_engine import EventEngine

        client = registry.get("http_client")
        eng = EventEngine(mem.db, registry.get("sqlite_store"), client=client)
        res = await eng.ingest(f"webhook.{name[:40].lower()}", f"webhook:{name[:40]}", f"Webhook {name[:40]}", text_body[:600],
                               priority="high", dedupe_key=hashlib.sha256(f"{name}|{text_body}".encode()).hexdigest()[:24],
                               chat_id=owner)

        async def send(chat: str, text: str) -> bool:
            return bool(token) and (await send_text(client, token, chat, text)).ok

        if res.get("accepted"):
            await eng.process(send)
        return {"status": "accepted", "event": res.get("id"), "duplicate": res.get("reason") == "duplicate"}
    except Exception:
        logger.exception("[Webhook] event engine unavailable; falling back to direct notification")
    if owner and token:
        from brain.telegram.delivery import send_text

        wrapped = wrap_untrusted(f"webhook:{name}", text_body)
        note = " (contains text that looks like instructions; treated as data)" if wrapped["injection_suspected"] else ""
        await send_text(registry.get("http_client"), token, owner, f"Webhook {name}{note}:\n{wrapped['content'][:600]}")
    return {"status": "accepted"}
