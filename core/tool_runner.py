"""The ONLY way a tool executes: availability -> schema validation -> policy -> approval -> timeout -> audit.

No agent, plugin, learned rule or tool output can skip these steps. Tool output is untrusted DATA: it is
size-capped and returned to callers as data; it can never change policy, permissions or approvals.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any

from core.approvals import ApprovalGate
from core.governance import Governance
from core.profile import resolve_profile
from core.tool_registry import REGISTRY, ToolRegistry, validate_args

logger = logging.getLogger("aria")
MAX_OUTPUT_CHARS = 8000
_SECRET_KEYS = re.compile(r"(token|secret|password|passwd|api[_-]?key|authorization|cookie)", re.I)


@dataclass
class ToolContext:
    store: Any
    chat_id: str
    initiator: str = "user"          # user | autonomous
    subject: str = "owner"           # agent/workflow name used for autonomy level + quotas
    profile: str = ""
    approval_id: str = ""            # an approval the caller is resuming with
    extra: dict = field(default_factory=dict)


@dataclass
class RunResult:
    status: str            # ok | denied | needs_approval | invalid | unavailable | timeout | error | unknown_tool
    output: Any = None
    reason: str = ""
    approval_id: str = ""


def args_hash(tool: str, args: dict) -> str:
    return hashlib.sha256(json.dumps([tool, args], sort_keys=True, default=str).encode()).hexdigest()[:16]


def _redact(args: Any) -> Any:
    if isinstance(args, dict):
        return {k: ("[redacted]" if _SECRET_KEYS.search(str(k)) else _redact(v)) for k, v in args.items()}
    if isinstance(args, list):
        return [_redact(v) for v in args]
    return args


def cap_output(out: Any) -> Any:
    text = out if isinstance(out, str) else json.dumps(out, default=str, ensure_ascii=False)
    if len(text) <= MAX_OUTPUT_CHARS:
        return out
    return text[:MAX_OUTPUT_CHARS] + " …[truncated]"


async def run_tool(name: str, args: dict, ctx: ToolContext, registry: ToolRegistry = REGISTRY) -> RunResult:
    gov, gate = Governance(ctx.store), ApprovalGate(ctx.store)
    profile = ctx.profile or resolve_profile()
    tool = registry.get(name)
    if tool is None:
        return RunResult("unknown_tool", reason=f"no tool named {name!r}")
    ok, why = registry.availability(tool, profile)
    if not ok:
        return RunResult("unavailable", reason=why)
    err = validate_args(tool.input_schema, args if isinstance(args, dict) else None)
    if err:
        return RunResult("invalid", reason=err)

    resumed = False
    if ctx.approval_id:                                   # resuming an approved call: must match exactly
        rec = gate.get(ctx.approval_id)
        if (rec and rec["status"] == "approved" and not rec.get("executed")
                and rec["payload"].get("hash") == args_hash(name, args) and gov.kill_state() is None):
            rec["executed"] = True
            ctx.store.kv_set(f"approval:{rec['id']}", rec)
            resumed = True
        else:
            gov.audit(ctx.subject, "tool:approval_mismatch", f"tool={name} approval={ctx.approval_id}")
            return RunResult("denied", reason="that approval is missing, expired, already used or for different arguments")
    if not resumed:
        decision = gov.decide(ctx.subject, name, tool.risk, ctx.initiator, tool.reversible, tool.tags)
        if decision.outcome == "deny":
            return RunResult("denied", reason=decision.reason)
        if decision.outcome == "approve":
            aid = gate.create(ctx.chat_id, name, f"{tool.description}\nArguments: {json.dumps(_redact(args), default=str)[:200]}",
                              {"hash": args_hash(name, args), "tool": name, "args": args})
            return RunResult("needs_approval", reason=decision.reason, approval_id=aid)
    try:
        out = await asyncio.wait_for(tool.handler(args, ctx), timeout=tool.timeout_s)
    except asyncio.TimeoutError:
        gov.audit(ctx.subject, "tool:timeout", f"tool={name}")
        return RunResult("timeout", reason=f"{name} took longer than {tool.timeout_s:g}s and was stopped")
    except Exception as exc:
        logger.exception("[ToolRunner] %s failed", name)
        gov.audit(ctx.subject, "tool:error", f"tool={name} {exc.__class__.__name__}")
        return RunResult("error", reason=f"{name} failed ({exc.__class__.__name__})")
    gov.audit(ctx.subject, "tool:ok", f"tool={name} args={json.dumps(_redact(args), default=str)[:160]}")
    return RunResult("ok", output=cap_output(out))
