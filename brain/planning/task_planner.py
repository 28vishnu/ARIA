"""Bounded step-by-step planner inside brain/planner/ with Phase 3 permission & approval enforcement."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from brain.development.approval_manager import (
    APPROVAL_REQUIRED_LEVELS,
    ApprovalManager,
    get_action_level,
)


@dataclass
class PlanStep:
    step_id: int
    tool: str
    args: dict[str, Any] = field(default_factory=dict)
    permission_level: str = ""
    approval_id: str = ""


@dataclass
class PlannerRunResult:
    ok: bool
    steps_executed: int
    observations: list[dict[str, Any]]
    stop_reason: str
    elapsed_seconds: float


class BoundedTaskPlanner:
    """Single bounded decompose -> select -> permission-check -> execute -> observe -> re-plan loop."""

    def __init__(
        self,
        *,
        tool_executor: Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]],
        approval_manager: ApprovalManager | None = None,
        max_steps: int = 5,
        max_seconds: float = 30.0,
        max_cost_usd: float = 0.10,
    ) -> None:
        self.tool_executor = tool_executor
        self.approval_manager = approval_manager or ApprovalManager()
        self.max_steps = max(1, int(max_steps))
        self.max_seconds = max(0.1, float(max_seconds))
        self.max_cost_usd = max(0.0, float(max_cost_usd))

    async def run(
        self,
        steps: list[PlanStep],
        *,
        replan_hook: Callable[[list[dict[str, Any]], list[PlanStep]], list[PlanStep]] | None = None,
    ) -> PlannerRunResult:
        started = time.monotonic()
        queue = list(steps)
        observations: list[dict[str, Any]] = []
        spent = 0.0
        executed = 0

        while queue:
            if executed >= self.max_steps:
                return PlannerRunResult(
                    ok=True,
                    steps_executed=executed,
                    observations=observations,
                    stop_reason="max_steps_reached",
                    elapsed_seconds=time.monotonic() - started,
                )
            if (time.monotonic() - started) >= self.max_seconds:
                return PlannerRunResult(
                    ok=False,
                    steps_executed=executed,
                    observations=observations,
                    stop_reason="max_time_exceeded",
                    elapsed_seconds=time.monotonic() - started,
                )
            if spent > self.max_cost_usd:
                return PlannerRunResult(
                    ok=False,
                    steps_executed=executed,
                    observations=observations,
                    stop_reason="max_cost_exceeded",
                    elapsed_seconds=time.monotonic() - started,
                )

            step = queue.pop(0)
            level = (step.permission_level or get_action_level(step.tool, "READ")).strip().upper()
            if level in APPROVAL_REQUIRED_LEVELS:
                ok, why = self.approval_manager.verify_approval(
                    step.approval_id,
                    action=step.tool,
                    args=step.args,
                )
                if not ok:
                    observations.append(
                        {"step_id": step.step_id, "tool": step.tool, "ok": False, "error": f"approval_denied:{why}"}
                    )
                    return PlannerRunResult(
                        ok=False,
                        steps_executed=executed,
                        observations=observations,
                        stop_reason=f"permission_blocked:{why}",
                        elapsed_seconds=time.monotonic() - started,
                    )

            obs = await self.tool_executor(step.tool, step.args)
            spent += float(obs.get("cost_usd", 0.0))
            executed += 1
            observations.append({"step_id": step.step_id, "tool": step.tool, **obs})

            if replan_hook is not None and queue:
                queue = replan_hook(observations, queue)

        return PlannerRunResult(
            ok=True,
            steps_executed=executed,
            observations=observations,
            stop_reason="completed",
            elapsed_seconds=time.monotonic() - started,
        )
