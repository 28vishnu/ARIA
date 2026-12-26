"""Append-only security & operational audit log (approvals, logins, denials, tool executions).

Never logs secrets: all text values pass through core.logging_config._redact.
"""
from __future__ import annotations

import logging
import time
from typing import Any

from core.logging_config import _redact

logger = logging.getLogger("aria")

AUDIT_COLLECTION = "audit_log"


def _sanitize_value(value: Any) -> Any:
    if isinstance(value, str):
        return _redact(value)[:500]
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for k, v in value.items():
            lk = str(k).lower()
            if any(s in lk for s in ("secret", "password", "token", "api_key", "authorization")):
                out[str(k)] = "[REDACTED]"
            else:
                out[str(k)] = _sanitize_value(v)
        return out
    if isinstance(value, (list, tuple)):
        return [_sanitize_value(item) for item in value[:50]]
    return value


class AppendOnlyAuditLog:
    """Append-only audit log backed by Mongo/SqliteDatabase collection and/or SqliteStore."""

    def __init__(self, db: Any = None, sqlite_store: Any = None) -> None:
        self._collection = db[AUDIT_COLLECTION] if db is not None else None
        self._sqlite_store = sqlite_store
        self._memory_events: list[dict[str, Any]] = []

    async def record(
        self,
        event_type: str,
        *,
        actor: str = "",
        action: str = "",
        outcome: str = "recorded",
        channel: str = "",
        details: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        entry = {
            "ts": time.time(),
            "event_type": str(event_type),
            "actor": _redact(str(actor)),
            "action": _redact(str(action)),
            "outcome": _redact(str(outcome)),
            "channel": _redact(str(channel)),
            "details": _sanitize_value(details or {}),
        }
        self._memory_events.append(entry)
        if len(self._memory_events) > 1000:
            self._memory_events = self._memory_events[-1000:]

        if self._collection is not None:
            try:
                await self._collection.insert_one(dict(entry))
            except Exception:
                logger.exception("[AuditLog] failed to write to collection")
        elif self._sqlite_store is not None:
            try:
                self._sqlite_store.audit(
                    event_type,
                    actor=entry["actor"],
                    detail=f"{entry['action']}:{entry['outcome']}",
                )
            except Exception:
                logger.exception("[AuditLog] failed to write to SqliteStore")
        return entry

    async def recent(self, limit: int = 50) -> list[dict[str, Any]]:
        if self._collection is not None:
            try:
                cursor = self._collection.find({}).sort("ts", -1).limit(max(1, int(limit)))
                return await cursor.to_list(length=max(1, int(limit)))
            except Exception:
                logger.exception("[AuditLog] failed to read from collection")
        return list(reversed(self._memory_events[-max(1, int(limit)):]))
