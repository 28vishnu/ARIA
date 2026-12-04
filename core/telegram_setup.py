"""Telegram webhook registration (Render) and long-polling (local development).

* Render free tier: if RENDER_EXTERNAL_URL and a bot token exist, register the webhook with a
  secret token on startup, in the background (never blocks or crashes startup).
* The secret is TELEGRAM_WEBHOOK_SECRET if set, otherwise derived from the bot token with HMAC
  (stable across restarts and cold starts, never printed, and only enforced on Render).
* Polling mode (JARVIS_TELEGRAM_MODE=polling) needs no public URL: it long-polls getUpdates and
  feeds each update to the SAME /telegram-webhook route, so owner/dedup/secret checks are shared.
* The token is never logged: error text is redacted before it reaches a log line.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import os
from typing import Any

logger = logging.getLogger("aria")

API = "https://api.telegram.org"
WEBHOOK_PATH = "/telegram-webhook"
MAX_ATTEMPTS = 4


def bot_token() -> str:
    return (os.getenv("TELEGRAM_TOKEN") or os.getenv("TELEGRAM_BOT_TOKEN") or "").strip()


def public_url() -> str:
    return (os.getenv("JARVIS_PUBLIC_URL") or os.getenv("RENDER_EXTERNAL_URL") or "").strip().rstrip("/")


def webhook_secret() -> str:
    """Explicit env secret, else (on Render only) a stable HMAC derived from the token."""
    explicit = os.getenv("TELEGRAM_WEBHOOK_SECRET", "").strip()
    if explicit:
        return explicit
    token = bot_token()
    if token and public_url():
        return hmac.new(token.encode(), b"jarvis-telegram-webhook-v1", hashlib.sha256).hexdigest()[:48]
    return ""


def redact(text: str) -> str:
    token = bot_token()
    return text.replace(token, "<token>") if token else text


async def register_webhook(client: Any, status: dict, sleep=asyncio.sleep) -> bool:
    """Call setWebhook with bounded retries. Records the outcome in ``status``; never raises."""
    token, base = bot_token(), public_url()
    if not token:
        status.update(state="disabled", reason="no bot token configured")
        return False
    if not base:
        status.update(state="disabled", reason="no public URL: set JARVIS_PUBLIC_URL (or RENDER_EXTERNAL_URL), use set_webhook.py, or polling mode")
        return False
    payload = {"url": f"{base}{WEBHOOK_PATH}", "secret_token": webhook_secret(),
               "allowed_updates": ["message", "callback_query"], "max_connections": 10}
    reason = "unknown"
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            resp = await client.post(f"{API}/bot{token}/setWebhook", json=payload, timeout=15.0)
            body = resp.json() if resp.status_code != 204 else {}
            if resp.status_code == 200 and body.get("ok"):
                status.update(state="registered", reason="", url=f"{base}{WEBHOOK_PATH}")
                logger.info("[Telegram] Webhook registered | url=%s%s", base, WEBHOOK_PATH)
                return True
            if resp.status_code == 429:
                wait = float((body.get("parameters") or {}).get("retry_after", 1))
                reason = f"rate limited (retry_after={wait:g}s)"
                await sleep(min(wait, 30.0))
                continue
            reason = redact(f"HTTP {resp.status_code}: {str(body.get('description', ''))[:120]}")
            if resp.status_code in (400, 401, 403, 404):  # configuration problem: retrying will not help
                break
        except Exception as exc:
            reason = redact(f"{exc.__class__.__name__}: {exc}")[:160]
        await sleep(min(2 ** attempt, 20))
    status.update(state="failed", reason=reason)
    logger.error("[Telegram] Webhook registration failed: %s", reason)
    return False


async def polling_loop(client: Any, status: dict, local_url: str, iterations: int | None = None,
                       sleep=asyncio.sleep) -> None:
    """Long-poll getUpdates and replay each update into the local webhook route."""
    token = bot_token()
    if not token:
        status.update(state="disabled", reason="no bot token configured")
        return
    headers = {"X-Telegram-Bot-Api-Secret-Token": webhook_secret()} if webhook_secret() else {}
    try:  # polling and webhooks are mutually exclusive on Telegram's side
        await client.post(f"{API}/bot{token}/deleteWebhook", json={"drop_pending_updates": False}, timeout=15.0)
    except Exception as exc:
        logger.warning("[Telegram] deleteWebhook failed: %s", redact(str(exc)))
    status.update(state="polling", reason="")
    offset, n = None, 0
    while iterations is None or n < iterations:
        n += 1
        try:
            resp = await client.post(f"{API}/bot{token}/getUpdates", timeout=40.0,
                                     json={"offset": offset, "timeout": 25, "allowed_updates": ["message", "callback_query"]})
            body = resp.json()
            if resp.status_code == 429:
                await sleep(float((body.get("parameters") or {}).get("retry_after", 2)))
                continue
            for upd in body.get("result", []) if body.get("ok") else []:
                offset = upd["update_id"] + 1
                await client.post(f"{local_url}{WEBHOOK_PATH}", json=upd, headers=headers, timeout=15.0)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("[Telegram] polling error: %s", redact(f"{exc.__class__.__name__}: {exc}")[:160])
            await sleep(3)


def apply_owner_alias() -> str:
    """JARVIS_OWNER_IDS is the new name for ALLOWED_TELEGRAM_USER_ID (legacy name keeps working).

    The existing security code supports exactly one owner, so the FIRST id in the list is used.
    Returns the effective owner id ('' when none is configured: the bot then refuses everyone).
    """
    legacy = os.getenv("ALLOWED_TELEGRAM_USER_ID", "").strip()
    if legacy:
        return legacy
    ids = [x.strip() for x in os.getenv("JARVIS_OWNER_IDS", "").split(",") if x.strip().lstrip("-").isdigit()]
    if ids:
        os.environ["ALLOWED_TELEGRAM_USER_ID"] = ids[0]
        if len(ids) > 1:
            logger.warning("[Config] JARVIS_OWNER_IDS lists %d ids; only the first is used (single-owner design)",
                           len(ids))
        return ids[0]
    return ""
