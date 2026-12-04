"""Specialist agents = workflows over tools and knowledge (not LLM personas), run by the existing task store/runner.

Each agent has a manifest: role, allowed tools, knowledge domains, budgets (steps / seconds / tool calls) and its own autonomy
subject ``agent:<name>`` (default L1). Routing is deterministic (rules by intent keywords). Typed handoffs are recorded on the task.
At L1 the owner sees the plan and approves before anything runs; scopes are enforced twice (agent allowlist here, then policy in
run_tool); a Critic checks that results cite sources; bounded self-correction (max 2) and runaway/loop detection live in TaskRunner.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from core.approvals import ApprovalGate
from core.governance import Governance
from core.tasks import TaskRunner, plan_for


@dataclass(frozen=True)
class Agent:
    name: str
    role: str
    tools: tuple
    domains: tuple = ()
    max_steps: int = 6
    max_seconds: int = 60
    escalation: str = "Ask the owner."
    keywords: tuple = ()


AGENTS: dict[str, Agent] = {a.name: a for a in (
    Agent("researcher", "Looks things up in the knowledge base and compares topics", ("knowledge.lookup", "math.solve"),
          ("*",), keywords=("research", "find out", "look up", "compare", "summarize", "summarise", "learn about")),
    Agent("tutor", "Explains step by step and quizzes from the knowledge base", ("knowledge.lookup",), ("*",),
          keywords=("teach", "quiz", "practice", "explain step")),
    Agent("coder", "Reviews and explains code, snippets, scaffolds (never executes on render-free)", ("knowledge.lookup",),
          ("computer_science",), keywords=("review code", "write code", "snippet", "scaffold", "refactor")),
    Agent("debugger", "Analyses stack traces and logs against the error knowledge base", ("knowledge.lookup",),
          ("computer_science",), keywords=("stack trace", "traceback", "exception", "error log", "debug")),
    Agent("security_analyst", "Public vulnerability research only (bound by the OSINT rules)", ("osint.cve", "knowledge.lookup"),
          ("cybersecurity",), keywords=("cve", "vulnerability", "vulnerabilities", "security advisory", "kev")),
    Agent("planner", "Breaks goals into reminders and tasks", ("memory.list",), (), keywords=("plan my", "schedule", "project plan")),
    Agent("productivity", "Read-only email, calendar and briefing helper", ("gmail.search", "calendar.events", "drive.files", "memory.list"),
          (), keywords=("my email", "my emails", "inbox", "my calendar", "my schedule", "what's on today", "briefing")),
    Agent("device_operator", "Operates approved devices through the device hub (simulated first)", ("device.read", "device.command"),
          (), keywords=("turn on", "turn off", "set the", "device", "robot")),
    Agent("librarian", "Answers from the knowledge base and cites sources", ("knowledge.lookup",), ("*",),
          keywords=("what is", "who is", "define", "tell me about")),
    Agent("critic", "Checks other agents' results against their sources", (), (), keywords=()),
)}


def route(goal: str) -> str:
    g = goal.lower()
    for a in AGENTS.values():
        if any(k in g for k in a.keywords):
            return a.name
    return "librarian"


def critic_review(task: dict) -> str:
    """Verify each result cites a source or states a computed answer; flag anything unsupported."""
    results = task.get("results", [])
    if not results:
        return "Critic: nothing to verify."
    unsupported = [r["label"] for r in results if "Source:" not in r["text"] and not re.search(r"\d", r["text"])]
    cited = sum(1 for r in results if "Source:" in r["text"])
    if unsupported:
        return f"Critic: {len(unsupported)} result(s) have no source or computed value: {', '.join(unsupported)}. Treat them as unverified."
    return f"Critic: {cited} of {len(results)} result(s) cite a source; the rest are computed values. No unsupported claims found."


class AgentOrchestrator:
    def __init__(self, store, runner: TaskRunner | None = None) -> None:
        self.store, self.runner = store, runner or TaskRunner(store)
        self.gov, self.gate = Governance(store), ApprovalGate(store)

    def prepare(self, chat_id: str, goal: str, agent_name: str | None = None) -> tuple[dict | None, str]:
        name = agent_name or route(goal)
        agent = AGENTS.get(name)
        if agent is None or name == "critic":
            return None, "Unknown agent."
        steps = plan_for(goal)
        if not steps:
            return None, f"The {name} agent can't turn that into a plan yet. Try: research <topic>, compare <A> and <B>, calculate <expression>."
        bad = [s["tool"] for s in steps if s["tool"] not in agent.tools]
        if bad:
            # typed handoff: let a specialist that owns those tools take over, otherwise refuse
            owner = next((a.name for a in AGENTS.values() if all(t in a.tools for t in bad)), None)
            if owner is None:
                return None, f"The {name} agent isn't allowed to use {', '.join(bad)}."
            name, agent = owner, AGENTS[owner]
        if len(steps) > agent.max_steps:
            return None, f"That plan has {len(steps)} steps, above the {agent.name} agent's limit of {agent.max_steps}."
        sigs = [s["tool"] + str(sorted(s["args"].items())) for s in steps]
        if any(sigs.count(x) >= 3 for x in sigs):
            return None, "Plan rejected: it repeats the same call three times (runaway guard)."
        t = self.runner.create(chat_id, goal, steps=steps, subject=f"agent:{name}", initiator="autonomous")
        t["agent"], t["step_limit"] = name, agent.max_steps
        t["deadline"] = self.runner._clock() + agent.max_seconds
        t["handoffs"] = [{"from": "orchestrator", "to": name, "reason": f"routed by rules: {goal[:60]}"}]
        if name != (agent_name or route(goal)):
            t["handoffs"].insert(0, {"from": agent_name or route(goal), "to": name, "reason": "tool scope"})
        self.runner._save(t)
        return t, ""

    def plan_text(self, t: dict) -> str:
        return f"Agent {t['agent']} plans {len(t['steps'])} step(s):\n" + "\n".join(f"{i}. {s['label']} [{s['tool']}]" for i, s in enumerate(t["steps"], 1))

    async def start(self, t: dict) -> tuple[str, str]:
        """Returns (state, text). At L1 the plan itself needs your approval; at L2+ read-only plans run directly."""
        level = self.gov.level(f"agent:{t['agent']}")
        if level >= 2:
            done = await self.runner.run(t["id"])
            return "done", self.final_text(done)
        aid = self.gate.create(t["chat_id"], "agent.plan", self.plan_text(t), {"task_id": t["id"]}, task_id=t["id"])
        t["status"], t["approval_id"] = "awaiting_approval", aid
        self.runner._save(t)
        return "approval", aid

    def final_text(self, t: dict) -> str:
        return self.runner.summary(t) + "\n\n" + critic_review(t) + (
            "\nHandoffs: " + "; ".join(f"{h['from']}->{h['to']}" for h in t.get("handoffs", [])) if t.get("handoffs") else "")

    def trace(self, chat_id: str, tid: str) -> str:
        t = self.runner.get(tid)
        if not t or t["chat_id"] != str(chat_id):
            return "I couldn't find that task."
        rows = [r for r in self.store.query("SELECT action, detail FROM audit_log ORDER BY id DESC LIMIT 400") if tid in (r["detail"] or "")]
        lines = [f"Trace for task {tid} (agent {t.get('agent', '-')}, status {t['status']}):"]
        lines += [f"handoff: {h['from']} -> {h['to']} ({h['reason']})" for h in t.get("handoffs", [])]
        lines += [f"step {i}: {s['label']} [{s['tool']}]" for i, s in enumerate(t["steps"], 1)]
        lines += [f"audit: {r['action']} {r['detail'][:70]}" for r in reversed(rows)][:12]
        return "\n".join(lines)
