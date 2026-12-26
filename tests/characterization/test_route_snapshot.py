"""Route snapshot characterization test: enforces zero drift in HTTP routes and auth rules."""
from __future__ import annotations

import json
from pathlib import Path

import main

BASELINE_PATH = Path(__file__).parent / "route_snapshot_baseline.json"

PUBLIC_PATHS = {
    "/",
    "/health",
    "/ready",
    "/app/login",
    "/telegram-webhook",
    "/internal/cron/tick",
    "/gmail/oauth/callback",
    "/calendar/oauth/callback",
    "/drive/oauth/callback",
    "/github-webhook",
}
PUBLIC_PREFIXES = ("/oauth/callback/", "/webhooks/")


def collect_routes() -> list[dict[str, str]]:
    schema = main.app.openapi()
    rows: list[dict[str, str]] = []
    for path, item in sorted(schema["paths"].items()):
        for method in sorted(item.keys()):
            upper = method.upper()
            if upper not in {"GET", "POST", "PUT", "DELETE", "PATCH"}:
                continue
            auth = (
                "public"
                if path in PUBLIC_PATHS or path.startswith(PUBLIC_PREFIXES)
                else "owner_protected"
            )
            rows.append({"method": upper, "path": path, "auth": auth})
    return rows


def test_route_snapshot_matches_baseline():
    expected = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    actual = collect_routes()
    assert actual == expected
