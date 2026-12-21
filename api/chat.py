"""Chat, app command, and inbox notification routes extracted from main.py."""
from __future__ import annotations

import asyncio
import logging
import os
import secrets
import uuid

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

logger = logging.getLogger("aria")

router = APIRouter(tags=["JARVIS chat"])


class ChatRequest(BaseModel):
    message: str
    session_id: str = "web"


class ChatResponse(BaseModel):
    success: bool
    reply: str


@router.post("/app/command")
async def app_command(request: Request):
    """Android/web parity: send any JARVIS message or /command and get the reply as text."""
    import main

    try:
        body = await request.json()
        text = str(body.get("text", "")).strip()[:4000]
    except Exception:
        return JSONResponse(
            status_code=400,
            content={"success": False, "detail": 'Send JSON like {"text": "/help"}.'},
        )
    if not text:
        return JSONResponse(status_code=400, content={"success": False, "detail": "Empty message."})
    owner = os.getenv("ALLOWED_TELEGRAM_USER_ID", "").strip() or "app-owner"
    try:
        result = await main._process_task_impl(
            text, f"app:{owner}", "app-" + secrets.token_hex(4), request.app.state
        )
        return {"success": True, "reply": main._result_text(result) or "I have no answer for that yet."}
    except Exception:
        logger.exception("[App] /app/command failed")
        return JSONResponse(
            status_code=500,
            content={"success": False, "detail": "Something went wrong. Please try again."},
        )


@router.get("/app/notifications")
async def app_notifications(request: Request, limit: int = 30, after_id: int | None = None):
    """Return recent owner-scoped JARVIS alerts to the signed-in app inbox."""
    registry = getattr(request.app.state, "registry", None)
    if registry is None or not registry.has("alert_manager"):
        return {"success": True, "items": [], "configured": False}
    try:
        manager = registry.get("alert_manager")
        bounded_limit = max(1, min(int(limit), 100))
        items = await asyncio.to_thread(manager.recent_alerts, bounded_limit, after_id)
        return {"success": True, "items": items, "configured": True}
    except Exception:
        logger.exception("Could not load JARVIS app notifications")
        return JSONResponse(
            status_code=503,
            content={"success": False, "detail": "Notifications are temporarily unavailable."},
        )


@router.post("/chat", response_model=ChatResponse)
async def web_chat(request: ChatRequest, req: Request):
    import main

    request_id = str(uuid.uuid4())
    try:
        result = await main.process_task(
            user_text=request.message,
            session_id=request.session_id,
            request_id=request_id,
            app_state=req.app.state,
        )
        return ChatResponse(success=True, reply=str(result))
    except asyncio.TimeoutError:
        logger.error("[WEB CHAT] Request timed out | request_id=%s", request_id)
        return ChatResponse(
            success=False,
            reply="The request took too long to complete and was stopped.",
        )
    except Exception:
        logger.exception("[WEB CHAT] Request failed | request_id=%s", request_id)
        return ChatResponse(
            success=False,
            reply="The request could not be completed. Please try again.",
        )
