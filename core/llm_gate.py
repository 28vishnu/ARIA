"""One hard gate in front of EVERY external LLM/AI call.

A call is allowed only if ALL are true:
  1. ARIA_STRICT_NO_LLM=0 (default is 1 = never call),
  2. the caller has a provider key (checked by the caller),
  3. the UTC-day budget JARVIS_LLM_DAILY_BUDGET is not exhausted (default 50 when enabled; 0 = none).
Local retrieval answers first; the router only reaches an LLM when the knowledge pack was below its
confidence threshold. Only counts are logged: never prompts, answers or keys.
"""
from __future__ import annotations

import logging
import os
import threading
from datetime import datetime, timezone
from typing import Any

logger = logging.getLogger("aria")
DEFAULT_BUDGET = 50
_FALSE = {"0", "false", "no", "off"}


def strict() -> bool:
    from brain.llm.router_v2 import resolve_llm_mode

    return resolve_llm_mode() == "off"


def daily_budget() -> int:
    raw = os.getenv("JARVIS_LLM_DAILY_BUDGET", "").strip()
    try:
        return max(0, int(raw)) if raw else DEFAULT_BUDGET
    except ValueError:
        logger.warning("[LLMGate] JARVIS_LLM_DAILY_BUDGET is not an integer; using %d", DEFAULT_BUDGET)
        return DEFAULT_BUDGET


class _Usage:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._day = ""
        self._count = 0
        self._store: Any = None

    def set_store(self, store: Any) -> None:
        """Optional persistence (SQLite kv_state) so a restart within the day keeps the count."""
        with self._lock:
            self._store = store
            try:
                saved = store.kv_get("llm_usage") if store else None
                if saved and saved.get("day") == self._today():
                    self._day, self._count = saved["day"], int(saved["count"])
            except Exception:
                logger.exception("[LLMGate] could not restore usage")

    @staticmethod
    def _today() -> str:
        return datetime.now(timezone.utc).strftime("%Y-%m-%d")

    def _roll(self) -> None:
        if self._day != self._today():
            self._day, self._count = self._today(), 0

    def used_today(self) -> int:
        with self._lock:
            self._roll()
            return self._count

    def try_consume(self) -> bool:
        with self._lock:
            self._roll()
            if self._count >= daily_budget():
                return False
            self._count += 1
            if self._store is not None:
                try:
                    self._store.kv_set("llm_usage", {"day": self._day, "count": self._count})
                except Exception:
                    logger.exception("[LLMGate] could not persist usage")
            return True

    def reset(self) -> None:
        with self._lock:
            self._day, self._count = "", 0


USAGE = _Usage()


def try_consume(kind: str = "chat") -> bool:
    """True if one external AI call may be made right now (and counts it)."""
    if strict():
        logger.info("[LLMGate] blocked (%s): ARIA_STRICT_NO_LLM=1", kind)
        return False
    if not USAGE.try_consume():
        logger.warning("[LLMGate] blocked (%s): daily budget %d exhausted", kind, daily_budget())
        return False
    logger.info("[LLMGate] allowed (%s) | calls_today=%d/%d", kind, USAGE.used_today(), daily_budget())
    return True


def status_line() -> str:
    if strict():
        return "disabled (ARIA_STRICT_NO_LLM=1)"
    return f"enabled, budget {USAGE.used_today()}/{daily_budget()} calls today"
