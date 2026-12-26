"""Governance core: autonomy levels, risk tiers, policy engine, kill switch, quotas, append-only audit.

Autonomy levels per subject (agent / tool / workflow):
  L0 observe/notify only   L1 suggest: the owner approves every action (DEFAULT)
  L2 act within policy: read-only and reversible low-risk only
  L3 bounded writes within policy: never destructive, never deployment, never sending communications
Raising a level happens only through an owner command and is audited. Nothing here can be bypassed by an
agent, tool, plugin or learned rule: execution must go through ``decide()`` (see core/tool_runner.py).

The kill switch is persistent (survives restarts) and only the owner's /resume clears it.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

logger = logging.getLogger("aria")

RISKS = ("read", "low", "medium", "high", "forbidden")
LEVELS = (0, 1, 2, 3)
DEFAULT_LEVEL = 1
# Tags that can never run autonomously and always need explicit owner approval even when the owner asks.
NEVER_AUTONOMOUS = frozenset({"destructive", "deployment", "send", "actuator", "write_external"})
DEFAULT_DAILY_QUOTA = {"read": 500, "low": 100, "medium": 20, "high": 5}
DEFAULT_RATE_PER_MIN = {"read": 60, "low": 30, "medium": 10, "high": 3}


@dataclass(frozen=True)
class Decision:
    outcome: str           # allow | approve | deny
    reason: str = ""

    @property
    def allowed(self) -> bool:
        return self.outcome == "allow"


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


class Governance:
    def __init__(self, store: Any, clock=time.time) -> None:
        self.store, self._clock = store, clock
        self._lock = threading.Lock()
        self._calls: dict[str, deque] = defaultdict(deque)

    # ------------------------------------------------------------ audit (append-only: no update/delete API)
    def audit(self, actor: str, action: str, detail: str = "") -> None:
        try:
            self.store.audit(actor, action, detail)
        except Exception:
            logger.exception("[Governance] audit write failed")

    # ------------------------------------------------------------ kill switch (persistent)
    def kill_state(self) -> dict | None:
        st = self.store.kv_get("governance:kill")
        return st if st and st.get("active") else None

    def engage_kill(self, by: str, scope: str = "stop", reason: str = "") -> dict:
        st = {"active": True, "scope": scope, "by": str(by), "since": self._clock(), "reason": reason}
        self.store.kv_set("governance:kill", st)
        self.audit(str(by), f"kill_switch:{scope}", reason)
        logger.warning("[Governance] KILL SWITCH engaged (%s) by %s", scope, by)
        return st

    def resume(self, by: str) -> bool:
        was = self.kill_state() is not None
        self.store.kv_set("governance:kill", {"active": False, "resumed_by": str(by), "at": self._clock()})
        self.audit(str(by), "kill_switch:resume", "")
        return was

    # ------------------------------------------------------------ autonomy levels
    def level(self, subject: str) -> int:
        v = self.store.kv_get(f"governance:level:{subject}")
        return v if v in LEVELS else DEFAULT_LEVEL

    def set_level(self, subject: str, level: int, by: str) -> None:
        if level not in LEVELS:
            raise ValueError("autonomy level must be 0-3")
        old = self.level(subject)
        self.store.kv_set(f"governance:level:{subject}", level)
        self.audit(str(by), "autonomy_level", f"{subject}: L{old} -> L{level}")

    # ------------------------------------------------------------ budgets / quotas
    @staticmethod
    def _limit(table: dict, env: str, risk: str) -> int:
        raw = os.getenv(f"{env}_{risk.upper()}", "").strip()
        try:
            return max(0, int(raw)) if raw else table.get(risk, 0)
        except ValueError:
            return table.get(risk, 0)

    def quota_left(self, risk: str) -> int:
        used = self.store.kv_get(f"governance:quota:{_today()}:{risk}") or 0
        return self._limit(DEFAULT_DAILY_QUOTA, "JARVIS_DAILY_QUOTA", risk) - used

    def _consume_quota(self, risk: str) -> None:
        k = f"governance:quota:{_today()}:{risk}"
        self.store.kv_set(k, (self.store.kv_get(k) or 0) + 1)

    def budget(self, name: str, default: int = 20) -> tuple[int, int]:
        """(used, limit) for a named daily budget such as 'learning'."""
        raw = os.getenv(f"JARVIS_{name.upper()}_DAILY_BUDGET", "").strip()
        limit = int(raw) if raw.isdigit() else default
        return (self.store.kv_get(f"governance:budget:{_today()}:{name}") or 0), limit

    def spend(self, name: str, default: int = 20) -> bool:
        used, limit = self.budget(name, default)
        if used >= limit:
            return False
        self.store.kv_set(f"governance:budget:{_today()}:{name}", used + 1)
        return True

    def _rate_ok(self, key: str, risk: str) -> bool:
        limit = self._limit(DEFAULT_RATE_PER_MIN, "JARVIS_RATE_PER_MIN", risk)
        now = self._clock()
        with self._lock:
            q = self._calls[key]
            while q and now - q[0] > 60:
                q.popleft()
            if len(q) >= limit:
                return False
            q.append(now)
            return True

    # ------------------------------------------------------------ quiet hours (notifications only)
    def quiet_now(self) -> bool:
        spec = (self.store.kv_get("settings:quiet") or os.getenv("JARVIS_QUIET_HOURS", "")).strip()   # "22:00-07:00"
        if "-" not in spec:
            return False
        try:
            from zoneinfo import ZoneInfo

            tz = ZoneInfo(os.getenv("JARVIS_TIMEZONE", "UTC"))
            now = datetime.fromtimestamp(self._clock(), tz)
            (h1, m1), (h2, m2) = [tuple(int(x) for x in part.split(":")) for part in spec.split("-")]
            cur, a, b = now.hour * 60 + now.minute, h1 * 60 + m1, h2 * 60 + m2
            return (a <= cur < b) if a <= b else (cur >= a or cur < b)
        except Exception:
            logger.warning("[Governance] invalid JARVIS_QUIET_HOURS / JARVIS_TIMEZONE; quiet hours ignored")
            return False

    # ------------------------------------------------------------ THE policy decision
    def decide(self, subject: str, tool: str, risk: str, initiator: str = "user", reversible: bool = False,
               tags: frozenset | set | tuple = (), kind: str = "tool") -> Decision:
        tags = set(tags)
        if risk not in RISKS:
            return self._log(subject, tool, Decision("deny", f"unknown risk tier {risk!r}"))
        if self.kill_state():
            return self._log(subject, tool, Decision("deny", "the kill switch is engaged; send /resume to continue"))
        if risk == "forbidden":
            return self._log(subject, tool, Decision("deny", "this action is forbidden by policy"))
        if self.quota_left(risk) <= 0:
            return self._log(subject, tool, Decision("deny", f"the daily quota for {risk}-risk actions is used up"))
        if not self._rate_ok(f"{subject}:{tool}", risk):
            return self._log(subject, tool, Decision("deny", "rate limit reached; try again in a minute"))
        dangerous = bool(tags & NEVER_AUTONOMOUS)
        if initiator == "user":
            out = Decision("approve", "needs your approval") if (risk in ("medium", "high") or dangerous) else Decision("allow")
        else:
            lvl = self.level(subject)
            if dangerous:
                out = Decision("deny", f"{sorted(tags & NEVER_AUTONOMOUS)} actions never run autonomously")
            elif lvl == 0:
                out = Decision("allow", "notify only") if kind == "notify" and not self.quiet_now() else \
                    Decision("deny", "autonomy level L0 (observe only)" if kind != "notify" else "quiet hours")
            elif lvl == 1:
                out = Decision("approve", "autonomy level L1: every action needs your yes/no")
            elif lvl == 2:
                ok = risk == "read" or (risk == "low" and reversible)
                out = Decision("allow") if ok else Decision("approve", "outside the L2 policy (read-only/reversible)")
            else:
                ok = risk in ("read", "low", "medium")
                out = Decision("allow") if ok else Decision("approve", "high-risk action needs approval at L3")
        if out.outcome == "allow":
            self._consume_quota(risk)
        return self._log(subject, tool, out, initiator)

    def _log(self, subject: str, tool: str, d: Decision, initiator: str = "user") -> Decision:
        if initiator != "user" or d.outcome != "allow":     # autonomous decisions and every refusal/approval are audited
            self.audit(subject, f"policy:{d.outcome}", f"tool={tool} reason={d.reason}")
        return d


def get(store: Any) -> Governance:
    return Governance(store)
