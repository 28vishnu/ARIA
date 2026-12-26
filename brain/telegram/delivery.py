"""Authoritative Telegram text delivery.

* splits at paragraph/line/word boundaries (never mid-tag: split BEFORE formatting),
* retries a part as PLAIN text when Telegram rejects the formatting (parse error),
* honours HTTP 429 ``retry_after``, retries 5xx/network errors with bounded backoff,
* never sends empty text, never sends a traceback (callers log details, users get a friendly line),
* never logs the bot token.
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any, Callable

from brain.telegram.safe_formatting import split_telegram_text

logger = logging.getLogger("aria")

API = "https://api.telegram.org"
MAX_ATTEMPTS = 3
MAX_RETRY_AFTER = 30.0
EMPTY_FALLBACK = "Sorry, I couldn't put together an answer for that. Could you try rephrasing?"
FAILURE_FALLBACK = "Sorry, something went wrong on my side. Please try again in a moment."


@dataclass
class DeliveryResult:
    ok: bool
    parts_total: int
    parts_sent: int
    last_response: Any = None


def _looks_like_parse_error(resp: Any) -> bool:
    try:
        desc = str(resp.json().get("description", "")).lower()
    except Exception:
        desc = ""
    return resp.status_code == 400 and ("parse" in desc or "entities" in desc or "tag" in desc)


async def _post_with_retries(client: Any, url: str, payload: dict, sleep: Callable) -> Any:
    last: Any = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            last = await client.post(url, json=payload, timeout=20.0)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("[Telegram] send attempt %d failed: %s", attempt, exc.__class__.__name__)
            last = None
            await sleep(min(2 ** attempt, 10))
            continue
        if last.is_success:
            return last
        if last.status_code == 429:
            try:
                wait = float(last.json().get("parameters", {}).get("retry_after", 1))
            except Exception:
                wait = 1.0
            await sleep(min(wait, MAX_RETRY_AFTER))
            continue
        if last.status_code >= 500:
            await sleep(min(2 ** attempt, 10))
            continue
        return last          # 4xx other than 429: retrying the same payload cannot help
    return last


async def send_text(client: Any, token: str, chat_id: Any, text: Any, *,
                    formatter: Callable[[str], str] | None = None, parse_mode: str = "HTML",
                    limit: int = 3600, sleep: Callable = asyncio.sleep) -> DeliveryResult:
    url = f"{API}/bot{token}/sendMessage"
    raw = str(text or "").strip() or EMPTY_FALLBACK
    parts = [p for p in split_telegram_text(raw, limit=limit) if p.strip()] or [EMPTY_FALLBACK]
    sent, last = 0, None
    for index, part in enumerate(parts, start=1):
        resp = None
        if formatter is not None:
            try:
                formatted = formatter(part) or part
            except Exception:
                logger.exception("[Telegram] formatter failed; sending plain text")
                formatted = None
            if formatted is not None:
                resp = await _post_with_retries(client, url, {"chat_id": chat_id, "text": formatted,
                                                              "parse_mode": parse_mode}, sleep)
                if resp is not None and not resp.is_success and _looks_like_parse_error(resp):
                    logger.warning("[Telegram] part %d/%d rejected as malformed; retrying as plain text",
                                   index, len(parts))
                    resp = None
        if resp is None or (not resp.is_success and formatter is None):
            resp = await _post_with_retries(client, url, {"chat_id": chat_id, "text": part}, sleep)
        last = resp
        if resp is None or not resp.is_success:
            logger.error("[Telegram] Failed to send part %d/%d (HTTP %s).", index, len(parts),
                         getattr(resp, "status_code", "no response"))
            return DeliveryResult(False, len(parts), sent, resp)
        sent += 1
    return DeliveryResult(True, len(parts), sent, last)


async def send_typing(client: Any, token: str, chat_id: Any) -> None:
    """Fire-and-forget 'typing…' indicator. Never raises."""
    try:
        await client.post(f"{API}/bot{token}/sendChatAction", json={"chat_id": chat_id, "action": "typing"},
                          timeout=5.0)
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.debug("[Telegram] typing indicator failed", exc_info=True)


async def send_document(client: Any, token: str, chat_id: Any, filename: str, data: bytes, caption: str = "") -> bool:
    """Send a file (e.g. a generated project zip). Never raises; returns True when Telegram accepted it."""
    try:
        resp = await client.post(f"{API}/bot{token}/sendDocument", data={"chat_id": str(chat_id), "caption": caption[:900]},
                                 files={"document": (filename, data)}, timeout=60.0)
        return bool(resp.is_success)
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.warning("[Telegram] sendDocument failed", exc_info=True)
        return False
