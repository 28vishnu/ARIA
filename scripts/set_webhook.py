#!/usr/bin/env python
"""Manual fallback: register (or inspect/delete) the Telegram webhook without starting the app.

  python scripts/set_webhook.py https://your-service.onrender.com      # set
  python scripts/set_webhook.py --info                                  # show current webhook
  python scripts/set_webhook.py --delete                                # remove (for polling mode)
Reads TELEGRAM_TOKEN (or TELEGRAM_BOT_TOKEN) and TELEGRAM_WEBHOOK_SECRET from the environment.
If no secret is set, the same HMAC-derived secret the app uses on Render is computed, so both agree.
The token is never printed.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import telegram_setup as ts  # noqa: E402


def call(method: str, payload: dict | None = None) -> dict:
    token = ts.bot_token()
    if not token:
        sys.exit("Set TELEGRAM_TOKEN (or TELEGRAM_BOT_TOKEN) first.")
    req = urllib.request.Request(f"{ts.API}/bot{token}/{method}", data=json.dumps(payload or {}).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.load(r)
    except Exception as exc:
        sys.exit(ts.redact(f"Telegram call failed: {exc.__class__.__name__}: {exc}"))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("url", nargs="?", help="public https base URL of the service")
    ap.add_argument("--info", action="store_true")
    ap.add_argument("--delete", action="store_true")
    a = ap.parse_args(argv)
    if a.info:
        info = call("getWebhookInfo").get("result", {})
        print(json.dumps({k: info.get(k) for k in ("url", "pending_update_count", "last_error_date",
                                                    "last_error_message", "max_connections")}, indent=2))
        return 0
    if a.delete:
        print(call("deleteWebhook"))
        return 0
    if not a.url or not a.url.startswith("https://"):
        sys.exit("Give the service's public https URL, e.g. https://jarvis.onrender.com")
    os.environ["RENDER_EXTERNAL_URL"] = a.url.rstrip("/")
    res = call("setWebhook", {"url": f"{a.url.rstrip('/')}{ts.WEBHOOK_PATH}", "secret_token": ts.webhook_secret(),
                              "allowed_updates": ["message", "callback_query"], "max_connections": 10})
    print("OK: webhook set" if res.get("ok") else f"FAILED: {res.get('description')}")
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
