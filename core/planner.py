"""Phase 7 goal understanding, decomposition and dependency planning (deterministic, no LLM).

``plan_goal`` turns an ordinary-language goal ("research binary search, then calculate 2+2 and compare stack and queue")
into steps for the existing ``core.tasks.TaskRunner``. Each step carries an id, the steps it depends on and an
expectation that is verified after the tool runs. Sub-goals that cannot be planned are reported, never guessed.

Universal tool orchestration: any registered tool (builtin, http, openapi, mcp, plugin) can be named explicitly with
``use tool <name> with {json}``; the call still goes through the agent allowlist, schema validation, autonomy policy and
the approval gate. ``suggest_tools`` ranks registered tools for a sub-goal that has no rule.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from core.tasks import plan_for
from core.tool_registry import REGISTRY

MAX_SUBGOALS = 8
BIND = re.compile(r"\{\{(s\d+)\.(\w+)\}\}")
_VERBS = (r"research|look up|find out|compare|calculate|compute|solve|work out|check|show|list|summari[sz]e|explain|"
          r"learn about|use tool|run tool|call tool|what have you|multiply|add|subtract|divide")
_SPLIT = re.compile(r"(;|\n+|,?\s+and then\s+|,?\s+then\s+|,?\s+after that,?\s+|,?\s+afterwards,?\s+|\s+and\s+(?=(?:" + _VERBS + r")\b))", re.I)
_LEAD = re.compile(r"^\s*(?:\d+[.)]\s*|(?:please|jarvis|aria)[,:]?\s+|(?:can|could|would) you (?:please )?|i want you to |i need you to |"
                   r"first[,]?\s+|next[,]?\s+|finally[,]?\s+|also[,]?\s+|plan(?: this)?:\s*|do the following:\s*)+", re.I)
_CHAIN = re.compile(r"(add|plus|subtract|minus|multiply|times|divide)\s+(?:that|it|the (?:result|answer))\s+(?:by|to|with|from)?\s*(-?\d+(?:\.\d+)?)", re.I)
_OPS = {"add": "+", "plus": "+", "subtract": "-", "minus": "-", "multiply": "*", "times": "*", "divide": "/"}
_EMAIL = re.compile(r"(?:check|read|show|list|summari[sz]e)\s+(?:me\s+)?(?:my\s+)?(?:unread\s+|new\s+)?(?:e-?mails?|inbox)", re.I)
_CAL = re.compile(r"(?:what'?s on|show|check|list|read)\s+(?:on\s+)?(?:my\s+)?(?:calendar|schedule|agenda)(?:\s+today)?", re.I)
_TOOL = re.compile(r"(?:use|run|call)\s+tool\s+([\w.\-]+)(?:\s+with\s+(\{.*\}))?\s*$", re.I | re.S)
_SEQ = re.compile(r"then|after", re.I)


@dataclass
class PlanResult:
    steps: list[dict] = field(default_factory=list)
    unplanned: list[str] = field(default_factory=list)
    subgoals: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def split_goal(text: str) -> list[tuple[str, bool]]:
    """Return [(sub_goal, sequential)] where sequential means the owner said "then / after that"."""
    parts = _SPLIT.split(str(text or "").strip())
    out: list[tuple[str, bool]] = []
    seq = False
    for i, p in enumerate(parts):
        if i % 2:
            seq = bool(_SEQ.search(p))
            continue
        p = _LEAD.sub("", p).strip(" ,.;\n")
        if p:
            out.append((p, seq if out else False))
        seq = False
    return out[:MAX_SUBGOALS]


def _one(sub: str, prev_id: str | None) -> tuple[list[dict], bool]:
    """Plan one sub-goal. Returns (steps, depends_on_previous)."""
    m = _CHAIN.search(sub)
    if m and prev_id:
        expr = f"({{{{{prev_id}.answer}}}}) {_OPS[m.group(1).lower()]} {m.group(2)}"
        verb = {"add": "Add {n} to", "plus": "Add {n} to", "subtract": "Subtract {n} from", "minus": "Subtract {n} from",
                "multiply": "Multiply the previous result by {n}", "times": "Multiply the previous result by {n}",
                "divide": "Divide the previous result by {n}"}[m.group(1).lower()].format(n=m.group(2))
        verb = verb if verb.endswith(f"by {m.group(2)}") else verb + " the previous result"
        return [{"label": verb, "tool": "math.solve",
                 "args": {"expression": expr}, "alt_args": [], "expect": [{"kind": "key_true", "key": "solved"}]}], True
    m = _TOOL.match(sub)
    if m:
        try:
            args = json.loads(m.group(2)) if m.group(2) else {}
        except ValueError:
            return [], False
        if isinstance(args, dict) and REGISTRY.get(m.group(1)) is not None:
            return [{"label": f"Use tool {m.group(1)}", "tool": m.group(1), "args": args, "alt_args": [],
                     "expect": [{"kind": "nonempty"}]}], False
        return [], False
    if _EMAIL.search(sub):
        return [{"label": "Check unread email (read-only)", "tool": "gmail.search",
                 "args": {"query": "is:unread newer_than:2d", "limit": 10}, "alt_args": [], "expect": []}], False
    if _CAL.search(sub):
        from datetime import datetime, timedelta, timezone

        now = datetime.now(timezone.utc)
        return [{"label": "Read the next 24 hours of calendar (read-only)", "tool": "calendar.events",
                 "args": {"time_min": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                          "time_max": (now + timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ"), "limit": 15},
                 "alt_args": [], "expect": []}], False
    steps = plan_for(sub)
    for st in steps:
        if st["label"] == "Calculate":
            st["label"] = f"Calculate {st['args']['expression']}"
    return steps, False


def suggest_tools(text: str, registry=REGISTRY, limit: int = 3) -> list[str]:
    words = {w for w in re.findall(r"[a-z]{4,}", text.lower())}
    scored = []
    for tool in registry.all():
        hay = set(re.findall(r"[a-z]{4,}", f"{tool.name} {tool.description}".lower()))
        score = len(words & hay)
        if score:
            scored.append((score, tool.name))
    return [n for _, n in sorted(scored, key=lambda p: (-p[0], p[1]))[:limit]]


def plan_goal(goal: str, store: Any = None) -> PlanResult:
    res = PlanResult()
    prev_id: str | None = None
    for sub, sequential in split_goal(goal):
        res.subgoals.append(sub)
        steps, chained = _one(sub, prev_id)
        if not steps:
            res.unplanned.append(sub)
            continue
        for s in steps:
            s["id"] = f"s{len(res.steps) + 1}"
            # "then" fixes the ORDER; a dependency exists only when the step consumes the previous result
            s["depends_on"] = [prev_id] if prev_id and chained else []
            s["sub"] = sub
            res.steps.append(s)
        prev_id = res.steps[-1]["id"]
    if store is not None and res.steps:
        try:
            from core.workflow_learning import WorkflowLearning

            res.notes += WorkflowLearning(store).apply(res.steps)
        except Exception:
            pass
    return res


def validate_plan(steps: list[dict], registry=REGISTRY, max_steps: int = MAX_SUBGOALS * 2) -> str | None:
    """None if the plan is sound, otherwise the reason it was rejected."""
    if not steps:
        return "the plan is empty"
    if len(steps) > max_steps:
        return f"the plan has {len(steps)} steps, above the limit of {max_steps}"
    ids = [s.get("id") for s in steps]
    if len(set(ids)) != len(ids) or None in ids:
        return "step ids must be unique"
    seen: set[str] = set()
    for s in steps:                      # steps are ordered, so every dependency must come earlier (also rules out cycles)
        for d in s.get("depends_on", []):
            if d not in seen:
                return f"step {s['id']} depends on {d}, which does not come before it"
        if registry.get(s["tool"]) is None:
            return f"unknown tool {s['tool']!r}"
        seen.add(s["id"])
    sigs = [s["tool"] + json.dumps(s["args"], sort_keys=True, default=str) for s in steps]
    if any(sigs.count(x) >= 3 for x in sigs):
        return "it repeats the same call three times (runaway guard)"
    return None


def resolve_args(args: Any, outputs: dict[str, dict]) -> Any:
    """Substitute ``{{sN.key}}`` from earlier step outputs (strings/numbers only, bounded). Raises KeyError if missing."""
    if isinstance(args, str):
        def sub(m: re.Match) -> str:
            val = outputs[m.group(1)][m.group(2)]
            if not isinstance(val, (str, int, float)) or isinstance(val, bool):
                raise KeyError(m.group(0))
            return str(val)[:200]
        return BIND.sub(sub, args)
    if isinstance(args, dict):
        return {k: resolve_args(v, outputs) for k, v in args.items()}
    if isinstance(args, list):
        return [resolve_args(v, outputs) for v in args]
    return args
