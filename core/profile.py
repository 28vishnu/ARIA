"""Capability profiles: JARVIS_PROFILE=render-free | local-full.

render-free (Render free tier): no shell/disk/long CPU/code execution, webhook only, no vector DB.
local-full  (your PC): everything, including sandboxed code execution (always behind approval).
Default: render-free when running on Render (RENDER / RENDER_EXTERNAL_URL set), otherwise local-full.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass

logger = logging.getLogger("aria")
PROFILES = ("render-free", "local-full")


@dataclass(frozen=True)
class Feature:
    name: str
    enabled: bool
    reason: str = ""

    def line(self) -> str:
        return f"{'on ' if self.enabled else 'off'} {self.name}" + (f": {self.reason}" if self.reason else "")


def on_render() -> bool:
    return bool(os.getenv("RENDER") or os.getenv("RENDER_EXTERNAL_URL"))


def resolve_profile() -> str:
    raw = os.getenv("JARVIS_PROFILE", "").strip().lower()
    if raw in PROFILES:
        return raw
    if raw:
        logger.warning("[Profile] JARVIS_PROFILE=%r is not one of %s; choosing automatically", raw, PROFILES)
    from core.platform_cfg import platform

    return "render-free" if platform() == "render" else "local-full"


def is_local_full(profile: str | None = None) -> bool:
    return (profile or resolve_profile()) == "local-full"


def require_local_full(feature: str, profile: str | None = None) -> str | None:
    """None if allowed, otherwise the honest refusal message for render-free."""
    if is_local_full(profile):
        return None
    return (f"{feature} needs a shell, local disk and CPU, which this free-tier deployment doesn't have. "
            "It is available when JARVIS runs on your own computer (JARVIS_PROFILE=local-full).")


def features(cfg, profile: str | None = None) -> list[Feature]:
    from core import llm_gate

    p = profile or cfg.profile
    full = p == "local-full"
    persistent = cfg.use_mongo
    return [
        Feature("knowledge pack", True, "read-only SQLite FTS5"),
        Feature("maths engine", True),
        Feature("external AI", not llm_gate.strict(), "ARIA_STRICT_NO_LLM=1 (default)" if llm_gate.strict() else
                llm_gate.status_line()),
        Feature("live web lookups", cfg.enable_web, "" if cfg.enable_web else "JARVIS_ENABLE_WEB=0"),
        Feature("vector search", cfg.enable_vector,
                "" if cfg.enable_vector else ("render-free profile" if not full else "JARVIS_ENABLE_VECTOR=0")),
        Feature("polling mode", full, "" if full else "webhook only on Render"),
        Feature("code execution (sandbox)", full, "" if full else "needs a shell; local-full only"),
        Feature("project workspaces", full, "" if full else "needs local disk; local-full only"),
        Feature("persistent memory", persistent,
                "external database" if persistent else "ephemeral SQLite: erased on restart"
                if not __import__("core.platform_cfg", fromlist=["x"]).persistent_disk() else "SQLite on a persistent disk"),
    ]
